"""Integration tests for memory service API endpoints."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.main import app
from app.backends.postgres_json import Base, PostgresJsonBackend
from app.models import MemoryTier


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
async def test_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
def api_client(test_engine):
    import app.main as main_mod
    test_backend = PostgresJsonBackend.__new__(PostgresJsonBackend)
    test_backend._engine = test_engine
    test_backend._session = async_sessionmaker(test_engine, expire_on_commit=False)

    with patch.object(main_mod, "backend", test_backend):
        yield AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ── POST /memory/store ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_store_returns_record_id(api_client):
    async with api_client as client:
        resp = await client.post("/memory/store", json={
            "agent_id": "engineering/backend",
            "tier": "working",
            "content": "Tool call: create_file",
            "tags": ["project:saas"],
        })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["record_id"] != ""


@pytest.mark.asyncio
async def test_store_vector_tier(api_client):
    async with api_client as client:
        resp = await client.post("/memory/store", json={
            "agent_id": "engineering/backend",
            "tier": "vector",
            "content": "Built JWT auth API",
            "tags": ["project:saas", "type:trajectory"],
        })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


# ── POST /memory/retrieve ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_retrieve_empty(api_client):
    async with api_client as client:
        resp = await client.post("/memory/retrieve", json={"query_text": "nothing here"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["results"] == []
    assert body["total_found"] == 0


@pytest.mark.asyncio
async def test_store_then_retrieve(api_client):
    async with api_client as client:
        await client.post("/memory/store", json={
            "agent_id": "eng/coder",
            "tier": "vector",
            "content": "Fixed the authentication bug with bcrypt",
            "tags": ["project:myapp", "type:trajectory"],
        })
        resp = await client.post("/memory/retrieve", json={
            "query_text": "authentication",
            "tags": ["project:myapp"],
        })
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_found"] == 1
    assert "authentication" in body["results"][0]["record"]["content"]


@pytest.mark.asyncio
async def test_retrieve_tag_filter(api_client):
    async with api_client as client:
        # Store two records with different types
        await client.post("/memory/store", json={
            "agent_id": "a", "tier": "vector",
            "content": "backend schema designed",
            "tags": ["project:p", "type:schema"],
        })
        await client.post("/memory/store", json={
            "agent_id": "a", "tier": "vector",
            "content": "frontend components built",
            "tags": ["project:p", "type:component"],
        })
        # Only fetch type:schema
        resp = await client.post("/memory/retrieve", json={
            "query_text": "",
            "tags": ["project:p", "type:schema"],
        })
    assert resp.json()["total_found"] == 1
    assert "schema" in resp.json()["results"][0]["record"]["content"]


# ── DELETE /memory/{id} ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delete_existing(api_client):
    async with api_client as client:
        store_resp = await client.post("/memory/store", json={
            "agent_id": "a", "tier": "working", "content": "to delete",
        })
        record_id = store_resp.json()["record_id"]

        del_resp = await client.delete(f"/memory/{record_id}")
    assert del_resp.status_code == 200
    assert del_resp.json()["ok"] is True


@pytest.mark.asyncio
async def test_delete_nonexistent(api_client):
    async with api_client as client:
        resp = await client.delete("/memory/does-not-exist")
    assert resp.status_code == 404


# ── DELETE /memory/task/{task_id} ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delete_task_memory(api_client):
    async with api_client as client:
        for _ in range(3):
            await client.post("/memory/store", json={
                "agent_id": "a", "task_id": "task-99",
                "tier": "working", "content": "work item",
            })
        resp = await client.delete("/memory/task/task-99")
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 3


# ── GET /memory/health ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health(api_client):
    async with api_client as client:
        resp = await client.get("/memory/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "memory"
