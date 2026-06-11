"""Shared Telegram slash-command sync helpers."""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

TELEGRAM_API = "https://api.telegram.org/bot"
COMMAND_NAME_RE = re.compile(r"^[a-z0-9_]{1,32}$")


def normalize_description(text: str, fallback: str) -> str:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        cleaned = fallback
    return cleaned[:256]


def to_telegram_commands(
    manifest_commands: list[dict[str, Any]],
    logger: logging.Logger,
) -> list[dict[str, str]]:
    commands: list[dict[str, str]] = []
    for item in manifest_commands:
        raw_command = str(item.get("command", "")).strip().lower()
        command = raw_command.replace("-", "_")
        if not COMMAND_NAME_RE.fullmatch(command):
            logger.warning("Skipping invalid Telegram command from manifest: %r", raw_command)
            continue
        if command != raw_command:
            logger.info("Telegram command normalized: %s -> %s", raw_command, command)
        description = normalize_description(str(item.get("description", "")), f"/{command}")
        commands.append({"command": command, "description": description})
    return commands


async def sync_telegram_commands(
    *,
    logger: logging.Logger,
    bot_token: str,
    agent_url: str,
    timeout: float = 10,
) -> int:
    """Sync slash commands from AI-agent /commands manifest to Telegram.

    Returns number of synced commands.
    Returns 0 when missing required config (skip behavior).
    Raises on network/protocol errors.
    """
    if not bot_token:
        logger.info("TELEGRAM_BOT_TOKEN not set; skipping Telegram command sync")
        return 0

    manifest_url = f"{agent_url.rstrip('/')}/commands"
    set_commands_url = f"{TELEGRAM_API}{bot_token}/setMyCommands"

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(manifest_url)
        resp.raise_for_status()
        data = resp.json()

        manifest_commands = data.get("commands") if isinstance(data, dict) else None
        if not isinstance(manifest_commands, list):
            raise ValueError(f"Invalid command manifest from {manifest_url}: missing commands list")

        commands = to_telegram_commands(manifest_commands, logger)
        if not commands:
            logger.warning("No valid Telegram commands to sync")
            return 0

        post_resp = await client.post(set_commands_url, json={"commands": commands})
        post_resp.raise_for_status()
        post_data = post_resp.json()
        if not post_data.get("ok"):
            raise ValueError(f"Telegram setMyCommands returned non-ok: {post_data}")

    logger.info("Telegram slash commands synced: %d command(s)", len(commands))
    return len(commands)