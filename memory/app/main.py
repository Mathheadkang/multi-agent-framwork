"""Memory service — unified three-tier memory storage and retrieval.

Tiers:
  working   — per-task ephemeral state (tool calls, partial output, progress notes)
  knowledge — per-agent persistent facts and knowledge graph nodes
  vector    — global trajectory store, full-text searchable (pgvector upgrade path)

Tags follow "key:value" convention for multi-dimensional filtering:
  "project:my-saas"          → scope to a project
  "from:engineering/backend" → produced by this agent
  "to:engineering/frontend"  → intended for this agent
  "type:api-spec"            → artifact classification
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, HTTPException

from .backends.base import MemoryBackend
from .backends.postgres_json import PostgresJsonBackend
from .config import settings
from .models import (
    MemoryQuery,
    MemoryRecord,
    MemoryRetrieveResponse,
    MemoryStoreResponse,
)

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Backend is module-level so tests can patch it
backend: MemoryBackend = PostgresJsonBackend(database_url=settings.database_url)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    if isinstance(backend, PostgresJsonBackend):
        await backend.init()
    logger.info("Memory service started — backend: %s", type(backend).__name__)
    yield
    if isinstance(backend, PostgresJsonBackend):
        await backend.dispose()
    logger.info("Memory service shutdown")


app = FastAPI(title="Memory Service", version="1.0.0", lifespan=lifespan)


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.post("/memory/store", response_model=MemoryStoreResponse)
async def store_memory(record: MemoryRecord) -> MemoryStoreResponse:
    """Store a memory record.

    Example (working memory — tool call):
        POST /memory/store
        {
            "agent_id": "engineering/backend",
            "task_id": "task-123",
            "tier": "working",
            "content": "Called create_file('api/auth.py'): success",
            "metadata": {"key": "tool_calls"},
            "tags": ["project:my-saas", "from:engineering/backend"]
        }

    Example (trajectory — completed task):
        POST /memory/store
        {
            "agent_id": "engineering/backend",
            "task_id": "task-123",
            "tier": "vector",
            "content": "Built JWT auth API with refresh token rotation",
            "tags": ["project:my-saas", "from:engineering/backend",
                     "to:engineering/frontend", "type:trajectory"]
        }
    """
    record_id = await backend.store(record)
    return MemoryStoreResponse(record_id=record_id, ok=True)


@app.post("/memory/retrieve", response_model=MemoryRetrieveResponse)
async def retrieve_memory(query: MemoryQuery) -> MemoryRetrieveResponse:
    """Retrieve top-k relevant memories.

    Tag filter is AND semantics — all specified tags must be present.

    Example (find trajectories for a project, excluding working memory):
        POST /memory/retrieve
        {
            "query_text": "JWT authentication",
            "tier": "vector",
            "tags": ["project:my-saas"],
            "top_k": 5
        }

    Example (find knowledge produced by the backend agent for the frontend):
        POST /memory/retrieve
        {
            "query_text": "API spec",
            "tags": ["to:engineering/frontend", "type:api-spec"],
            "top_k": 3
        }
    """
    return await backend.retrieve(query)


@app.delete("/memory/{record_id}")
async def delete_memory(record_id: str) -> dict:
    """Delete a specific memory record by ID."""
    deleted = await backend.delete(record_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Record not found")
    return {"ok": True, "record_id": record_id}


@app.delete("/memory/task/{task_id}")
async def delete_task_memory(task_id: str) -> dict:
    """Delete all working memory for a task (called on task completion)."""
    count = await backend.delete_by_task(task_id)
    return {"ok": True, "task_id": task_id, "deleted": count}


@app.get("/memory/health")
async def health() -> dict:
    """Backend health + record count."""
    info = await backend.health()
    return {"status": "ok", "service": "memory", **info}
