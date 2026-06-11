"""WebSocket /ws/events endpoint with per-client filter state."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..bus import bus
from ..models import EventEnvelope, EventSource, EventType

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/ws/events")
async def ws_events(websocket: WebSocket) -> None:
    await websocket.accept()

    # Per-client filter state (None = no filter = receive all)
    filter_sources: set[str] | None = None
    filter_event_types: set[str] | None = None

    queue = bus.subscribe_ws()
    try:
        await websocket.send_json({
            "type": "hello",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "message": "Connected to gateway event stream",
        })

        async def _send_events() -> None:
            nonlocal filter_sources, filter_event_types
            while True:
                event: EventEnvelope = await queue.get()
                # Apply per-client filter
                if filter_sources and event.source.value not in filter_sources:
                    continue
                if filter_event_types and event.event_type.value not in filter_event_types:
                    continue
                await websocket.send_json({
                    "type": "event",
                    "data": event.model_dump(mode="json"),
                })

        async def _recv_control() -> None:
            nonlocal filter_sources, filter_event_types
            while True:
                msg = await websocket.receive_json()
                msg_type = msg.get("type")
                if msg_type == "ping":
                    await websocket.send_json({"type": "pong"})
                elif msg_type == "filter":
                    sources = msg.get("sources")
                    event_types = msg.get("event_types")
                    filter_sources = set(sources) if sources is not None else None
                    filter_event_types = set(event_types) if event_types is not None else None
                    await websocket.send_json({
                        "type": "filter_ack",
                        "sources": list(filter_sources) if filter_sources else None,
                        "event_types": list(filter_event_types) if filter_event_types else None,
                    })

        # Run send and receive concurrently; cancel both on first exit
        send_task = asyncio.create_task(_send_events())
        recv_task = asyncio.create_task(_recv_control())
        done, pending = await asyncio.wait(
            [send_task, recv_task],
            return_when=asyncio.FIRST_EXCEPTION,
        )
        for task in pending:
            task.cancel()

    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")
    except Exception as exc:
        logger.error("WebSocket error: %s", exc)
    finally:
        bus.unsubscribe_ws(queue)
