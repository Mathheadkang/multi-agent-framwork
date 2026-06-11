"""Shared Pydantic schemas for the planner service.

These models cross file boundaries and are imported by session.py, main.py,
and the shortcuts factory.
"""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class Shortcut(BaseModel):
    title: str
    trigger: str              # e.g. "/mvp"
    description: str
    goal: str
    divisions: list[str]
    steps: list[str]
    acceptance_criteria: list[str]
    context: str = ""


class PlanSession(BaseModel):
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    channel_id: str
    source: str
    shortcut: Shortcut | None = None
    conversation: list[dict] = []
    current_plan_text: str = ""
    state: str = "COLLECTING_GOAL"


class PlanContract(BaseModel):
    global_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    description: str
    divisions: list[str]
    tasks: list[dict[str, Any]]
    metadata: dict[str, Any] = {}
    source: str = ""
    channel_id: str = ""
    thread_id: str | None = None
