"""Gateway FastAPI application — adapter registration, lifespan, health."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI

from .adapters.discord import DiscordAdapter
from .adapters.feishu import FeishuAdapter
from .adapters.telegram import TelegramAdapter
from .adapters.wechat import WeChatAdapter
from .api.inbound import mount_adapters
from .api.outbound import register_adapters
from .api.outbound import router as outbound_router
from .api.ws import router as ws_router
from .bus import bus
from .config import settings

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def _build_adapters() -> list:
    adapters = []

    if settings.telegram_bot_token:
        adapters.append(TelegramAdapter())
        logger.info("Telegram adapter enabled")

    if settings.discord_public_key or settings.discord_bot_token:
        adapters.append(DiscordAdapter())
        logger.info("Discord adapter enabled")

    if settings.wechat_token:
        adapters.append(WeChatAdapter())
        logger.info("WeChat adapter enabled")

    if settings.feishu_app_id:
        adapters.append(FeishuAdapter())
        logger.info("Feishu adapter enabled")

    return adapters


def create_app() -> FastAPI:
    adapters = _build_adapters()
    adapter_map = {a.source_name: a for a in adapters}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        # Start the worker, planner, and orchestrator forward loops
        forward_task = asyncio.create_task(
            bus.run(settings.agent_url), name="agent-forward"
        )
        planner_task = asyncio.create_task(
            bus.run_planner(settings.planner_url), name="planner-forward"
        )
        orchestrator_task = asyncio.create_task(
            bus.run_orchestrator(settings.orchestrator_url), name="orchestrator-forward"
        )
        monitor_task = asyncio.create_task(
            bus.run_discord_monitor(), name="discord-bus-monitor"
        )

        # Run per-adapter startup hooks (e.g. Telegram webhook registration)
        for adapter in adapters:
            await adapter.setup()

        logger.info("Gateway started")
        yield

        # Graceful shutdown
        forward_task.cancel()
        planner_task.cancel()
        orchestrator_task.cancel()
        monitor_task.cancel()
        await asyncio.gather(
            forward_task,
            planner_task,
            orchestrator_task,
            monitor_task,
            return_exceptions=True,
        )

        for adapter in adapters:
            await adapter.shutdown()

        logger.info("Gateway shutdown complete")

    application = FastAPI(
        title="AI Services Gateway",
        version="0.1.0",
        lifespan=lifespan,
    )

    mount_adapters(application, adapters)
    register_adapters(adapter_map)

    application.include_router(outbound_router)
    application.include_router(ws_router)

    @application.get("/health")
    async def health() -> dict:
        return {"status": "ok", "adapters": list(adapter_map.keys())}

    return application


app = create_app()
