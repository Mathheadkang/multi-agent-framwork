"""Unit tests for gateway EventEnvelope and OutboundMessage models."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../gateway"))

from datetime import datetime, timezone
from app.models import EventEnvelope, EventSource, EventType, OutboundMessage


def test_event_envelope_defaults():
    event = EventEnvelope(
        source=EventSource.telegram,
        event_type=EventType.message,
        channel_id="1",
        user_id="2",
        user_display_name="User",
    )
    assert event.id  # uuid auto-generated
    assert isinstance(event.timestamp, datetime)
    assert event.timestamp.tzinfo is not None  # UTC aware
    assert event.text is None
    assert event.raw == {}
    assert event.metadata == {}


def test_event_envelope_roundtrip_json():
    event = EventEnvelope(
        source=EventSource.discord,
        event_type=EventType.command,
        channel_id="ch1",
        user_id="u1",
        user_display_name="Tester",
        text="/help",
        raw={"msg_id": 123},
    )
    data = event.model_dump_json()
    restored = EventEnvelope.model_validate_json(data)
    assert restored.id == event.id
    assert restored.source == EventSource.discord
    assert restored.event_type == EventType.command
    assert restored.text == "/help"
    assert restored.raw == {"msg_id": 123}


def test_event_source_enum_values():
    assert EventSource.telegram == "telegram"
    assert EventSource.discord == "discord"
    assert EventSource.wechat == "wechat"
    assert EventSource.feishu == "feishu"
    assert EventSource.internal == "internal"


def test_event_type_enum_values():
    assert EventType.message == "message"
    assert EventType.command == "command"
    assert EventType.callback == "callback"
    assert EventType.reaction == "reaction"
    assert EventType.system == "system"


def test_outbound_message_defaults():
    msg = OutboundMessage(
        source=EventSource.telegram,
        channel_id="c1",
        text="hello",
    )
    assert msg.metadata == {}


def test_outbound_message_with_metadata():
    msg = OutboundMessage(
        source=EventSource.feishu,
        channel_id="c2",
        text="reply",
        metadata={"reply_to": "msg123"},
    )
    assert msg.metadata["reply_to"] == "msg123"
