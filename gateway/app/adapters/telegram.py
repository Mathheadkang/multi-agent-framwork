"""Telegram adapter — webhook verification, payload parsing, forum topic support."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import time
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException, Request

from ..bus import bus
from ..config import settings
from ..integrations.telegram_command_sync import sync_telegram_commands
from ..models import EventEnvelope, EventSource, EventType
from .base import ChannelAdapter

logger = logging.getLogger(__name__)

TELEGRAM_API = "https://api.telegram.org/bot"


class TelegramAdapter(ChannelAdapter):
    source_name = "telegram"

    def __init__(self) -> None:
        self._token = settings.telegram_bot_token
        self._secret = settings.telegram_webhook_secret
        self._webhook_url = settings.tailscale_base_url
        self._client = httpx.AsyncClient(timeout=10)
        # user_id -> forum topic thread_id (best-effort in-memory cache)
        self._private_forum_threads: dict[str, str] = {}
        self._private_forum_locks: dict[str, asyncio.Lock] = {}
        self._forum_chat_supported: bool | None = None
        self._forum_chat_checked_at: float = 0.0
        # Bot username for @mention detection in group chats (populated at startup)
        self._bot_username: str | None = None
        # Cache for group topic names: {chat_id: {topic_id: topic_name}}
        self._group_topic_name_cache: dict[str, dict[str, str]] = {}
        self._forum_topic_create_supported: bool = True

    def get_router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/adapters/telegram/webhook")
        async def telegram_webhook(
            request: Request,
            x_telegram_bot_api_secret_token: str = Header(default=""),
        ) -> dict:
            self._verify_secret(x_telegram_bot_api_secret_token)
            events = await self.parse_inbound(request)
            for event in events:
                await bus.publish(event)
            return {"ok": True}

        return router

    def _verify_secret(self, token: str) -> None:
        expected = self._normalize_secret(self._secret)
        if not expected:
            return
        got = self._normalize_secret(token)
        if not hmac.compare_digest(got, expected):
            logger.warning(
                "Telegram webhook secret mismatch (expected_len=%d got_len=%d "
                "expected_sha256=%s got_sha256=%s)",
                len(expected),
                len(got),
                hashlib.sha256(expected.encode("utf-8")).hexdigest()[:12],
                hashlib.sha256(got.encode("utf-8")).hexdigest()[:12],
            )
            raise HTTPException(status_code=403, detail="Invalid secret token")

    @staticmethod
    def _normalize_secret(value: str | None) -> str:
        if not value:
            return ""
        normalized = value.strip()
        if len(normalized) >= 2 and normalized[0] == normalized[-1] and normalized[0] in {"'", '"'}:
            normalized = normalized[1:-1].strip()
        return normalized

    async def setup(self) -> None:
        """Register webhook with Telegram on startup and fetch bot username."""
        # Fetch bot username for @mention detection in group chats
        await self._fetch_bot_username()
        
        if not self._webhook_url:
            logger.info("TAILSCALE_BASE_URL not set — skipping Telegram webhook registration")
        else:
            webhook_url = f"{self._webhook_url.rstrip('/')}/adapters/telegram/webhook"
            payload: dict = {"url": webhook_url}
            if self._secret:
                payload["secret_token"] = self._secret
            url = f"{TELEGRAM_API}{self._token}/setWebhook"
            try:
                resp = await self._client.post(url, json=payload)
                data = resp.json()
                if data.get("ok"):
                    logger.info("Telegram webhook registered: %s", webhook_url)
                else:
                    logger.error("Telegram setWebhook failed: %s", data)
            except Exception as exc:
                logger.error("Telegram webhook registration error: %s", exc)

        await self._sync_commands()

    async def _fetch_bot_username(self) -> None:
        """Fetch and cache bot username from Telegram API."""
        if not self._token:
            logger.warning("Telegram bot token not configured")
            return
        
        url = f"{TELEGRAM_API}{self._token}/getMe"
        try:
            resp = await self._client.post(url)
            data = resp.json()
            if data.get("ok"):
                username = data.get("result", {}).get("username")
                if username:
                    self._bot_username = username
                    logger.info("Telegram bot username: @%s", self._bot_username)
                else:
                    logger.warning("Telegram bot has no username set")
            else:
                logger.warning("Telegram getMe failed: %s", data)
        except Exception as exc:
            logger.warning("Telegram getMe error: %s", exc)

    async def _sync_commands(self) -> None:
        last_exc: Exception | None = None
        for attempt in range(1, 6):
            try:
                await sync_telegram_commands(
                    logger=logger,
                    bot_token=self._token,
                    agent_url=settings.planner_url,
                )
                return
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Telegram command sync attempt %d/5 failed: %s",
                    attempt,
                    exc,
                )
                if attempt < 5:
                    await asyncio.sleep(2 * attempt)
        logger.error("Telegram command sync error: %s", last_exc)

    # ── Inbound parsing ───────────────────────────────────────────────────────

    def _should_process_message(self, msg: dict) -> bool:
        """Check if message should be processed.
        
        In private chats: always process.
        In group/supergroup chats: only process if bot was @mentioned or message is a command.
        """
        chat = msg.get("chat", {})
        chat_type = str(chat.get("type", ""))
        
        # Always process private messages
        if chat_type == "private":
            return True
        
        text = msg.get("text", "")
        
        # Always process commands (start with /)
        if text.startswith("/"):
            return True
        
        # For group/supergroup: only process if bot was @mentioned
        if chat_type in ("group", "supergroup"):
            if self._bot_username and f"@{self._bot_username}" in text:
                logger.debug(
                    "Group message mentions @%s, will process",
                    self._bot_username,
                )
                return True
            # Also check for reply_to_message (always process if replying to bot)
            reply_to = msg.get("reply_to_message", {})
            if reply_to:
                reply_from = reply_to.get("from", {})
                if reply_from.get("is_bot") and reply_from.get("username") == self._bot_username:
                    logger.debug(
                        "Group message replies to @%s, will process",
                        self._bot_username,
                    )
                    return True
            logger.debug(
                "Group message does not mention @%s and is not a reply, ignoring",
                self._bot_username,
            )
            return False
        
        return True

    def _should_observe_message(self, msg: dict) -> bool:
        """Whether to ingest message as passive history without bot reply."""
        chat = msg.get("chat", {})
        chat_type = str(chat.get("type", ""))
        if chat_type not in ("group", "supergroup"):
            return False

        text = str(msg.get("text", "")).strip()
        if not text:
            return False
        if text.startswith("/"):
            return False

        sender = msg.get("from", {})
        if sender.get("is_bot"):
            return False

        return True

    async def parse_inbound(self, request: Request) -> list[EventEnvelope]:
        payload: dict = await request.json()
        events: list[EventEnvelope] = []

        message = payload.get("message") or payload.get("edited_message")
        callback = payload.get("callback_query")

        if message:
            # Update topic-name cache opportunistically, even for messages we later ignore.
            self._update_group_topic_cache_from_message(message)
            # Check if message should be processed (e.g., bot mentioned in group chats)
            if self._should_process_message(message):
                events.append(await self._parse_message(message, payload))
            elif self._should_observe_message(message):
                event = await self._parse_message(message, payload)
                event.metadata["observe_only"] = True
                events.append(event)
        elif callback:
            cb_id = str(callback.get("id", ""))
            if cb_id:
                # Immediate ACK to stop Telegram's spinning button state.
                await self.answer_callback_query(cb_id, "Processing...")
            events.append(self._parse_callback(callback, payload))

        return events

    async def _parse_message(self, msg: dict, raw: dict) -> EventEnvelope:
        text = msg.get("text", "")
        event_type = EventType.command if text.startswith("/") else EventType.message
        sender = msg.get("from", {})
        chat = msg.get("chat", {})
        display = sender.get("username") or sender.get("first_name", "unknown")
        user_id = str(sender.get("id", ""))

        channel_id = str(chat.get("id", ""))
        chat_type = str(chat.get("type", ""))

        # Handle forum/group topics
        thread_id = msg.get("message_thread_id")
        metadata: dict[str, Any] = {}
        if thread_id is not None:
            metadata["thread_id"] = str(thread_id)
            
            # For group/supergroup topics, attach cached topic name when known.
            if chat_type in ("group", "supergroup"):
                topic_name = self._get_cached_group_topic_name(channel_id, thread_id)
                if topic_name:
                    metadata["telegram_topic_name"] = topic_name
                    logger.debug(
                        "Group message in topic '%s' (thread_id=%s)",
                        topic_name,
                        thread_id,
                    )

        # Optional: route private chats to a configured Telegram forum supergroup.
        # This enables topic-based history instead of DM-only history.
        forum_chat_id = (settings.telegram_forum_chat_id or "").strip()
        if chat_type == "private" and forum_chat_id:
            if await self._is_forum_chat(forum_chat_id):
                topic_thread_id = self._private_forum_threads.get(user_id)
                if not topic_thread_id and self._forum_topic_create_supported:
                    lock = self._private_forum_locks.setdefault(user_id, asyncio.Lock())
                    async with lock:
                        # Double-check after lock in case another coroutine already created it.
                        topic_thread_id = self._private_forum_threads.get(user_id)
                        if not topic_thread_id and self._forum_topic_create_supported:
                            topic = await self.create_forum_topic(
                                chat_id=forum_chat_id,
                                name=f"{display}-{user_id}"[:64],
                            )
                            if topic and topic.get("message_thread_id") is not None:
                                topic_thread_id = str(topic["message_thread_id"])
                                self._private_forum_threads[user_id] = topic_thread_id
                                logger.info(
                                    "Created Telegram forum topic for user %s: thread_id=%s",
                                    user_id,
                                    topic_thread_id,
                                )

                # Route to forum only when topic is available; otherwise keep DM route.
                if topic_thread_id:
                    channel_id = forum_chat_id
                    metadata["thread_id"] = topic_thread_id
                    metadata["from_private_chat_id"] = str(chat.get("id", ""))

        return EventEnvelope(
            source=EventSource.telegram,
            event_type=event_type,
            channel_id=channel_id,
            user_id=user_id,
            user_display_name=display,
            text=text,
            raw=raw,
            metadata=metadata,
        )

    async def _is_forum_chat(self, forum_chat_id: str) -> bool:
        """Return whether configured TELEGRAM_FORUM_CHAT_ID is a forum chat.

        Cached after the first lookup to avoid repeated network overhead.
        """
        now = time.time()
        # Re-check periodically so a transient API failure doesn't permanently disable forum mode.
        if self._forum_chat_supported is not None and (now - self._forum_chat_checked_at) < 300:
            return self._forum_chat_supported

        if not self._token:
            self._forum_chat_supported = False
            return False

        url = f"{TELEGRAM_API}{self._token}/getChat"
        try:
            resp = await self._client.post(url, json={"chat_id": int(forum_chat_id)})
            data = resp.json()
            self._forum_chat_checked_at = now
            if not data.get("ok"):
                logger.warning("Telegram getChat failed for forum id %s: %s", forum_chat_id, data)
                self._forum_chat_supported = False
                return False

            result = data.get("result", {})
            self._forum_chat_supported = bool(result.get("is_forum"))
            if not self._forum_chat_supported:
                logger.warning(
                    "TELEGRAM_FORUM_CHAT_ID=%s is not a forum chat. Falling back to direct DM replies.",
                    forum_chat_id,
                )
            return self._forum_chat_supported
        except Exception as exc:
            logger.warning("Telegram forum chat verification failed: %s", exc)
            # Keep previous decision if available; otherwise treat as unsupported for now.
            self._forum_chat_checked_at = now
            if self._forum_chat_supported is None:
                self._forum_chat_supported = False
            return bool(self._forum_chat_supported)

    def _parse_callback(self, cb: dict, raw: dict) -> EventEnvelope:
        sender = cb.get("from", {})
        msg = cb.get("message", {})
        chat = msg.get("chat", {})
        display = sender.get("username") or sender.get("first_name", "unknown")

        thread_id = msg.get("message_thread_id")
        metadata: dict[str, Any] = {}
        if thread_id is not None:
            metadata["thread_id"] = str(thread_id)
        # Preserve the callback message_id so callers can answer/edit it
        if msg.get("message_id"):
            metadata["callback_message_id"] = str(msg["message_id"])
        if cb.get("id"):
            metadata["callback_query_id"] = str(cb["id"])
        if cb.get("data"):
            metadata["callback_data"] = str(cb["data"])

        return EventEnvelope(
            source=EventSource.telegram,
            event_type=EventType.callback,
            channel_id=str(chat.get("id", "")),
            user_id=str(sender.get("id", "")),
            user_display_name=display,
            text=cb.get("data"),
            raw=raw,
            metadata=metadata,
        )

    # ── Outbound ──────────────────────────────────────────────────────────────

    async def send_message(
        self, channel_id: str, text: str, **kwargs: Any
    ) -> bool:
        """Send a text message.

        Supports:
          thread_id (str|int)  — send into a forum topic / supergroup thread
          reply_markup (dict)  — InlineKeyboardMarkup for approval buttons
          parse_mode (str)     — "HTML" | "Markdown" | "MarkdownV2"
        """
        if not self._token:
            logger.warning("Telegram bot token not configured")
            return False

        url = f"{TELEGRAM_API}{self._token}/sendMessage"
        payload: dict[str, Any] = {"chat_id": channel_id, "text": text}

        # Thread / forum topic support
        thread_id = kwargs.pop("thread_id", None)
        if thread_id is not None:
            payload["message_thread_id"] = int(thread_id)

        # Forward any remaining kwargs (parse_mode, reply_markup, etc.)
        payload.update(kwargs)

        try:
            resp = await self._client.post(url, json=payload)
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.error("Telegram sendMessage failed: %s", exc)
            return False

    async def edit_message(
        self,
        channel_id: str,
        message_id: str | int,
        text: str,
        **kwargs: Any,
    ) -> bool:
        """Edit an existing message (e.g. to update approval button states)."""
        if not self._token:
            return False
        url = f"{TELEGRAM_API}{self._token}/editMessageText"
        payload: dict[str, Any] = {
            "chat_id": channel_id,
            "message_id": int(message_id),
            "text": text,
            **kwargs,
        }
        try:
            resp = await self._client.post(url, json=payload)
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.error("Telegram editMessageText failed: %s", exc)
            return False

    async def answer_callback_query(
        self,
        callback_query_id: str,
        text: str = "",
    ) -> bool:
        """Acknowledge a Telegram callback_query (required to stop the loading spinner)."""
        if not self._token:
            return False
        url = f"{TELEGRAM_API}{self._token}/answerCallbackQuery"
        try:
            resp = await self._client.post(
                url, json={"callback_query_id": callback_query_id, "text": text}
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.error("Telegram answerCallbackQuery failed: %s", exc)
            return False

    async def create_forum_topic(
        self,
        chat_id: str | int,
        name: str,
        icon_color: int | None = None,
    ) -> dict | None:
        """Create a forum topic in a supergroup. Returns the topic dict or None on error.

        The returned dict contains at minimum: {"message_thread_id": <int>, "name": <str>}
        """
        if not self._token:
            return None
        url = f"{TELEGRAM_API}{self._token}/createForumTopic"
        payload: dict[str, Any] = {"chat_id": int(chat_id), "name": name[:128]}
        if icon_color is not None:
            payload["icon_color"] = icon_color
        try:
            resp = await self._client.post(url, json=payload)
            data = resp.json()
            if data.get("ok"):
                return data.get("result")
            description = str(data.get("description", "")).lower()
            if "not enough rights" in description:
                self._forum_topic_create_supported = False
                logger.warning(
                    "Telegram bot lacks rights to create forum topics in chat %s; "
                    "disabling auto topic creation fallback.",
                    chat_id,
                )
            logger.error("Telegram createForumTopic failed: %s", data)
            return None
        except Exception as exc:
            logger.error("Telegram createForumTopic error: %s", exc)
            return None

    def _cache_group_topic_name(self, chat_id: str | int, topic_id: str | int, topic_name: str) -> None:
        name = str(topic_name or "").strip()
        if not name:
            return
        chat_id_str = str(chat_id)
        topic_id_str = str(topic_id)
        if chat_id_str not in self._group_topic_name_cache:
            self._group_topic_name_cache[chat_id_str] = {}
        self._group_topic_name_cache[chat_id_str][topic_id_str] = name

    def _get_cached_group_topic_name(self, chat_id: str | int, topic_id: str | int) -> str | None:
        return self._group_topic_name_cache.get(str(chat_id), {}).get(str(topic_id))

    def _update_group_topic_cache_from_message(self, msg: dict) -> None:
        """Learn topic names from Telegram service payloads.

        Bot API does not provide a getForumTopic endpoint; instead we capture names when
        forum_topic_created/forum_topic_edited events are delivered.
        """
        chat = msg.get("chat", {})
        chat_type = str(chat.get("type", ""))
        if chat_type not in ("group", "supergroup"):
            return

        thread_id = msg.get("message_thread_id")
        if thread_id is None:
            return

        chat_id = str(chat.get("id", ""))
        if not chat_id:
            return

        created = msg.get("forum_topic_created") or {}
        created_name = str(created.get("name", "")).strip()
        if created_name:
            self._cache_group_topic_name(chat_id, thread_id, created_name)
            return

        edited = msg.get("forum_topic_edited") or {}
        edited_name = str(edited.get("name", "")).strip()
        if edited_name:
            self._cache_group_topic_name(chat_id, thread_id, edited_name)
