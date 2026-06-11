"""System-wide event contract."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class EventSource(str, Enum):
    telegram = "telegram"
    discord = "discord"
    wechat = "wechat"
    feishu = "feishu"
    internal = "internal"


class EventType(str, Enum):
    message = "message"
    command = "command"
    callback = "callback"
    reaction = "reaction"
    system = "system"


class EventEnvelope(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source: EventSource
    event_type: EventType
    channel_id: str
    user_id: str
    user_display_name: str
    text: Optional[str] = None
    raw: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    model_config = {"json_encoders": {datetime: lambda v: v.isoformat()}}


class OutboundMessage(BaseModel):
    source: EventSource
    channel_id: str
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)
