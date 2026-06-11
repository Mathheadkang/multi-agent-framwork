"""Planner service — iterative goal-clarification with Telegram inline approvals."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import httpx
from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import async_sessionmaker

from .config import settings
from .session import PlannerSession
from .shortcuts.shortcuts_factory import get_shortcut, list_shortcuts
from .store import engine, init_db, reset_runtime_state

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
_session_handler = PlannerSession()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await init_db()
    if settings.reset_state_on_startup:
        await reset_runtime_state()
    logger.info("Planner service started")
    yield
    await engine.dispose()
    logger.info("Planner service shutdown")


app = FastAPI(title="Planner Service", version="1.0.0", lifespan=lifespan)


# ── Inbound event model ────────────────────────────────────────────────────────

class PlannerEvent(BaseModel):
    """Incoming event forwarded from the gateway planner_sink."""
    id: str
    source: str
    channel_id: str
    user_id: str
    user_display_name: str
    text: str | None = None
    event_type: str = "message"
    metadata: dict[str, Any] = {}


@app.post("/events")
async def receive_event(payload: PlannerEvent) -> dict:
    """Accept an event and run it through the planning session handler."""
    if not payload.text:
        return {"ok": True, "skipped": True}

    thread_id = payload.metadata.get("thread_id", "")
    observe_only = bool(payload.metadata.get("observe_only", False))
    text = payload.text.strip()
    user_session_id = _session_handler._build_user_session_id(
        payload.source,
        payload.channel_id,
        payload.user_id,
        str(thread_id or ""),
    )
    logger.info(
        "[PlannerEvent] user_session_id=%s text=%s event_type=%s",
        user_session_id,
        text[:50],
        payload.event_type,
    )

    async with SessionLocal() as db:
        replies = await _session_handler.handle_event(
            db=db,
            source=payload.source,
            channel_id=payload.channel_id,
            user_id=payload.user_id,
            user_display_name=payload.user_display_name,
            text=text,
            thread_id=thread_id,
            event_type=payload.event_type,
            observe_only=observe_only,
        )

    for reply in replies:
        reply_meta = dict(payload.metadata)
        if reply.get("active_mode"):
            reply_meta["active_mode"] = reply["active_mode"]
        if reply.get("mirror_channel_name"):
            reply_meta["mirror_channel_name"] = reply["mirror_channel_name"]
        await _send_reply(
            source=payload.source,
            channel_id=payload.channel_id,
            text=reply["text"],
            thread_id=reply.get("thread_id", ""),
            reply_markup=reply.get("reply_markup"),
            user_id=payload.user_id,
            user_display_name=payload.user_display_name,
            inbound_metadata=reply_meta,
        )

    return {"ok": True, "replies": len(replies)}


async def _send_reply(
    source: str,
    channel_id: str,
    text: str,
    thread_id: str = "",
    reply_markup: dict | None = None,
    user_id: str = "",
    user_display_name: str = "",
    inbound_metadata: dict[str, Any] | None = None,
) -> None:
    metadata: dict[str, Any] = {}
    inbound_metadata = inbound_metadata or {}
    if thread_id:
        metadata["thread_id"] = thread_id
    if reply_markup:
        metadata["reply_markup"] = reply_markup
    if source == "telegram":
        private_chat_id = str(inbound_metadata.get("from_private_chat_id", "")).strip()
        if private_chat_id:
            metadata["from_private_chat_id"] = private_chat_id
        chat_scope = private_chat_id or channel_id
        scoped_thread = thread_id.strip() if thread_id else "root"
        mode_hint = str(inbound_metadata.get("active_mode", "")).strip() or "planner"
        metadata["mirror_thread_key"] = f"tg:{chat_scope}:thread:{scoped_thread}:{mode_hint}"
        display = user_display_name.strip() or user_id
        mode_suffix = f"-{mode_hint}" if mode_hint else ""
        metadata["mirror_thread_name"] = f"{display}{mode_suffix}"[:90]
        mirror_channel_name = str(inbound_metadata.get("mirror_channel_name", "")).strip()
        if not mirror_channel_name:
            mirror_channel_name = "teacher" if mode_hint == "teacher" else "planning"
        metadata["mirror_channel_name"] = mirror_channel_name

    url = f"{settings.gateway_url}/outbound/send"
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            resp = await client.post(
                url,
                json={"source": source, "channel_id": channel_id, "text": text, "metadata": metadata},
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error("Failed to send planner reply: %s", exc)


# ── Status endpoints ──────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "planner"}


@app.get("/shortcuts")
async def list_shortcut_commands() -> dict:
    """Return available shortcut templates for chat platform sync."""
    return {
        "shortcuts": list_shortcuts(),
        "count": len(list_shortcuts()),
    }


@app.get("/commands")
async def list_commands() -> dict:
    """Return slash command manifest for Telegram/Discord command sync."""
    planner_commands = [
        {"command": "planner", "description": "Switch back to planner conversation mode", "kind": "planner"},
        {"command": "finalize", "description": "Generate the final plan for approval", "kind": "planner"},
        {"command": "review-technical", "description": "Get a technical review of the plan", "kind": "planner"},
        {"command": "review-business", "description": "Get a business review of the plan", "kind": "planner"},
        {"command": "teacher", "description": "Ask the teacher agent to explain something", "kind": "planner"},
        {"command": "compact", "description": "Summarize prior planning history into a compact context", "kind": "planner"},
        {"command": "feed_to_planner", "description": "Feed compacted context and recent turns back into planner", "kind": "planner"},
        {"command": "compact_feed_to_planner", "description": "Run compact, then immediately feed context to planner", "kind": "planner"},
        {"command": "cancel", "description": "Cancel the current planning session", "kind": "planner"},
    ]
    shortcut_commands = [
        {
            "command": s.trigger.lstrip("/"),
            "description": s.description,
            "kind": "shortcut",
        }
        for s in list_shortcuts()
    ]
    commands = planner_commands + shortcut_commands
    return {"commands": commands, "count": len(commands)}
