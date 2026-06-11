"""Unit tests for gateway EventBus."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../gateway"))

import asyncio
import pytest
from app.bus import EventBus
from app.models import EventEnvelope, EventSource, EventType


def _make_event(**kwargs) -> EventEnvelope:
    return EventEnvelope(
        source=kwargs.get("source", EventSource.telegram),
        event_type=kwargs.get("event_type", EventType.message),
        channel_id="c1",
        user_id="u1",
        user_display_name="User",
        text="hello",
    )


@pytest.mark.asyncio
async def test_publish_enqueues_event():
    bus = EventBus()
    event = _make_event()
    await bus.publish(event)
    # non-planner events go to the agent queue
    assert bus._agent_queue.qsize() == 1
    queued = bus._agent_queue.get_nowait()
    assert queued.id == event.id


@pytest.mark.asyncio
async def test_ws_subscriber_receives_event():
    bus = EventBus()
    ws_q = bus.subscribe_ws()
    event = _make_event()
    await bus.publish(event)

    assert not ws_q.empty()
    received = ws_q.get_nowait()
    assert received.id == event.id


@pytest.mark.asyncio
async def test_ws_subscriber_drops_when_full():
    bus = EventBus()
    ws_q = bus.subscribe_ws()
    for _ in range(256):
        await bus.publish(_make_event())

    # This publish should not raise — just drop
    await bus.publish(_make_event())
    assert ws_q.full()


@pytest.mark.asyncio
async def test_unsubscribe_ws():
    bus = EventBus()
    ws_q = bus.subscribe_ws()
    bus.unsubscribe_ws(ws_q)

    await bus.publish(_make_event())
    assert ws_q.empty()


@pytest.mark.asyncio
async def test_multiple_ws_subscribers_all_receive():
    bus = EventBus()
    qa = bus.subscribe_ws()
    qb = bus.subscribe_ws()

    event = _make_event()
    await bus.publish(event)

    assert qa.get_nowait().id == event.id
    assert qb.get_nowait().id == event.id
