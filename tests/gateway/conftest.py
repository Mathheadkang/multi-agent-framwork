"""Gateway test fixtures."""
import sys
import os

# Add gateway source to path so imports work without installing the package
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../gateway"))

import pytest
from app.models import EventEnvelope, EventSource, EventType


@pytest.fixture
def telegram_message_event():
    return EventEnvelope(
        source=EventSource.telegram,
        event_type=EventType.message,
        channel_id="100",
        user_id="42",
        user_display_name="Alice",
        text="hello world",
    )


@pytest.fixture
def telegram_command_event():
    return EventEnvelope(
        source=EventSource.telegram,
        event_type=EventType.command,
        channel_id="100",
        user_id="42",
        user_display_name="Alice",
        text="/help",
    )


@pytest.fixture
def discord_message_event():
    return EventEnvelope(
        source=EventSource.discord,
        event_type=EventType.message,
        channel_id="200",
        user_id="99",
        user_display_name="Bob",
        text="hi",
    )


@pytest.fixture
def internal_event():
    return EventEnvelope(
        source=EventSource.internal,
        event_type=EventType.system,
        channel_id="0",
        user_id="system",
        user_display_name="system",
    )
