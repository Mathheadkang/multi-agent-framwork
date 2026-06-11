"""Integration tests for orchestrator endpoints."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest
import respx
import httpx
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.main import app
from app.store import Base


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
async def test_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
def async_client(test_engine):
    import app.main as main_mod
    test_session = async_sessionmaker(test_engine, expire_on_commit=False)

    with patch.object(main_mod, "SessionLocal", test_session):
        with patch("app.store.engine", test_engine):
            with patch("app.main.init_db", new=AsyncMock()):
                yield AsyncClient(
                    transport=ASGITransport(app=app),
                    base_url="http://test",
                )


# ── GET /health ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_health(async_client):
    async with async_client as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["service"] == "orchestrator"


# ── POST /plan/execute ────────────────────────────────────────────────────────

_PLAN_PAYLOAD = {
    "plan_id": "plan-test-1",
    "title": "Build MVP",
    "goal": "Build a minimum viable product",
    "divisions": ["engineering"],
    "steps": ["Set up repo", "Write API", "Deploy"],
    "acceptance_criteria": ["API returns 200"],
}


@pytest.mark.asyncio
async def test_execute_plan_returns_accepted(async_client):
    """POST /plan/execute should return immediately with status=awaiting_approval."""
    with respx.mock:
        respx.post("http://localhost:8001/task").mock(
            return_value=httpx.Response(200, json={"ok": True, "status": "awaiting_approval"})
        )
        async with async_client as client:
            resp = await client.post("/plan/execute", json=_PLAN_PAYLOAD)

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["status"] == "awaiting_approval"
    assert "global_id" in body


@pytest.mark.asyncio
async def test_execute_plan_generates_unique_global_ids(async_client):
    with respx.mock:
        respx.post("http://localhost:8001/task").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        async with async_client as client:
            r1 = await client.post("/plan/execute", json={**_PLAN_PAYLOAD, "plan_id": "p1"})
            r2 = await client.post("/plan/execute", json={**_PLAN_PAYLOAD, "plan_id": "p2"})

    assert r1.json()["global_id"] != r2.json()["global_id"]


@pytest.mark.asyncio
async def test_execute_plan_does_not_dispatch_immediately(async_client):
    """POST /plan/execute waits for user approval — no immediate dispatch to workers."""
    from unittest.mock import AsyncMock, patch
    import app.global_orchestrator as go_mod

    mock_start = AsyncMock(return_value="test-global-id")
    with patch.object(go_mod.global_orchestrator, "start", mock_start):
        async with async_client as client:
            resp = await client.post("/plan/execute", json=_PLAN_PAYLOAD)

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "awaiting_approval"
    mock_start.assert_called_once()


@pytest.mark.asyncio
async def test_telegram_callback_approve_calls_handle_callback(async_client):
    """POST /callbacks/telegram with gdiv: prefix → global_orchestrator.handle_callback."""
    from unittest.mock import AsyncMock, patch
    import app.global_orchestrator as go_mod

    mock_handle = AsyncMock()
    with patch.object(go_mod.global_orchestrator, "handle_callback", mock_handle):
        async with async_client as client:
            resp = await client.post("/callbacks/telegram", json={
                "metadata": {"callback_data": "gdiv:abc123:approve"},
            })

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    mock_handle.assert_called_once()


@pytest.mark.asyncio
async def test_telegram_callback_non_gdiv_skipped(async_client):
    """Non-gdiv callback_data is skipped without error."""
    async with async_client as client:
        resp = await client.post("/callbacks/telegram", json={
            "metadata": {"callback_data": "other:stuff"},
        })
    assert resp.status_code == 200
    assert resp.json()["skipped"] is True


@pytest.mark.asyncio
async def test_feedback_endpoint_calls_handle_feedback(async_client):
    """POST /feedback/{id} with non-empty text → global_orchestrator.handle_feedback."""
    from unittest.mock import AsyncMock, patch
    import app.global_orchestrator as go_mod

    mock_handle = AsyncMock()
    with patch.object(go_mod.global_orchestrator, "handle_feedback", mock_handle):
        async with async_client as client:
            resp = await client.post("/feedback/global-1", json={
                "text": "Please focus on the auth module first.",
            })

    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    mock_handle.assert_called_once()


@pytest.mark.asyncio
async def test_feedback_endpoint_skips_empty_text(async_client):
    """POST /feedback/{id} with empty text → skipped."""
    async with async_client as client:
        resp = await client.post("/feedback/global-1", json={"text": ""})
    assert resp.status_code == 200
    assert resp.json()["skipped"] is True


# ── POST /task/result ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_task_result_accepted(async_client):
    """POST /task/result should store result and return ok."""
    # First create a global contract
    with respx.mock:
        respx.post("http://localhost:8001/task").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        async with async_client as client:
            exec_resp = await client.post("/plan/execute", json=_PLAN_PAYLOAD)
            global_id = exec_resp.json()["global_id"]

            await asyncio.sleep(0.1)

            result_resp = await client.post("/task/result", json={
                "task_id": "task-1",
                "global_id": global_id,
                "agent_key": "engineering/coder",
                "status": "complete",
                "output": "All done!",
            })

    assert result_resp.status_code == 200
    assert result_resp.json()["ok"] is True


# ── GET /plan/{global_id}/status ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_plan_status_not_found(async_client):
    async with async_client as client:
        resp = await client.get("/plan/nonexistent/status")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_plan_status_after_execute(async_client):
    with respx.mock:
        respx.post("http://localhost:8001/task").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        async with async_client as client:
            exec_resp = await client.post("/plan/execute", json=_PLAN_PAYLOAD)
            global_id = exec_resp.json()["global_id"]
            await asyncio.sleep(0.1)

            status_resp = await client.get(f"/plan/{global_id}/status")

    assert status_resp.status_code == 200
    body = status_resp.json()
    assert body["global_id"] == global_id
    assert body["plan_id"] == _PLAN_PAYLOAD["plan_id"]
    assert "status" in body
    assert "task_results" in body


@pytest.mark.asyncio
async def test_plan_status_shows_task_results(async_client):
    with respx.mock:
        respx.post("http://localhost:8001/task").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        async with async_client as client:
            exec_resp = await client.post("/plan/execute", json=_PLAN_PAYLOAD)
            global_id = exec_resp.json()["global_id"]
            await asyncio.sleep(0.1)

            await client.post("/task/result", json={
                "task_id": "task-x",
                "global_id": global_id,
                "agent_key": "engineering/coder",
                "status": "complete",
                "output": "Feature shipped!",
            })

            status_resp = await client.get(f"/plan/{global_id}/status")

    body = status_resp.json()
    assert len(body["task_results"]) == 1
    assert body["task_results"][0]["agent_key"] == "engineering/coder"
    assert body["task_results"][0]["output"] == "Feature shipped!"
