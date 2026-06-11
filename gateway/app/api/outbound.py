"""POST /outbound/send — dispatch reply to the right channel adapter."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from fastapi import APIRouter, HTTPException

from ..config import settings
from ..models import OutboundMessage

logger = logging.getLogger(__name__)

router = APIRouter()

# Populated by main.py after adapter registration
_adapters: dict = {}
_auto_mirror_channel_id: Optional[str] = None
_discord_channel_cache: dict[str, str] = {}


def register_adapters(adapters: dict) -> None:
    _adapters.update(adapters)


def _chunk_text(text: str, size: int) -> list[str]:
    if size <= 0 or len(text) <= size:
        return [text]
    return [text[i:i + size] for i in range(0, len(text), size)]


async def _send_with_optional_stream(adapter, channel_id: str, text: str, metadata: dict) -> bool:
    # Do not chunk messages with inline keyboards/reply markup; they must be atomic.
    if metadata.get("reply_markup"):
        return await adapter.send_message(channel_id, text, **metadata)

    stream_override = metadata.pop("stream_output", None)
    enable_stream = settings.stream_output_enabled if stream_override is None else bool(stream_override)

    if not enable_stream:
        return await adapter.send_message(channel_id, text, **metadata)

    chunks = _chunk_text(text, settings.stream_chunk_size)
    delay = max(0, settings.stream_chunk_delay_ms) / 1000.0

    for idx, chunk in enumerate(chunks):
        ok = await adapter.send_message(channel_id, chunk, **metadata)
        if not ok:
            return False
        if idx < len(chunks) - 1 and delay > 0:
            await asyncio.sleep(delay)
    return True


async def _resolve_auto_mirror_channel() -> str:
    """Best-effort discovery of a Discord text channel for Telegram mirroring."""
    global _auto_mirror_channel_id
    if _auto_mirror_channel_id:
        return _auto_mirror_channel_id

    if not settings.discord_monitor_guild_id or not settings.discord_bot_token:
        return ""

    headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
    try:
        async with httpx.AsyncClient(timeout=10, headers=headers) as client:
            resp = await client.get(
                f"https://discord.com/api/v10/guilds/{settings.discord_monitor_guild_id}/channels"
            )
            resp.raise_for_status()
            channels = resp.json()

            preferred = ["planning", "general"]
            for name in preferred:
                match = next(
                    (
                        c for c in channels
                        if c.get("type") == 0 and str(c.get("name", "")).lower() == name
                    ),
                    None,
                )
                if match:
                    _auto_mirror_channel_id = str(match.get("id", ""))
                    return _auto_mirror_channel_id
    except Exception as exc:
        logger.warning("Failed to auto-discover Discord mirror channel: %s", exc)

    return ""


async def _resolve_discord_channel_by_name(name: str) -> str:
    """Resolve a Discord text channel ID by exact channel name."""
    key = name.strip().lower()
    if not key:
        return ""
    if key in _discord_channel_cache:
        return _discord_channel_cache[key]
    if not settings.discord_monitor_guild_id or not settings.discord_bot_token:
        return ""

    headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
    try:
        async with httpx.AsyncClient(timeout=10, headers=headers) as client:
            resp = await client.get(
                f"https://discord.com/api/v10/guilds/{settings.discord_monitor_guild_id}/channels"
            )
            resp.raise_for_status()
            channels = resp.json()
            match = next(
                (
                    c for c in channels
                    if c.get("type") == 0 and str(c.get("name", "")).strip().lower() == key
                ),
                None,
            )
            if match:
                cid = str(match.get("id", ""))
                if cid:
                    _discord_channel_cache[key] = cid
                    return cid
    except Exception as exc:
        logger.warning("Failed to resolve Discord channel '%s': %s", name, exc)
    return ""


def _build_mirror_thread_key(msg: OutboundMessage, metadata: dict) -> str:
    thread_id = str(metadata.get("thread_id", "")).strip()
    private_chat_id = str(metadata.get("from_private_chat_id", "")).strip()
    telegram_topic_name = str(metadata.get("telegram_topic_name", "")).strip()
    
    chat_scope = private_chat_id or msg.channel_id
    
    # If we have a topic name from group chat, use it as the thread key
    if telegram_topic_name:
        return f"tg:{chat_scope}:topic:{telegram_topic_name}"
    
    # Otherwise use thread_id if available
    if thread_id:
        return f"tg:{chat_scope}:thread:{thread_id}"
    
    return f"tg:{chat_scope}:root"


def _build_mirror_thread_name(msg: OutboundMessage, metadata: dict) -> str:
    # First priority: explicit topic name from Telegram group topic
    telegram_topic_name = str(metadata.get("telegram_topic_name", "")).strip()
    if telegram_topic_name:
        return telegram_topic_name[:90]

    # For Telegram group topics, keep names unique by thread_id even if topic
    # title is currently unknown.
    thread_id = str(metadata.get("thread_id", "")).strip()
    from_private_chat_id = str(metadata.get("from_private_chat_id", "")).strip()
    if msg.source.value == "telegram" and thread_id and not from_private_chat_id:
        return f"tg-topic-{thread_id}"[:90]
    
    # Second priority: explicit mirror_thread_name from metadata
    explicit = str(metadata.get("mirror_thread_name", "")).strip()
    if explicit:
        return explicit[:90]
    
    # Fallback: use thread_id or channel_id
    if thread_id:
        return f"tg-topic-{thread_id}"[:90]
    return f"tg-chat-{msg.channel_id}"[:90]


@router.post("/outbound/send")
async def outbound_send(msg: OutboundMessage) -> dict:
    adapter = _adapters.get(msg.source.value)
    if adapter is None:
        raise HTTPException(
            status_code=404,
            detail=f"No adapter registered for source: {msg.source.value}",
        )
    metadata = dict(msg.metadata or {})
    target_channel_id = msg.channel_id
    if msg.source.value == "discord" and not target_channel_id:
        channel_name = str(metadata.pop("channel_name", "")).strip() or str(metadata.pop("discord_channel_name", "")).strip()
        if channel_name:
            target_channel_id = await _resolve_discord_channel_by_name(channel_name)
        if not target_channel_id:
            raise HTTPException(status_code=404, detail="Discord target channel not found")

    success = await _send_with_optional_stream(adapter, target_channel_id, msg.text, metadata)
    if not success:
        raise HTTPException(status_code=502, detail="Adapter send failed")

    # Optional mirror: Telegram output -> Discord channel for centralized history.
    if msg.source.value == "telegram" and "discord" in _adapters:
        discord_adapter = _adapters.get("discord")
        if discord_adapter is not None:
            mirror_meta = {
                "telegram_thread_key": str(metadata.get("mirror_thread_key", "")).strip()
                or _build_mirror_thread_key(msg, metadata),
                "thread_name": _build_mirror_thread_name(msg, metadata),
                "stream_output": False,
            }
            mirror_channel_name = str(metadata.get("mirror_channel_name", "")).strip()
            mirror_channel = ""
            if mirror_channel_name:
                mirror_channel = await _resolve_discord_channel_by_name(mirror_channel_name)
            if not mirror_channel:
                mirror_channel = settings.discord_mirror_channel_id or await _resolve_auto_mirror_channel()
            if not mirror_channel:
                return {"ok": True}
            try:
                await _send_with_optional_stream(
                    discord_adapter,
                    mirror_channel,
                    msg.text,
                    mirror_meta,
                )
            except Exception as exc:
                logger.warning("Discord mirror send failed: %s", exc)

    return {"ok": True}
