"""Discord adapter supporting webhook mode and gateway mode, with per-agent channel provisioning."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import logging
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from ..bus import bus
from ..config import settings
from ..integrations.discord_command_sync import sync_discord_commands
from ..models import EventEnvelope, EventSource, EventType
from .base import ChannelAdapter

logger = logging.getLogger(__name__)

DISCORD_API = "https://discord.com/api/v10"

# Interaction types
PING = 1
APPLICATION_COMMAND = 2
MESSAGE_COMPONENT = 3

INTERACTION_CREATE = "INTERACTION_CREATE"

# Discord channel types
CHANNEL_TYPE_TEXT = 0
CHANNEL_TYPE_CATEGORY = 4


def _normalize_mode(value: str) -> str:
    mode = (value or "").strip().lower()
    if mode in {"webhook", "gateway", "both"}:
        return mode
    return "gateway"


def _render_interaction_options(options: list[dict] | None) -> str:
    if not options:
        return ""
    parts: list[str] = []
    for item in options:
        name = str(item.get("name", "")).strip()
        value = item.get("value")
        if not name:
            continue
        if isinstance(value, str):
            parts.append(value)
        elif value is not None:
            parts.append(f"{name}:{value}")
        nested = item.get("options")
        if isinstance(nested, list):
            nested_text = _render_interaction_options(nested)
            if nested_text:
                parts.append(nested_text)
    return " ".join(parts).strip()


class DiscordAdapter(ChannelAdapter):
    @property
    def source_name(self) -> str:
        return "discord"

    def __init__(self) -> None:
        self._public_key = settings.discord_public_key
        self._bot_token = settings.discord_bot_token
        self._application_id = settings.discord_application_id
        self._mode = _normalize_mode(settings.discord_mode)
        self._gateway_task: asyncio.Task | None = None
        self._provision_task: asyncio.Task | None = None
        self._gateway_client: Any | None = None
        # Mapping key: telegram mirror session key -> discord thread channel id
        self._telegram_mirror_threads: dict[str, str] = {}
        self._client = httpx.AsyncClient(
            timeout=10,
            headers={"Authorization": f"Bot {self._bot_token}"},
        )

    def get_router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/adapters/discord/webhook")
        async def discord_webhook(
            request: Request,
            x_signature_ed25519: str = Header(default=""),
            x_signature_timestamp: str = Header(default=""),
        ) -> dict:
            if self._mode not in {"webhook", "both"}:
                raise HTTPException(status_code=404, detail="Discord webhook mode disabled")

            body = await request.body()
            self._verify_signature(x_signature_ed25519, x_signature_timestamp, body)

            payload: dict = await request.json()

            if payload.get("type") == PING:
                return {"type": 1}

            events = await self.parse_inbound(request)
            for event in events:
                await bus.publish(event)
            return {"type": 5}

        return router

    async def setup(self) -> None:
        if self._mode in {"gateway", "both"}:
            await self._start_gateway_listener()
        if self._mode in {"gateway", "both"}:
            await self._sync_commands()
        if settings.reset_state_on_startup:
            await self._reset_testing_channels()
            self._telegram_mirror_threads.clear()
        await self._provision_agent_channels()
        if settings.discord_provision_sync_seconds > 0:
            self._provision_task = asyncio.create_task(
                self._provision_loop(),
                name="discord-provision-loop",
            )

    async def _reset_testing_channels(self) -> None:
        """Delete test history channels so Discord messages/threads reset on startup."""
        if not settings.discord_monitor_guild_id or not self._bot_token:
            return
        guild_id = settings.discord_monitor_guild_id
        targets = {"planning", "bus-monitor", "agent-bus-monitor", "planner"}
        try:
            async with httpx.AsyncClient(
                timeout=15,
                headers={"Authorization": f"Bot {self._bot_token}"},
            ) as client:
                resp = await client.get(f"{DISCORD_API}/guilds/{guild_id}/channels")
                if resp.status_code == 403:
                    logger.warning("Discord reset skipped: missing permissions to list guild channels")
                    return
                resp.raise_for_status()
                channels: list[dict] = resp.json()
                for ch in channels:
                    if ch.get("type") != CHANNEL_TYPE_TEXT:
                        continue
                    name = str(ch.get("name", "")).strip().lower()
                    if name not in targets:
                        continue
                    ch_id = str(ch.get("id", ""))
                    if not ch_id:
                        continue
                    del_resp = await client.delete(f"{DISCORD_API}/channels/{ch_id}")
                    if del_resp.status_code not in (200, 204):
                        logger.warning("Failed to delete Discord channel #%s during reset: %s", name, del_resp.text)
                        continue
                    logger.info("Deleted Discord test channel #%s on startup reset", name)
        except Exception as exc:
            logger.warning("Discord startup reset failed: %s", exc)

    async def shutdown(self) -> None:
        if self._provision_task:
            self._provision_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._provision_task
            self._provision_task = None

        if self._gateway_task:
            self._gateway_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._gateway_task
            self._gateway_task = None

        if self._gateway_client:
            await self._gateway_client.close()
            self._gateway_client = None

        await self._client.aclose()

    # ── Gateway listener ──────────────────────────────────────────────────────

    async def _start_gateway_listener(self) -> None:
        if not self._bot_token:
            logger.warning("DISCORD_BOT_TOKEN missing; cannot start Discord gateway mode")
            return
        if self._gateway_task:
            return

        discord_lib = importlib.import_module("discord")

        intents = discord_lib.Intents.default()
        intents.message_content = True
        intents.guild_messages = True
        intents.dm_messages = True

        class GatewayClient(discord_lib.Client):
            async def on_ready(self) -> None:  # type: ignore[override]
                logger.info("Discord gateway connected as %s", self.user)

            async def on_message(self, message: Any) -> None:  # type: ignore[override]
                if message.author.bot:
                    return
                text = (message.content or "").strip()
                if not text:
                    return

                # Capture thread_id if message is inside a thread
                thread_id = ""
                if hasattr(message.channel, "parent_id") and message.channel.parent_id:
                    # message is in a thread
                    thread_id = str(message.channel.id)
                    channel_id = str(message.channel.parent_id)
                else:
                    channel_id = str(message.channel.id)

                metadata: dict[str, Any] = {}
                if thread_id:
                    metadata["thread_id"] = thread_id

                event = EventEnvelope(
                    source=EventSource.discord,
                    event_type=EventType.command if text.startswith("/") else EventType.message,
                    channel_id=channel_id,
                    user_id=str(message.author.id),
                    user_display_name=message.author.display_name,
                    text=text,
                    raw={
                        "message_id": str(message.id),
                        "guild_id": str(message.guild.id) if message.guild else "",
                        "thread_id": thread_id,
                    },
                    metadata=metadata,
                )
                await bus.publish(event)

            async def on_socket_raw_receive(self, msg: str | bytes) -> None:  # type: ignore[override]
                if isinstance(msg, bytes):
                    return
                try:
                    payload = json.loads(msg)
                except Exception:
                    return

                if payload.get("t") != INTERACTION_CREATE:
                    return

                data = payload.get("d") or {}
                if data.get("type") != APPLICATION_COMMAND:
                    return

                user = (data.get("member") or {}).get("user") or data.get("user") or {}
                command = (data.get("data") or {}).get("name") or ""
                options = (data.get("data") or {}).get("options")
                option_text = _render_interaction_options(
                    options if isinstance(options, list) else None
                )
                text = f"/{command} {option_text}".strip()
                event = EventEnvelope(
                    source=EventSource.discord,
                    event_type=EventType.command,
                    channel_id=str(data.get("channel_id", "")),
                    user_id=str(user.get("id", "")),
                    user_display_name=str(user.get("username", "unknown")),
                    text=text,
                    raw=data,
                )
                await bus.publish(event)

        self._gateway_client = GatewayClient(intents=intents)

        async def _runner() -> None:
            try:
                client = self._gateway_client
                if client is None:
                    return
                await client.start(self._bot_token)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Discord gateway client stopped: %s", exc)

        self._gateway_task = asyncio.create_task(_runner(), name="discord-gateway-client")
        logger.info("Discord gateway mode started")

    async def _sync_commands(self) -> None:
        last_exc: Exception | None = None
        for attempt in range(1, 6):
            try:
                await sync_discord_commands(
                    logger=logger,
                    bot_token=self._bot_token,
                    application_id=self._application_id,
                    agent_url=settings.planner_url,
                    guild_id=settings.discord_monitor_guild_id,
                )
                return
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "Discord command sync attempt %d/5 failed: %s",
                    attempt,
                    exc,
                )
                if attempt < 5:
                    await asyncio.sleep(2 * attempt)
        logger.error("Discord command sync error: %s", last_exc)

    # ── Per-agent channel provisioning ────────────────────────────────────────

    async def _provision_agent_channels(self) -> None:
        """Create per-agent monitoring channels in the configured Discord guild.

        Layout:
          [CATEGORY: discord_monitor_category_name]
            #division-agentname  (text channel per worker agent)
          [CATEGORY: reviews]
            #review-technical
            #review-business
            #teacher

        Each channel is registered in the worker service via
        POST /internal/discord-channels so that task progress is routed there.
        """
        if not settings.discord_monitor_guild_id or not self._bot_token:
            logger.info(
                "DISCORD_MONITOR_GUILD_ID not set — skipping Discord channel provisioning"
            )
            return

        guild_id = settings.discord_monitor_guild_id
        
        try:
            async with httpx.AsyncClient(
                timeout=15,
                headers={"Authorization": f"Bot {self._bot_token}"},
            ) as client:
                # Get existing guild channels
                r = await client.get(f"{DISCORD_API}/guilds/{guild_id}/channels")
                if r.status_code == 403:
                    logger.error(
                        "Discord 403 Forbidden: Bot lacks permission to list channels in guild %s. "
                        "Ensure bot has 'Manage Channels' permissions and is positioned above target roles.",
                        guild_id,
                    )
                    return
                r.raise_for_status()
                existing: list[dict] = r.json()

                # 1. Provision worker agent channels
                await self._provision_worker_channels(client, guild_id, existing)
                
                # 2. Provision planner agent channels (reviews)
                await self._provision_planner_channels(client, guild_id, existing)

                # 3. Provision system channels used by gateway mirror/monitor.
                await self._provision_system_channels(client, guild_id)

        except Exception as exc:
            logger.error("Discord channel provisioning failed: %s", exc)

    async def _provision_system_channels(
        self, client: httpx.AsyncClient, guild_id: str
    ) -> None:
        """Ensure mirror and bus-monitor channels exist and cache their IDs.

        If env vars are already set, those IDs are preserved.
        """
        try:
            r = await client.get(f"{DISCORD_API}/guilds/{guild_id}/channels")
            if r.status_code == 403:
                logger.warning(
                    "Discord 403 Forbidden: cannot list channels for system channel provisioning"
                )
                return
            r.raise_for_status()
            channels: list[dict] = r.json()
            text_channels = [c for c in channels if c.get("type") == CHANNEL_TYPE_TEXT]

            mirror = next(
                (
                    c
                    for c in text_channels
                    if str(c.get("name", "")).strip().lower() == "planning"
                ),
                None,
            )
            if mirror is None:
                created = await self._create_text_channel(client, guild_id, "planning")
                if created:
                    mirror = created
                    logger.info("Created Discord mirror channel: #planning")

            bus_monitor = next(
                (
                    c
                    for c in text_channels
                    if str(c.get("name", "")).strip().lower() == "bus-monitor"
                ),
                None,
            )
            if bus_monitor is None:
                created = await self._create_text_channel(client, guild_id, "bus-monitor")
                if created:
                    bus_monitor = created
                    logger.info("Created Discord bus monitor channel: #bus-monitor")

            agent_bus_monitor = next(
                (
                    c
                    for c in text_channels
                    if str(c.get("name", "")).strip().lower() == "agent-bus-monitor"
                ),
                None,
            )
            if agent_bus_monitor is None:
                created = await self._create_text_channel(client, guild_id, "agent-bus-monitor")
                if created:
                    agent_bus_monitor = created
                    logger.info("Created Discord agent bus monitor channel: #agent-bus-monitor")

            if not settings.discord_mirror_channel_id and mirror:
                settings.discord_mirror_channel_id = str(mirror.get("id", ""))
                logger.info(
                    "Resolved Discord mirror channel #%s (%s)",
                    mirror.get("name", "planning"),
                    settings.discord_mirror_channel_id,
                )

            if not settings.discord_bus_monitor_channel_id and bus_monitor:
                settings.discord_bus_monitor_channel_id = str(bus_monitor.get("id", ""))
                logger.info(
                    "Resolved Discord bus monitor channel #%s (%s)",
                    bus_monitor.get("name", "bus-monitor"),
                    settings.discord_bus_monitor_channel_id,
                )

            if agent_bus_monitor:
                logger.info(
                    "Resolved Discord agent bus monitor channel #%s (%s)",
                    agent_bus_monitor.get("name", "agent-bus-monitor"),
                    agent_bus_monitor.get("id", ""),
                )
        except Exception as exc:
            logger.warning("System channel provisioning failed: %s", exc)

    async def _create_text_channel(
        self, client: httpx.AsyncClient, guild_id: str, name: str
    ) -> dict | None:
        r = await client.post(
            f"{DISCORD_API}/guilds/{guild_id}/channels",
            json={"name": name, "type": CHANNEL_TYPE_TEXT},
        )
        if r.status_code == 403:
            logger.warning("Discord 403 Forbidden: Cannot create channel #%s", name)
            return None
        r.raise_for_status()
        return r.json()

    async def _provision_loop(self) -> None:
        """Periodically re-sync division/agent Discord channels.

        This keeps Discord channel layout in sync when agents/divisions change
        without requiring a gateway restart.
        """
        interval = max(30, int(settings.discord_provision_sync_seconds))
        while True:
            try:
                await asyncio.sleep(interval)
                await self._provision_agent_channels()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Discord provisioning loop failed: %s", exc)

    async def _provision_worker_channels(
        self, client: httpx.AsyncClient, guild_id: str, existing: list[dict]
    ) -> None:
        """Create channels for worker agents under the worker category.

        If channel creation is forbidden, fall back to mapping against existing
        text channels by name so routing can still work without Manage Channels.
        """
        try:
            # Fetch agent list from worker service
            r = await client.get(f"{settings.workers_url}/agents")
            r.raise_for_status()
            agents = r.json().get("agents", [])
            if not agents:
                logger.info("No worker agents found")
                return

            category_name = settings.discord_monitor_category_name
            
            # Find or create the category
            cat = next(
                (
                    c for c in existing
                    if c.get("type") == CHANNEL_TYPE_CATEGORY
                    and c.get("name", "").lower() == category_name.lower()
                ),
                None,
            )
            if cat is None:
                r = await client.post(
                    f"{DISCORD_API}/guilds/{guild_id}/channels",
                    json={"name": category_name, "type": CHANNEL_TYPE_CATEGORY},
                )
                if r.status_code == 403:
                    logger.error(
                        "Discord 403 Forbidden: Cannot create category '%s'. "
                        "Bot needs 'Manage Channels' permission.",
                        category_name,
                    )
                    await self._register_worker_mappings_from_existing(client, agents, existing)
                    return
                r.raise_for_status()
                cat = r.json()
                logger.info("Created Discord category: %s", category_name)
            cat_id = cat["id"]

            # For each agent: find or create a text channel under the category
            for agent in agents:
                division = agent.get("division", "default")
                name = agent.get("name", "")
                if not name:
                    continue
                ch_name = f"{division}-{name}" if division != "default" else name
                ch_name = ch_name.lower().replace(" ", "-")[:100]

                ch = next(
                    (
                        c for c in existing
                        if c.get("parent_id") == cat_id
                        and c.get("name", "").lower() == ch_name
                    ),
                    None,
                )
                if ch is None:
                    r = await client.post(
                        f"{DISCORD_API}/guilds/{guild_id}/channels",
                        json={
                            "name": ch_name,
                            "type": CHANNEL_TYPE_TEXT,
                            "parent_id": cat_id,
                        },
                    )
                    if r.status_code == 403:
                        logger.warning(
                            "Discord 403 Forbidden: Cannot create channel #%s", ch_name
                        )
                        # Keep trying to map with existing channels even if create is blocked.
                        await self._register_worker_mappings_from_existing(client, [agent], existing)
                        continue
                    r.raise_for_status()
                    ch = r.json()
                    logger.info("Created Discord channel: #%s", ch_name)

                # Register mapping in worker service
                agent_key = agent.get("key") or name
                r = await client.post(
                    f"{settings.workers_url}/internal/discord-channels",
                    json={"agent_key": agent_key, "channel_id": ch["id"]},
                )
                if r.status_code not in (200, 201):
                    logger.warning(
                        "Failed to register Discord channel for %s: %s",
                        agent_key,
                        r.text,
                    )
                else:
                    logger.info(
                        "Registered Discord channel #%s → worker %s", ch_name, agent_key
                    )
        except Exception as exc:
            logger.warning("Worker channel provisioning failed: %s", exc)

    async def _register_worker_mappings_from_existing(
        self, client: httpx.AsyncClient, agents: list[dict], existing: list[dict]
    ) -> None:
        """Best-effort mapping of worker agents to pre-existing text channels.

        Matching rules (case-insensitive):
        - exact: division-agent
        - exact: agent name
        - contains: both division and agent name
        """
        text_channels = [c for c in existing if c.get("type") == CHANNEL_TYPE_TEXT]
        for agent in agents:
            division = str(agent.get("division", "default")).strip().lower()
            name = str(agent.get("name", "")).strip().lower()
            if not name:
                continue
            expected = f"{division}-{name}" if division != "default" else name
            match = next(
                (
                    c for c in text_channels
                    if str(c.get("name", "")).lower() in {expected, name}
                    or (
                        division != "default"
                        and division in str(c.get("name", "")).lower()
                        and name in str(c.get("name", "")).lower()
                    )
                ),
                None,
            )
            if not match:
                continue

            agent_key = agent.get("key")
            if not agent_key:
                agent_key = f"{division}/{name}" if division != "default" else name
            r = await client.post(
                f"{settings.workers_url}/internal/discord-channels",
                json={"agent_key": agent_key, "channel_id": match["id"]},
            )
            if r.status_code in (200, 201):
                logger.info(
                    "Mapped existing Discord channel #%s -> worker %s",
                    match.get("name", ""),
                    agent_key,
                )

    async def _provision_planner_channels(
        self, client: httpx.AsyncClient, guild_id: str, existing: list[dict]
    ) -> None:
        """Create channels for planner review agents under a 'reviews' category."""
        try:
            # Fetch command list from planner service
            r = await client.get(f"{settings.planner_url}/commands")
            r.raise_for_status()
            commands = r.json().get("commands", [])
            
            # Filter for planner agents (review, teacher, etc.)
            review_commands = [
                c for c in commands
                if c.get("kind") == "planner"
                and c.get("command") not in ["finalize", "cancel", "planner"]
            ]
            if not review_commands:
                logger.info("No planner review commands found")
                return

            category_name = "reviews"

            # Find or create the "reviews" category
            cat = next(
                (
                    c for c in existing
                    if c.get("type") == CHANNEL_TYPE_CATEGORY
                    and c.get("name", "").lower() == category_name
                ),
                None,
            )
            if cat is None:
                r = await client.post(
                    f"{DISCORD_API}/guilds/{guild_id}/channels",
                    json={"name": category_name, "type": CHANNEL_TYPE_CATEGORY},
                )
                if r.status_code == 403:
                    logger.warning(
                        "Discord 403 Forbidden: Cannot create reviews category"
                    )
                    return
                r.raise_for_status()
                cat = r.json()
                logger.info("Created Discord category: reviews")
            cat_id = cat["id"]

            # For each review command: find or create a text channel
            for cmd in review_commands:
                command_name = cmd.get("command", "").lower().replace("_", "-")
                if not command_name:
                    continue

                ch = next(
                    (
                        c for c in existing
                        if c.get("parent_id") == cat_id
                        and c.get("name", "").lower() == command_name
                    ),
                    None,
                )
                if ch is None:
                    r = await client.post(
                        f"{DISCORD_API}/guilds/{guild_id}/channels",
                        json={
                            "name": command_name,
                            "type": CHANNEL_TYPE_TEXT,
                            "parent_id": cat_id,
                        },
                    )
                    if r.status_code == 403:
                        logger.warning(
                            "Discord 403 Forbidden: Cannot create review channel #%s",
                            command_name,
                        )
                        continue
                    r.raise_for_status()
                    ch = r.json()
                    logger.info("Created Discord review channel: #%s", command_name)
                else:
                    logger.info(
                        "Review channel #%s already exists", command_name
                    )

        except Exception as exc:
            logger.warning("Planner channel provisioning failed: %s", exc)

    # ── Signature verification ────────────────────────────────────────────────

    def _verify_signature(self, sig: str, timestamp: str, body: bytes) -> None:
        if not self._public_key:
            return
        try:
            vk = VerifyKey(bytes.fromhex(self._public_key))
            vk.verify(f"{timestamp}".encode() + body, bytes.fromhex(sig))
        except (BadSignatureError, Exception) as exc:
            raise HTTPException(status_code=401, detail="Invalid signature") from exc

    # ── Inbound parsing ───────────────────────────────────────────────────────

    async def parse_inbound(self, request: Request) -> list[EventEnvelope]:
        payload: dict = await request.json()
        interaction_type = payload.get("type")
        events: list[EventEnvelope] = []

        if interaction_type == APPLICATION_COMMAND:
            events.append(self._parse_command(payload))
        elif interaction_type == MESSAGE_COMPONENT:
            events.append(self._parse_component(payload))

        return events

    def _parse_command(self, payload: dict) -> EventEnvelope:
        user = payload.get("member", {}).get("user", {}) or payload.get("user", {})
        data = payload.get("data", {})
        channel_id = str(payload.get("channel_id", ""))
        return EventEnvelope(
            source=EventSource.discord,
            event_type=EventType.command,
            channel_id=channel_id,
            user_id=str(user.get("id", "")),
            user_display_name=user.get("username", "unknown"),
            text=f"/{data.get('name', '')}",
            raw=payload,
        )

    def _parse_component(self, payload: dict) -> EventEnvelope:
        user = payload.get("member", {}).get("user", {}) or payload.get("user", {})
        data = payload.get("data", {})
        return EventEnvelope(
            source=EventSource.discord,
            event_type=EventType.callback,
            channel_id=str(payload.get("channel_id", "")),
            user_id=str(user.get("id", "")),
            user_display_name=user.get("username", "unknown"),
            text=data.get("custom_id"),
            raw=payload,
        )

    # ── Outbound ──────────────────────────────────────────────────────────────

    async def send_message(
        self, channel_id: str, text: str, **kwargs: Any
    ) -> bool:
        """Send a message to a Discord channel.

        Supports:
          thread_id (str|int)       — send into an existing thread
          create_thread (bool)      — create a new thread on this message
          thread_name (str)         — name for the new thread (with create_thread=True)
        """
        if not self._bot_token:
            logger.warning("Discord bot token not configured")
            return False

        # Thread routing
        thread_id = kwargs.pop("thread_id", None)
        create_thread = kwargs.pop("create_thread", False)
        thread_name = kwargs.pop("thread_name", "")
        telegram_thread_key = str(kwargs.pop("telegram_thread_key", "")).strip()

        if telegram_thread_key and not thread_id:
            mapped_thread = self._telegram_mirror_threads.get(telegram_thread_key)
            if mapped_thread:
                thread_id = mapped_thread
            else:
                created = await self._ensure_mirror_thread(channel_id, telegram_thread_key, thread_name)
                if created:
                    self._telegram_mirror_threads[telegram_thread_key] = created
                    thread_id = created

        # If thread_id is set, send directly into the thread channel
        target_channel = str(thread_id) if thread_id else channel_id

        url = f"{DISCORD_API}/channels/{target_channel}/messages"
        payload: dict[str, Any] = {"content": text}

        # If create_thread, wrap into a thread after sending
        try:
            resp = await self._client.post(url, json={**payload, **kwargs})
            resp.raise_for_status()

            if create_thread and thread_name:
                msg_id = resp.json().get("id")
                if msg_id:
                    await self._create_thread(channel_id, msg_id, thread_name)

            return True
        except Exception as exc:
            logger.error("Discord send failed: %s", exc)
            return False

    async def _ensure_mirror_thread(
        self,
        channel_id: str,
        thread_key: str,
        thread_name: str,
    ) -> str:
        """Create a dedicated Discord thread for a mirrored Telegram session."""
        # Seed message required by Discord API to create a thread from message.
        seed_text = f"🧵 Telegram session mirror: {thread_name or thread_key[:60]}"
        create_name = thread_name or f"tg-{thread_key[-32:]}"
        try:
            seed_resp = await self._client.post(
                f"{DISCORD_API}/channels/{channel_id}/messages",
                json={"content": seed_text[:1800]},
            )
            seed_resp.raise_for_status()
            msg_id = str(seed_resp.json().get("id", ""))
            if not msg_id:
                return ""
            created = await self._create_thread(channel_id, msg_id, create_name)
            if not created:
                return ""
            return str(created.get("id", ""))
        except Exception as exc:
            logger.warning("Failed to create Discord mirror thread for key %s: %s", thread_key, exc)
            return ""

    async def _create_thread(
        self,
        channel_id: str,
        message_id: str,
        name: str,
        auto_archive_minutes: int = 1440,
    ) -> dict | None:
        """Create a public thread on an existing message."""
        url = f"{DISCORD_API}/channels/{channel_id}/messages/{message_id}/threads"
        try:
            resp = await self._client.post(
                url,
                json={"name": name[:100], "auto_archive_duration": auto_archive_minutes},
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.error("Discord createThread failed: %s", exc)
            return None
