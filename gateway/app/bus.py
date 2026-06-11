"""Async in-process event bus — routes events to downstream services and WS subscribers."""

from __future__ import annotations

import asyncio
import logging

import httpx

from .config import settings
from .models import EventEnvelope

logger = logging.getLogger(__name__)

# Slash commands that are handled by the planner service.
# Any message starting with one of these (after /) is routed to the planner.
_PLANNER_COMMANDS = {
    "plan", "goal", "finalize", "review-technical", "review-business",
    "review_technical", "review_business",
    "teacher", "explain", "planner",
    "compact", "feed_to_planner", "feed", "compact_feed_to_planner", "compactfeed",
    "mvp", "launch", "api", "research",  # shortcut commands
}


def _route_to_planner(event: EventEnvelope) -> bool:
    """Return True if this event should be routed to the planner service."""
    # callback_query with plan: prefix → planner
    if event.event_type == "callback" and event.text and event.text.startswith("plan:"):
        return True

    # Slash commands in _PLANNER_COMMANDS → planner
    if event.text and event.text.startswith("/"):
        raw_cmd = event.text[1:].split()[0].lower()
        cmd = raw_cmd.split("@", 1)[0]
        if cmd in _PLANNER_COMMANDS:
            return True

    return False


def _route_to_orchestrator(event: EventEnvelope) -> bool:
    """Return True if this event should be routed to the orchestrator service."""
    # callback_query with gdiv: or div: prefix → orchestrator
    if event.event_type == "callback" and event.text and (
        event.text.startswith("gdiv:") or event.text.startswith("div:")
    ):
        return True
    # Also check metadata.callback_data (Telegram inline button payload)
    cb = event.metadata.get("callback_data", "")
    if event.event_type == "callback" and (
        cb.startswith("gdiv:") or cb.startswith("div:")
    ):
        return True
    # Reply to an orchestrator message (gateway sets this when detecting bot replies)
    if event.metadata.get("reply_to_orchestrator"):
        return True
    return False


class EventBus:
    def __init__(self) -> None:
        self._agent_queue: asyncio.Queue[EventEnvelope] = asyncio.Queue()
        self._planner_queue: asyncio.Queue[EventEnvelope] = asyncio.Queue()
        self._orchestrator_queue: asyncio.Queue[EventEnvelope] = asyncio.Queue()
        self._ws_subscribers: set[asyncio.Queue[EventEnvelope]] = set()
        self._bus_monitor_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=512)

    async def publish(self, event: EventEnvelope) -> None:
        logger.debug("Publishing event %s from %s", event.id, event.source)

        if _route_to_orchestrator(event):
            await self._orchestrator_queue.put(event)
            logger.debug("Routed event %s → orchestrator", event.id)
        elif _route_to_planner(event):
            await self._planner_queue.put(event)
            logger.debug("Routed event %s → planner", event.id)
        else:
            await self._agent_queue.put(event)
            logger.debug("Routed event %s → workers", event.id)

        # Broadcast to WebSocket subscribers (best-effort, drop if full)
        for ws_q in list(self._ws_subscribers):
            try:
                ws_q.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning("WS subscriber queue full, dropping event %s", event.id)

        # Optional compact bus monitor stream to Discord.
        if settings.discord_bus_monitor_channel_id and settings.discord_bot_token:
            preview = (event.text or "").replace("\n", " ")[:80]
            msg = (
                f"[bus] {event.source.value}/{event.event_type.value} "
                f"user={event.user_id} ch={event.channel_id} text={preview}"
            )
            try:
                self._bus_monitor_queue.put_nowait(msg)
            except asyncio.QueueFull:
                logger.warning("Bus monitor queue full, dropping monitor event %s", event.id)

    def subscribe_ws(self) -> asyncio.Queue[EventEnvelope]:
        q: asyncio.Queue[EventEnvelope] = asyncio.Queue(maxsize=256)
        self._ws_subscribers.add(q)
        return q

    def unsubscribe_ws(self, q: asyncio.Queue[EventEnvelope]) -> None:
        self._ws_subscribers.discard(q)

    async def run(self, agent_url: str) -> None:
        """Forward loop for the agent event endpoint (agent_queue → /events)."""
        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                event = await self._agent_queue.get()
                try:
                    if agent_url:
                        resp = await client.post(
                            f"{agent_url}/events",
                            content=event.model_dump_json(),
                            headers={"Content-Type": "application/json"},
                        )
                        resp.raise_for_status()
                        logger.debug("Forwarded event %s → agent endpoint %s", event.id, resp.status_code)
                except Exception as exc:
                    logger.error("Forward to agent endpoint failed for event %s: %s", event.id, exc)
                finally:
                    self._agent_queue.task_done()

    async def run_planner(self, planner_url: str) -> None:
        """Forward loop for the planner service (planner_queue → planner)."""
        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                event = await self._planner_queue.get()
                try:
                    if planner_url:
                        resp = await client.post(
                            f"{planner_url}/events",
                            content=event.model_dump_json(),
                            headers={"Content-Type": "application/json"},
                        )
                        resp.raise_for_status()
                        logger.debug("Forwarded event %s → planner %s", event.id, resp.status_code)
                except Exception as exc:
                    logger.error("Forward to planner failed for event %s: %s", event.id, exc)
                finally:
                    self._planner_queue.task_done()

    async def run_orchestrator(self, orchestrator_url: str) -> None:
        """Forward loop for the orchestrator service (orchestrator_queue → orchestrator).

        Callback events (gdiv:) are POSTed to /callbacks/telegram.
        Feedback replies (reply_to_orchestrator set) are POSTed to /feedback/{global_id}.
        """
        async with httpx.AsyncClient(timeout=30) as client:
            while True:
                event = await self._orchestrator_queue.get()
                try:
                    if not orchestrator_url:
                        continue
                    global_id = event.metadata.get("reply_to_orchestrator")
                    if global_id:
                        endpoint = f"{orchestrator_url}/feedback/{global_id}"
                    else:
                        endpoint = f"{orchestrator_url}/callbacks/telegram"
                    resp = await client.post(
                        endpoint,
                        content=event.model_dump_json(),
                        headers={"Content-Type": "application/json"},
                    )
                    resp.raise_for_status()
                    logger.debug("Forwarded event %s → orchestrator %s", event.id, resp.status_code)
                except Exception as exc:
                    logger.error("Forward to orchestrator failed for event %s: %s", event.id, exc)
                finally:
                    self._orchestrator_queue.task_done()

    async def run_discord_monitor(self) -> None:
        """Forward compact EventBus summaries to a Discord channel."""
        if not settings.discord_bot_token:
            return

        headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
        async with httpx.AsyncClient(timeout=15, headers=headers) as client:
            while True:
                msg = await self._bus_monitor_queue.get()
                try:
                    channel_id = settings.discord_bus_monitor_channel_id
                    if not channel_id:
                        # Discord adapter may still be provisioning channels.
                        logger.debug("Discord bus monitor channel id not resolved yet; dropping monitor event")
                        continue
                    await client.post(
                        f"https://discord.com/api/v10/channels/{channel_id}/messages",
                        json={"content": msg[:1900]},
                    )
                except Exception as exc:
                    logger.warning("Failed to push bus monitor message to Discord: %s", exc)
                finally:
                    self._bus_monitor_queue.task_done()


bus = EventBus()
