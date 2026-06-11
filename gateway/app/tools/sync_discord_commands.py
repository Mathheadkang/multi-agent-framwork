"""CLI entrypoint to sync Discord slash commands."""

from __future__ import annotations

import asyncio
import logging
import os

from ..config import settings
from ..integrations.discord_command_sync import sync_discord_commands

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def _run() -> int:
    guild_id = os.getenv("DISCORD_GUILD_ID", "").strip()
    try:
        synced = await sync_discord_commands(
            logger=logger,
            bot_token=settings.discord_bot_token,
            application_id=settings.discord_application_id,
            agent_url=settings.agent_url,
            guild_id=guild_id,
        )
        if synced == 0:
            logger.info("Discord command sync skipped or no commands updated")
        return 0
    except Exception as exc:
        logger.error("Discord command sync failed: %s", exc)
        return 1


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
