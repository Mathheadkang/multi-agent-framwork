"""Working memory helpers — per-task mutable state via Memory service."""

from __future__ import annotations

import os

import httpx

_BASE_URL = os.environ.get("MEMORY_SERVICE_URL", "http://memory:8004")


async def store_working(task_id: str, key: str, content: str, agent_id: str) -> str:
    """Store a working-memory entry for the given task.  Returns the entry ID."""
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{_BASE_URL}/working",
            json={"task_id": task_id, "key": key, "content": content, "agent_id": agent_id},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()["id"]


async def get_working(task_id: str, key: str) -> str | None:
    """Retrieve a working-memory value by task_id + key.  Returns None if not found."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{_BASE_URL}/working/{task_id}/{key}",
            timeout=10,
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json().get("content")


async def clear_working(task_id: str) -> int:
    """Delete all working-memory entries for the given task.  Returns deleted count."""
    async with httpx.AsyncClient() as client:
        resp = await client.delete(
            f"{_BASE_URL}/working/{task_id}",
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("deleted", 0)
