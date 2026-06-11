"""Shared Pydantic schemas for the orchestrator service."""

from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, Field


class DivisionCapabilities(BaseModel):
    division: str
    agents: list[str]
    capabilities: list[str]
    supported_contracts: list[str]


class DivisionTaskDescription(BaseModel):
    """One division's work unit — output of GlobalOrchestrator's LLM decomposition pass."""

    division: str
    task_summary: str
    required_capabilities: list[str] = []
    depends_on: list[str] = []   # division names this task must wait for
    priority: int = 1


class GlobalDecompositionResult(BaseModel):
    plan_title: str
    division_tasks: list[DivisionTaskDescription]


class TaskBusEvent(BaseModel):
    event_type: str   # "task_dispatched" | "task_completed" | "division_complete"
    division: str
    task_id: str
    data: dict[str, Any] = {}
