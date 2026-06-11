"""Integration tests for POST /task, /task/cancel, /task/{id}/status, /divisions."""
import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import respx
import httpx
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.main import app
from app.agents.base import BaseAgent
from app.agents import registry
from app.memory.store import Base


# ── Stub agents ───────────────────────────────────────────────────────────────

class SlowAgent(BaseAgent):
    name = "slow"
    division = "engineering"
    description = "A slow agent for testing cancellation"
    capabilities = ["write_code"]
    supported_contracts = ["engineering/feature_task"]

    async def run(self, message, session_id, history, db, progress_callback=None):
        await asyncio.sleep(10)
        return "done"


class EchoAgent(BaseAgent):
    name = "echo"
    division = "engineering"
    description = "Echoes the message back"
    capabilities = ["echo"]
    supported_contracts = []

    async def run(self, message, session_id, history, db, progress_callback=None):
        if progress_callback:
            await progress_callback("streaming chunk")
        return f"echo: {message}"


_FAKE_REGISTRY: dict = {
    "engineering/echo": EchoAgent(),
    "engineering/slow": SlowAgent(),
}


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def patch_registry():
    with patch.object(registry, "_registry", _FAKE_REGISTRY):
        yield


@pytest.fixture
async def test_engine():
    """Create a fresh in-memory SQLite engine with all tables."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
def async_client(test_engine):
    """ASGI test client with DB patched to in-memory SQLite."""
    import app.main as main_mod
    test_session = async_sessionmaker(test_engine, expire_on_commit=False)

    with patch.object(main_mod, "SessionLocal", test_session):
        with patch("app.memory.store.engine", test_engine):
            with patch("app.main.init_db", new=AsyncMock()):
                yield AsyncClient(
                    transport=ASGITransport(app=app),
                    base_url="http://test",
                )


# ── POST /task ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_task_accepted_immediately(async_client):
    """POST /task should return 200 with status=accepted without waiting for agent."""
    with respx.mock:
        async with async_client as client:
            resp = await client.post("/task", json={
                "agent_key": "engineering/echo",
                "message": "hello",
            })
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["status"] == "accepted"
    assert "task_id" in body


@pytest.mark.asyncio
async def test_task_generates_task_id(async_client):
    with respx.mock:
        async with async_client as client:
            r1 = await client.post("/task", json={"agent_key": "engineering/echo", "message": "a"})
            r2 = await client.post("/task", json={"agent_key": "engineering/echo", "message": "b"})
    assert r1.json()["task_id"] != r2.json()["task_id"]


@pytest.mark.asyncio
async def test_task_uses_provided_task_id(async_client):
    with respx.mock:
        async with async_client as client:
            resp = await client.post("/task", json={
                "task_id": "my-custom-id",
                "agent_key": "engineering/echo",
                "message": "hi",
            })
    assert resp.json()["task_id"] == "my-custom-id"


# ── /task/cancel ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cancel_nonexistent_task(async_client):
    async with async_client as client:
        resp = await client.post("/task/cancel", json={"task_id": "no-such-task"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False


# ── /task/{id}/status ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_task_status_not_found(async_client):
    async with async_client as client:
        resp = await client.get("/task/no-such-task/status")
    assert resp.status_code == 404


# ── /agents ───────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_agents_endpoint(async_client):
    async with async_client as client:
        resp = await client.get("/agents")
    assert resp.status_code == 200
    body = resp.json()
    assert "agents" in body
    keys = {a["key"] for a in body["agents"]}
    assert "engineering/echo" in keys
    assert "engineering/slow" in keys


@pytest.mark.asyncio
async def test_agents_include_capabilities(async_client):
    async with async_client as client:
        resp = await client.get("/agents")
    agents = {a["key"]: a for a in resp.json()["agents"]}
    echo = agents["engineering/echo"]
    assert echo["capabilities"] == ["echo"]
    assert echo["division"] == "engineering"


# ── /divisions ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_divisions_endpoint(async_client):
    async with async_client as client:
        resp = await client.get("/divisions")
    assert resp.status_code == 200
    body = resp.json()
    assert "engineering" in body["divisions"]
    eng_names = {a["name"] for a in body["divisions"]["engineering"]}
    assert "echo" in eng_names
    assert "slow" in eng_names


# ── /health ───────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health_endpoint(async_client):
    async with async_client as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "divisions" in body
    assert "engineering" in body["divisions"]


# ── /internal/discord-channels ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_register_discord_channel(async_client):
    async with async_client as client:
        resp = await client.post(
            "/internal/discord-channels",
            json={"agent_key": "engineering/echo", "channel_id": "555"},
        )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
