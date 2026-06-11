"""Shared Discord slash-command sync helpers."""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

DISCORD_API = "https://discord.com/api/v10"
COMMAND_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


def normalize_description(text: str, fallback: str) -> str:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        cleaned = fallback
    return cleaned[:100]


def to_discord_commands(
    manifest_commands: list[dict[str, Any]],
    logger: logging.Logger,
) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    for item in manifest_commands:
        command = str(item.get("command", "")).strip().lower()
        if not COMMAND_NAME_RE.fullmatch(command):
            logger.warning("Skipping invalid Discord command from manifest: %r", command)
            continue
        description = normalize_description(str(item.get("description", "")), f"Run /{command}")
        commands.append({"name": command, "description": description, "type": 1})
    return commands


async def sync_discord_commands(
    *,
    logger: logging.Logger,
    bot_token: str,
    application_id: str,
    agent_url: str,
    guild_id: str = "",
    timeout: float = 10,
) -> int:
    """Sync slash commands from AI-agent /commands manifest to Discord.

    Returns number of synced commands.
    Returns 0 when missing required config (skip behavior).
    Raises on network/protocol errors.
    """
    if not bot_token:
        logger.info("DISCORD_BOT_TOKEN not set; skipping Discord command sync")
        return 0
    if not application_id:
        logger.info("DISCORD_APPLICATION_ID not set; skipping Discord command sync")
        return 0

    manifest_url = f"{agent_url.rstrip('/')}/commands"
    if guild_id:
        set_commands_url = f"{DISCORD_API}/applications/{application_id}/guilds/{guild_id}/commands"
        target = f"guild {guild_id}"
    else:
        set_commands_url = f"{DISCORD_API}/applications/{application_id}/commands"
        target = "global"

    async with httpx.AsyncClient(
        timeout=timeout,
        headers={"Authorization": f"Bot {bot_token}"},
    ) as client:
        resp = await client.get(manifest_url)
        resp.raise_for_status()
        data = resp.json()

        manifest_commands = data.get("commands") if isinstance(data, dict) else None
        if not isinstance(manifest_commands, list):
            raise ValueError(f"Invalid command manifest from {manifest_url}: missing commands list")

        commands = to_discord_commands(manifest_commands, logger)
        if not commands:
            logger.warning("No valid Discord commands to sync")
            return 0

        put_resp = await client.put(set_commands_url, json=commands)
        put_resp.raise_for_status()

        # If we sync to a guild for fast propagation, clear global commands so
        # stale historical commands do not continue to appear.
        if guild_id:
            clear_global_url = f"{DISCORD_API}/applications/{application_id}/commands"
            clear_resp = await client.put(clear_global_url, json=[])
            clear_resp.raise_for_status()

    logger.info("Discord slash commands synced: %d command(s) (%s)", len(commands), target)
    return len(commands)
