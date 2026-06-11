"""Tests for EventBus.run() — the agent forward loop."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../gateway"))

import asyncio
import pytest
import respx
import httpx
from app.bus import EventBus
from app.models import EventEnvelope, EventSource, EventType


def _make_event() -> EventEnvelope:
    return EventEnvelope(
        source=EventSource.telegram,
        event_type=EventType.message,
        channel_id="c1",
        user_id="u1",
        user_display_name="User",
        text="test message",
    )


@pytest.mark.asyncio
async def test_run_posts_event_to_agent():
    bus = EventBus()
    event = _make_event()

    with respx.mock:
        route = respx.post("http://ai-agent:8001/events").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        await bus.publish(event)

        task = asyncio.create_task(bus.run("http://ai-agent:8001"))
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        assert route.called
        sent_body = route.calls[0].request.content
        assert event.id.encode() in sent_body


@pytest.mark.asyncio
async def test_run_skips_post_when_no_agent_url():
    bus = EventBus()
    await bus.publish(_make_event())

    with respx.mock:
        # No route registered — any request would raise an error
        task = asyncio.create_task(bus.run(""))
        await asyncio.sleep(0.05)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    # No requests should have been made
    assert len(respx.calls) == 0


@pytest.mark.asyncio
async def test_run_continues_after_http_error(caplog):
    import logging
    bus = EventBus()
    event1 = _make_event()
    event2 = _make_event()

    with respx.mock:
        route = respx.post("http://ai-agent:8001/events").mock(
            side_effect=[
                httpx.Response(500),        # first call fails
                httpx.Response(200, json={"ok": True}),  # second succeeds
            ]
        )
        await bus.publish(event1)
        await bus.publish(event2)

        with caplog.at_level(logging.ERROR):
            task = asyncio.create_task(bus.run("http://ai-agent:8001"))
            await asyncio.sleep(0.1)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Both events were attempted
        assert route.call_count == 2
        assert "Forward to workers failed" in caplog.text


@pytest.mark.asyncio
async def test_run_continues_after_connection_error(caplog):
    import logging
    bus = EventBus()
    event = _make_event()

    with respx.mock:
        respx.post("http://ai-agent:8001/events").mock(
            side_effect=httpx.ConnectError("refused")
        )
        await bus.publish(event)

        with caplog.at_level(logging.ERROR):
            task = asyncio.create_task(bus.run("http://ai-agent:8001"))
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        assert "Forward to workers failed" in caplog.text


@pytest.mark.asyncio
async def test_publish_and_run_processes_multiple_events():
    bus = EventBus()
    events = [_make_event() for _ in range(3)]
    for e in events:
        await bus.publish(e)

    with respx.mock:
        route = respx.post("http://ai-agent:8001/events").mock(
            return_value=httpx.Response(200, json={"ok": True})
        )
        task = asyncio.create_task(bus.run("http://ai-agent:8001"))
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        assert route.call_count == 3
