"""CLI entrypoint to sync Telegram slash commands."""

from __future__ import annotations

import asyncio
import logging

from ..config import settings
from ..integrations.telegram_command_sync import sync_telegram_commands

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def _run() -> int:
    try:
        synced = await sync_telegram_commands(
            logger=logger,
            bot_token=settings.telegram_bot_token,
            agent_url=settings.agent_url,
        )
        if synced == 0:
            logger.info("Telegram command sync skipped or no commands updated")
        return 0
    except Exception as exc:
        logger.error("Telegram command sync failed: %s", exc)
        return 1


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())