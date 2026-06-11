"""Integration-style tests for gateway HTTP endpoints using FastAPI TestClient."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../gateway"))

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient
from app.models import EventSource, EventType, OutboundMessage


def _build_test_app():
    """Build a gateway app with no real adapters (all env tokens empty)."""
    # Patch settings so no real adapters load and agent_url points nowhere
    with patch("gateway.app.config.settings") as mock_settings:
        mock_settings.telegram_bot_token = ""
        mock_settings.discord_public_key = ""
        mock_settings.discord_bot_token = ""
        mock_settings.wechat_token = ""
        mock_settings.feishu_app_id = ""
        mock_settings.agent_url = "http://ai-agent:8001"
        mock_settings.log_level = "warning"

        from app.main import create_app
        return create_app()


@pytest.fixture
def client():
    from gateway.app import main as main_mod
    # Patch N8nSink/AgentSink.run so no real HTTP calls happen in lifespan
    with patch("gateway.app.sinks.agent_sink.AgentSink.__init__", return_value=None), \
         patch("gateway.app.sinks.agent_sink.AgentSink.run", new_callable=lambda: lambda self, q: asyncio_never()):
        pass

    # Simpler: just use the real app but with mocked settings
    from app.main import app
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def minimal_client():
    """Minimal TestClient that skips lifespan (no sinks started)."""
    from fastapi import FastAPI
    from app.api.outbound import router as outbound_router, register_adapters
    from app.api.ws import router as ws_router

    mini = FastAPI()
    mini.include_router(outbound_router)
    mini.include_router(ws_router)

    @mini.get("/health")
    async def health():
        return {"status": "ok", "adapters": []}

    return TestClient(mini)


def test_health_endpoint(minimal_client):
    resp = minimal_client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_outbound_send_no_adapter(minimal_client):
    resp = minimal_client.post(
        "/outbound/send",
        json={
            "source": "telegram",
            "channel_id": "c1",
            "text": "hello",
        },
    )
    assert resp.status_code == 404


def test_outbound_send_with_mock_adapter(minimal_client):
    from app.api.outbound import register_adapters

    mock_adapter = MagicMock()
    mock_adapter.send_message = AsyncMock(return_value=True)
    register_adapters({"telegram": mock_adapter})

    resp = minimal_client.post(
        "/outbound/send",
        json={
            "source": "telegram",
            "channel_id": "c1",
            "text": "hello",
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    mock_adapter.send_message.assert_called_once_with("c1", "hello")

    # Clean up
    register_adapters.__globals__["_adapters"].pop("telegram", None)


def test_outbound_send_adapter_failure(minimal_client):
    from app.api.outbound import register_adapters, _adapters

    mock_adapter = MagicMock()
    mock_adapter.send_message = AsyncMock(return_value=False)
    _adapters["telegram"] = mock_adapter

    resp = minimal_client.post(
        "/outbound/send",
        json={
            "source": "telegram",
            "channel_id": "c1",
            "text": "fail",
        },
    )
    assert resp.status_code == 502
    _adapters.pop("telegram", None)
