"""Tests for TaskBus and DivisionRegistry."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("GATEWAY_URL", "http://localhost:8000")
os.environ.setdefault("WORKERS_URL", "http://localhost:8001")

import asyncio
import pytest

from app.bus import TaskBus
from app.models import TaskBusEvent


# ── TaskBus ───────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_bus_publish_delivers_to_subscriber():
    bus = TaskBus()
    q = bus.subscribe()
    event = TaskBusEvent(event_type="task_dispatched", division="engineering", task_id="t1")
    await bus.publish(event)
    received = q.get_nowait()
    assert received.event_type == "task_dispatched"
    assert received.division == "engineering"


@pytest.mark.asyncio
async def test_bus_publish_delivers_to_all_subscribers():
    bus = TaskBus()
    q1 = bus.subscribe()
    q2 = bus.subscribe()
    event = TaskBusEvent(event_type="task_completed", division="sales", task_id="t2")
    await bus.publish(event)
    assert q1.get_nowait().task_id == "t2"
    assert q2.get_nowait().task_id == "t2"


@pytest.mark.asyncio
async def test_bus_unsubscribe_stops_delivery():
    bus = TaskBus()
    q = bus.subscribe()
    bus.unsubscribe(q)
    await bus.publish(
        TaskBusEvent(event_type="task_dispatched", division="engineering", task_id="t3")
    )
    assert q.empty()


@pytest.mark.asyncio
async def test_bus_no_subscribers_does_not_raise():
    bus = TaskBus()
    await bus.publish(
        TaskBusEvent(event_type="division_complete", division="engineering", task_id="t4")
    )


# ── DivisionRegistry ──────────────────────────────────────────────────────────

def test_registry_build_and_get():
    from app.registry import build_default_registry, get_registry
    reg = build_default_registry()
    assert "engineering" in reg
    assert "sales" in reg


def test_registry_get_division_returns_orchestrator():
    from app.registry import build_default_registry, get_division
    build_default_registry()
    eng = get_division("engineering")
    assert eng is not None
    assert eng.division == "engineering"


def test_registry_get_division_unknown_returns_none():
    from app.registry import build_default_registry, get_division
    build_default_registry()
    result = get_division("nonexistent")
    assert result is None


def test_registry_get_registry_returns_dict():
    from app.registry import build_default_registry, get_registry
    build_default_registry()
    reg = get_registry()
    assert isinstance(reg, dict)
    assert len(reg) >= 2
