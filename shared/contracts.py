"""Shared contract Pydantic models used by planner, orchestrator, and worker services.

Hierarchy:
  PlanContract  — high-level goal from user (planner output)
    └─ GlobalContract — decomposed into divisions (orchestrator input)
         └─ TaskContract — single task for one agent (worker input)
              └─ TaskResult  — output from agent (worker → orchestrator)
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


# ── Status enums ──────────────────────────────────────────────────────────────

class PlanStatus(str, Enum):
    draft = "draft"
    approved = "approved"
    executing = "executing"
    complete = "complete"
    cancelled = "cancelled"


class TaskStatus(str, Enum):
    pending = "pending"
    running = "running"
    complete = "complete"
    failed = "failed"
    cancelled = "cancelled"


# ── Plan contract (planner → orchestrator) ────────────────────────────────────

class PlanContract(BaseModel):
    """High-level goal produced by the planner after user approval.

    Contains the full approved plan ready to be decomposed into division tasks.
    """
    plan_id: str = Field(default_factory=_uuid)
    title: str
    goal: str                                  # what the user wants to achieve
    divisions: list[str]                       # which divisions will work on this
    steps: list[str]                           # high-level ordered steps
    acceptance_criteria: list[str] = []       # how success is measured
    shortcuts: list[str] = []                 # which shortcut templates were applied
    context: dict[str, Any] = {}              # arbitrary extra context
    status: PlanStatus = PlanStatus.approved
    created_at: datetime = Field(default_factory=_now)

    # Reply routing — where to send status updates
    reply_source: str = ""
    reply_channel_id: str = ""
    reply_thread_id: str = ""


# ── Global contract (orchestrator state) ─────────────────────────────────────

class DivisionTask(BaseModel):
    """One division's portion of the global plan."""
    division: str
    description: str                          # what this division needs to do
    task_contracts: list[TaskContract] = []   # filled in during decomposition
    status: TaskStatus = TaskStatus.pending
    depends_on: list[str] = []               # other division names this waits for


class GlobalContract(BaseModel):
    """Orchestrator-level view of a plan in execution.

    Tracks all divisions and their task breakdowns.
    """
    plan_id: str                              # links back to PlanContract
    global_id: str = Field(default_factory=_uuid)
    title: str
    division_tasks: list[DivisionTask] = []
    status: TaskStatus = TaskStatus.pending
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    # Reply routing
    reply_source: str = ""
    reply_channel_id: str = ""
    reply_thread_id: str = ""


# ── Task contract (orchestrator → worker) ─────────────────────────────────────

class TaskContract(BaseModel):
    """A single task dispatched from the orchestrator to a worker agent.

    This is the payload sent to POST /task on the worker service.
    """
    task_id: str = Field(default_factory=_uuid)
    plan_id: str = ""                         # links back to GlobalContract/PlanContract
    contract_type: str                        # e.g. "engineering.feature_task"
    agent_key: str                            # e.g. "engineering/coder"
    task_description: str
    acceptance_criteria: list[str] = []
    context: dict[str, Any] = {}
    required_capabilities: list[str] = []
    status: TaskStatus = TaskStatus.pending
    created_at: datetime = Field(default_factory=_now)

    # Reply routing
    reply_source: str = ""
    reply_channel_id: str = ""
    reply_thread_id: str = ""
    # Progress streaming (intermediate output)
    progress_source: str = ""
    progress_channel_id: str = ""
    progress_thread_id: str = ""


# ── Task result (worker → orchestrator) ──────────────────────────────────────

class TaskResult(BaseModel):
    """Output returned by a worker agent upon task completion."""
    task_id: str
    plan_id: str = ""
    agent_key: str
    status: TaskStatus
    output: str                               # agent's final reply text
    artifacts: list[dict[str, Any]] = []      # files, PRs, links, etc.
    error: str | None = None
    completed_at: datetime = Field(default_factory=_now)
