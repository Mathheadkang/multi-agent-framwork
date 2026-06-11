"""Vector store helpers — full-text searchable trajectories via Memory service."""

from __future__ import annotations

import os

import httpx

_BASE_URL = os.environ.get("MEMORY_SERVICE_URL", "http://memory:8004")


async def store_trajectory(
    agent_id: str,
    task_id: str,
    content: str,
    tags: list[str] | None = None,
) -> str:
    """Persist an agent trajectory for future retrieval.  Returns the entry ID."""
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{_BASE_URL}/trajectories",
            json={
                "agent_id": agent_id,
                "task_id": task_id,
                "content": content,
                "tags": tags or [],
            },
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()["id"]


async def retrieve_trajectories(
    query: str,
    tags: list[str] | None = None,
    top_k: int = 5,
) -> list[dict]:
    """Semantic search over stored trajectories.  Returns top_k matches."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{_BASE_URL}/trajectories/search",
            params={"q": query, "tags": ",".join(tags or []), "top_k": top_k},
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json().get("results", [])
