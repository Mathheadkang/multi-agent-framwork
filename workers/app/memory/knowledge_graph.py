"""Knowledge graph helpers — per-agent/division persistent facts via Memory service."""

from __future__ import annotations

import os

import httpx

_BASE_URL = os.environ.get("MEMORY_SERVICE_URL", "http://memory:8004")


async def store_knowledge(
    agent_id: str,
    label: str,
    name: str,
    properties: dict,
    tags: list[str] | None = None,
) -> str:
    """Upsert a knowledge-graph node.  Returns the node ID."""
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{_BASE_URL}/knowledge",
            json={
                "agent_id": agent_id,
                "label": label,
                "name": name,
                "properties": properties,
                "tags": tags or [],
            },
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()["id"]


async def query_knowledge(
    agent_id: str,
    query: str,
    tags: list[str] | None = None,
) -> list[dict]:
    """Search knowledge-graph nodes for the given agent.  Returns list of node dicts."""
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{_BASE_URL}/knowledge/{agent_id}",
            params={"q": query, "tags": ",".join(tags or [])},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json().get("nodes", [])
