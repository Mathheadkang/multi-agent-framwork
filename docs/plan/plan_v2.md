# Plan v2: Planner + Orchestrator + Workers Refactoring

**Status:** Approved for implementation
**Date:** 2026-03-25
**Scope:** Three services — `planner/`, `orchestrator/`, `workers/`

---

## Overview

This document describes the architectural refactoring of three services that were scaffolded in Phase 1–5 but have several structural gaps. No new user-visible functionality is introduced beyond what is already in `plan.md` — this plan closes the implementation gaps.

### What changes and why

| Gap | Root cause | Fix |
|-----|-----------|-----|
| `planner/app/agents/reviewer.py` has two unrelated classes | Rushed scaffolding | Split into `reviewers/technical.py` + `reviewers/business.py` |
| No `planner/app/models.py` | Models inline in `store.py` | New file: `PlanContract`, `PlanSession`, `Shortcut` |
| Shortcuts hardcoded as Python dicts | Easiest path at the time | JSON files + factory loader |
| Orchestrator has no LLM-based decomposition | `_decompose_to_tasks()` was a dumb loop | `GlobalOrchestrator` with LLM decomposition + user approval |
| Orchestrator missing `divisions/`, `bus.py`, `registry.py` | Not yet built | New files per this plan |
| No user approval for task decomposition | Not yet wired | Telegram approval flow with Regenerate + Add Comment |
| No actual worker agents | Framework built, agents not | `engineering/backend`, `engineering/frontend`, `sales/growth`, `sales/outreach` |
| Centralised `workers/app/tools/` | Legacy structure | Per-agent and per-division `tools/` subfolders |
| Memory helpers missing from workers | Memory service built, helpers not | `working_memory.py`, `knowledge_graph.py`, `vector_store.py` |

---

## Part 1 — Planner

### 1.1 Reviewer split

**Before:**
```
planner/app/agents/
└── reviewer.py          # TechnicalReviewer + BusinessReviewer in one file
```

**After:**
```
planner/app/agents/
└── reviewers/
    ├── __init__.py      # re-exports TechnicalReviewer, BusinessReviewer
    ├── technical.py     # TechnicalReviewer
    └── business.py      # BusinessReviewer
```

Each reviewer keeps the same interface:
```python
class TechnicalReviewer:
    def __init__(self) -> None:
        from ..llm import build_planner_llm
        self._llm = build_planner_llm(fast=True)

    async def review(self, plan_text: str) -> str: ...
```

`planner/app/session.py` import updated:
```python
# Before
from .agents.reviewer import TechnicalReviewer, BusinessReviewer
# After
from .agents.reviewers import TechnicalReviewer, BusinessReviewer
```

---

### 1.2 `planner/app/models.py`

New file defining the three cross-boundary schemas:

```python
from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Any
import uuid


class Shortcut(BaseModel):
    title: str
    trigger: str                    # e.g. "/mvp"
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
```

**Import updates:**
- `planner/app/session.py` — import `PlanContract` from `.models`
- `planner/app/main.py` — import `Shortcut` from `.models`

---

### 1.3 Shortcuts — JSON factory (Option A)

**Before:**
```
planner/app/shortcuts/
└── templates.py    # _SHORTCUTS dict with 4 hardcoded Python dicts
```

**After:**
```
planner/app/shortcuts/
├── __init__.py
├── shortcuts_factory.py
└── shortcuts_json/
    ├── mvp.json
    ├── launch.json
    ├── api.json
    └── research.json
```

**`shortcuts_factory.py`:**
```python
import json
import pathlib
from functools import lru_cache
from ..models import Shortcut

_DATA_DIR = pathlib.Path(__file__).parent / "shortcuts_json"


@lru_cache(maxsize=1)
def _load_all() -> dict[str, Shortcut]:
    shortcuts: dict[str, Shortcut] = {}
    for path in sorted(_DATA_DIR.glob("*.json")):
        data = json.loads(path.read_text())
        shortcut = Shortcut(**data)
        shortcuts[shortcut.trigger.lstrip("/")] = shortcut
    return shortcuts


def list_shortcuts() -> list[Shortcut]:
    return list(_load_all().values())


def get_shortcut(name: str) -> Shortcut:
    """Raises KeyError if not found."""
    return _load_all()[name.lstrip("/")]
```

**JSON file format** (`mvp.json` example):
```json
{
  "title": "MVP Build Plan",
  "trigger": "/mvp",
  "description": "Build a minimal viable product",
  "goal": "Ship a working MVP with core features",
  "divisions": ["engineering", "sales"],
  "steps": [
    "Define core user journey",
    "Build backend API",
    "Build frontend UI",
    "Define go-to-market"
  ],
  "acceptance_criteria": [
    "Core user flow works end-to-end",
    "Basic auth implemented",
    "Landing page live"
  ],
  "context": "Focus on speed over completeness"
}
```

**Import update in `planner/app/main.py`:**
```python
# Before
from .shortcuts.templates import list_shortcuts, get_shortcut
# After
from .shortcuts.shortcuts_factory import list_shortcuts, get_shortcut
```

Adding a new shortcut: drop a new JSON file in `shortcuts_json/`. No code changes.

---

## Part 2 — Orchestrator

### 2.1 Target file tree

```
orchestrator/app/
├── main.py                  # updated: thin delegation + approval endpoints
├── config.py                # updated: + LLM keys + approval timeout
├── store.py                 # updated: + DivisionTaskRow + PendingDecompositionRow
├── validator.py             # unchanged
├── models.py                # NEW
├── llm_builder.py           # NEW
├── bus.py                   # NEW
├── registry.py              # NEW
├── global_orchestrator.py   # NEW
└── divisions/
    ├── __init__.py
    ├── base.py              # NEW
    ├── engineering.py       # NEW (skeleton)
    └── sales.py             # NEW (skeleton)
```

---

### 2.2 `orchestrator/app/models.py`

```python
from pydantic import BaseModel, Field
from typing import Any
import uuid


class DivisionCapabilities(BaseModel):
    division: str
    agents: list[str]
    capabilities: list[str]
    supported_contracts: list[str]


class DivisionTaskDescription(BaseModel):
    """Output of GlobalOrchestrator's first LLM pass."""
    division: str
    task_summary: str
    required_capabilities: list[str]
    depends_on: list[str] = []    # division names this task must wait for
    priority: int = 1


class GlobalDecompositionResult(BaseModel):
    plan_title: str
    division_tasks: list[DivisionTaskDescription]


class TaskBusEvent(BaseModel):
    event_type: str    # "task_dispatched" | "task_completed" | "division_complete"
    division: str
    task_id: str
    data: dict[str, Any] = {}
```

---

### 2.3 `orchestrator/app/bus.py`

Internal asyncio pub/sub for fan-in tracking across division tasks:

```python
import asyncio
from .models import TaskBusEvent


class TaskBus:
    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[TaskBusEvent]] = []

    def subscribe(self) -> asyncio.Queue[TaskBusEvent]:
        q: asyncio.Queue[TaskBusEvent] = asyncio.Queue()
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[TaskBusEvent]) -> None:
        self._subscribers.remove(q)

    async def publish(self, event: TaskBusEvent) -> None:
        for q in self._subscribers:
            await q.put(event)


task_bus = TaskBus()    # module-level singleton
```

---

### 2.4 `orchestrator/app/divisions/base.py`

```python
from abc import ABC, abstractmethod
from ..models import DivisionTaskDescription, DivisionCapabilities


class DivisionOrchestrator(ABC):
    division: str = ""

    @abstractmethod
    async def get_agent_capabilities(self) -> DivisionCapabilities:
        """Return available agents + capabilities for this division."""
        ...

    @abstractmethod
    async def decompose(
        self,
        task_desc: DivisionTaskDescription,
        plan_context: str,
    ) -> list[dict]:
        """Break a DivisionTaskDescription into concrete TaskContract dicts."""
        ...

    @abstractmethod
    async def dispatch(self, contracts: list[dict]) -> list[str]:
        """POST each contract to workers service. Returns task IDs."""
        ...
```

`engineering.py` and `sales.py` are skeleton classes with `division = "engineering"` / `"sales"`,
`get_agent_capabilities()` calling `GET workers:8001/agents?division={self.division}`, and
`TODO` stubs for `decompose()` / `dispatch()`.

---

### 2.5 `orchestrator/app/registry.py`

Explicit (not auto-discovered) registry to avoid side-effects at import time:

```python
from .divisions.engineering import EngineeringOrchestrator
from .divisions.sales import SalesOrchestrator
from .divisions.base import DivisionOrchestrator

_registry: dict[str, DivisionOrchestrator] = {}


def build_default_registry() -> dict[str, DivisionOrchestrator]:
    global _registry
    _registry = {
        "engineering": EngineeringOrchestrator(),
        "sales": SalesOrchestrator(),
    }
    return _registry


def get_registry() -> dict[str, DivisionOrchestrator]:
    return _registry


def get_division(name: str) -> DivisionOrchestrator | None:
    return _registry.get(name)
```

---

### 2.6 `orchestrator/app/global_orchestrator.py`

Two-level decomposition with user approval gate between levels:

```
PlanContract
  ↓ LLM: _global_decompose()
GlobalDecompositionResult  →  Telegram approval message
  ↓ user approves
  ↓ per-division: DivisionOrchestrator.decompose()  →  Telegram division approval
  ↓ per-division: DivisionOrchestrator.dispatch()
```

**Key methods:**
- `start(request, db)` — run global decompose, save PendingDecompositionRow, send Telegram message, return `global_id`
- `handle_callback(callback_data, db)` — route `gdiv:{id}:approve/regen/comment`
- `handle_feedback(global_id, comment, db)` — re-run decompose with user feedback appended to prompt
- `_global_decompose(request, caps, additional_context?)` — LLM call, returns `GlobalDecompositionResult`; falls back to one-task-per-division on parse failure
- `_gather_capabilities()` — call `get_agent_capabilities()` on all registered division orchestrators
- `_execute_with_dependencies(decomp, request, db)` — topological execution via `task_bus` fan-in

**LLM prompt:**
```
System:
  "You are a project decomposition engine.
   Available divisions and their capabilities: {caps_json}
   Output ONLY valid JSON matching this schema: {schema_json}"

User:
  "Plan title: {title}
   Description: {description}
   Divisions requested: {divisions}
   Task details: {tasks_json}
   [User feedback: {additional_context}]"   ← only when re-decomposing
```

---

### 2.7 User approval flow (new)

After `_global_decompose()`, the orchestrator **does not dispatch** — it waits for explicit user approval via Telegram.

**Message sent to Telegram:**
```
📋 Global Task Decomposition — "{plan_title}"

Division Tasks:
  🔧 Engineering — {task_summary}
     Requires: {capabilities}
     Dependencies: {depends_on or "none"}

  📈 Sales — {task_summary}
     Requires: {capabilities}
     Dependencies: → Engineering

[✅ Approve & Execute]  [🔄 Regenerate]  [💬 Add Comment]
```

**Callback data format** (≤64 bytes):
```
"gdiv:{global_id[:20]}:approve"    ← proceed with dispatch
"gdiv:{global_id[:20]}:regen"      ← re-run decompose without comment
"gdiv:{global_id[:20]}:comment"    ← bot edits message: "Reply with your feedback"
```

**Add Comment flow:**
1. User clicks [💬 Add Comment]
2. Orchestrator receives `gdiv:{id}:comment` callback
3. Orchestrator calls `gateway /outbound/send` to edit the Telegram message: "✏️ Please reply to this message with your feedback"
4. Orchestrator sets `PendingDecompositionRow.status = "awaiting_comment"`
5. User replies to the message
6. Gateway detects `reply_to_message_id` matches pending message → routes to `POST /feedback/{global_id}`
7. Orchestrator re-runs `_global_decompose(additional_context=reply_text)`, sends new approval message

**Auto-proceed timeout:** `ORCHESTRATOR_APPROVAL_TIMEOUT_SECONDS` (default 300) — if no response in this time, auto-approve to prevent blocking the system.

**Division-level approval** (from plan.md §4.4, extended):
```
🔧 Engineering Orchestrator — Task: "{task_summary}"

Planned steps:
  1. {step} → {agent}    [deps]
  2. {step} → {agent}    [→ step 1]

[▶️ Proceed]  [🔄 Regenerate]  [💬 Add Comment]  [❌ Cancel Division]
```

Callback data: `"div:{task_id[:20]}:{div}:proceed|regen|comment|cancel"`

---

### 2.8 Store additions

**`DivisionTaskRow`** — tracks per-division task execution:
```python
class DivisionTaskRow(Base):
    __tablename__ = "division_tasks"
    id           = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    global_id    = Column(String, ForeignKey("global_contracts.global_id"), nullable=False)
    division     = Column(String, nullable=False)
    task_summary = Column(Text, nullable=False)
    capabilities = Column(JSON, default=list)
    contracts    = Column(JSON, default=list)
    status       = Column(String, default="pending")   # pending|awaiting|running|complete|failed
    created_at   = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)
```

**`PendingDecompositionRow`** — holds decomposition awaiting user approval:
```python
class PendingDecompositionRow(Base):
    __tablename__ = "pending_decompositions"
    global_id     = Column(String, primary_key=True)
    decomposition = Column(JSON, nullable=False)    # GlobalDecompositionResult dict
    status        = Column(String, default="awaiting")
                    # awaiting | awaiting_comment | approved | regenerating | cancelled
    feedback      = Column(Text, nullable=True)
    source        = Column(String, nullable=False)
    channel_id    = Column(String, nullable=False)
    thread_id     = Column(String, nullable=True)
    message_id    = Column(String, nullable=True)   # Telegram message ID for editing
    created_at    = Column(DateTime, default=datetime.utcnow)
    approved_at   = Column(DateTime, nullable=True)
```

---

### 2.9 `orchestrator/app/main.py` changes

```python
@app.post("/plan/execute")
async def execute_plan(request: PlanExecuteRequest) -> dict:
    async with SessionLocal() as db:
        global_id = await global_orchestrator.start(request, db)
    return {"ok": True, "status": "awaiting_approval", "global_id": global_id}


@app.post("/callbacks/telegram")
async def telegram_callback(payload: EventPayload) -> dict:
    callback_data = payload.metadata.get("callback_data", "")
    async with SessionLocal() as db:
        await global_orchestrator.handle_callback(callback_data, payload, db)
    return {"ok": True}


@app.post("/feedback/{global_id}")
async def receive_feedback(global_id: str, payload: EventPayload) -> dict:
    async with SessionLocal() as db:
        await global_orchestrator.handle_feedback(global_id, payload.text or "", db)
    return {"ok": True}
```

`lifespan()` adds `build_default_registry()` after DB init.

---

### 2.10 Gateway additions

**`gateway/app/sinks/orchestrator_sink.py`** — new sink mirroring `agent_sink.py`:
- POSTs to `http://orchestrator:8003/callbacks/telegram`
- Activated when `ORCHESTRATOR_URL` env var is set

**`gateway/app/router.py`** — new routing rules (inserted before existing fallback):
```python
# Orchestrator callback_query (inline button clicks)
(
    event.event_type == EventType.callback
    and (
        event.metadata.get("callback_data", "").startswith("gdiv:")
        or event.metadata.get("callback_data", "").startswith("div:")
    )
) → orchestrator_sink

# Reply to an orchestrator pending-comment message
event.metadata.get("reply_to_orchestrator") is not None → orchestrator_sink
```

**Gateway Telegram adapter** — detect replies to orchestrator messages:
- When parsing an inbound message with `reply_to_message.from.is_bot == True` and `reply_to_message_id` matches a known pending decomposition message, add `metadata.reply_to_orchestrator = global_id` to the EventEnvelope.
- Orchestrator registers message IDs via `POST gateway/internal/orchestrator-messages` (or the reply detection can be done in orchestrator_sink by checking `pending_decompositions` table).

**`gateway/app/main.py`** — add `orchestrator_sink` to lifespan startup list.

---

## Part 3 — Workers

### 3.1 Target file tree

```
workers/app/agents/
├── base.py                        # unchanged
├── registry.py                    # unchanged (already supports division/name)
├── llm_builder.py                 # unchanged
├── __init__.py
├── engineering/
│   ├── __init__.py
│   ├── tools/                     # shared engineering utilities
│   │   ├── __init__.py
│   │   └── code_tools.py         # placeholder
│   ├── frontend/
│   │   ├── __init__.py
│   │   ├── agent.md
│   │   ├── agent.py
│   │   └── tools/
│   │       ├── __init__.py
│   │       └── frontend_tools.py  # placeholder
│   └── backend/
│       ├── __init__.py
│       ├── agent.md
│       ├── agent.py
│       └── tools/
│           ├── __init__.py
│           └── backend_tools.py   # placeholder
└── sales/
    ├── __init__.py
    ├── tools/                     # shared sales utilities
    │   ├── __init__.py
    │   └── sales_tools.py        # placeholder
    ├── growth/
    │   ├── __init__.py
    │   ├── agent.md
    │   ├── agent.py
    │   └── tools/
    │       ├── __init__.py
    │       └── growth_tools.py
    └── outreach/
        ├── __init__.py
        ├── agent.md
        ├── agent.py
        └── tools/
            ├── __init__.py
            └── outreach_tools.py
```

`workers/app/tools/__init__.py` — **deleted**.

---

### 3.2 Agent class pattern

```python
# workers/app/agents/engineering/backend/agent.py
from ...base import BaseAgent


class Agent(BaseAgent):
    name = "backend"
    division = "engineering"
    display_name = "Backend Engineer"
    description = (
        "Builds backend APIs, database schemas, and server-side logic. "
        "Best for: REST APIs, data models, authentication, migrations."
    )
    capabilities = ["build_backend_api", "design_schema", "write_tests"]
    supported_contracts = ["engineering.feature_task", "engineering.backend_task"]

    async def run(self, message, session_id, history, db, progress_callback=None) -> str:
        import pathlib
        from ...llm_builder import build_llm
        llm = build_llm()
        prompt = (pathlib.Path(__file__).parent / "agent.md").read_text()
        messages = [{"role": "system", "content": prompt}]
        for turn in history:
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": message})
        if progress_callback:
            full: list[str] = []
            buf: list[str] = []
            async for chunk in llm.astream(messages):
                buf.append(chunk.content)
                full.append(chunk.content)
                if len("".join(buf)) >= 300:
                    await progress_callback("".join(buf))
                    buf = []
            if buf:
                await progress_callback("".join(buf))
            return "".join(full)
        resp = await llm.ainvoke(messages)
        return resp.content
```

Same pattern for `frontend`, `growth`, `outreach` — different attributes.

---

### 3.3 Agent attributes

| Agent | `name` | `division` | `capabilities` | `supported_contracts` |
|-------|--------|-----------|---------------|----------------------|
| Backend | `"backend"` | `"engineering"` | `["build_backend_api", "design_schema", "write_tests"]` | `["engineering.feature_task", "engineering.backend_task"]` |
| Frontend | `"frontend"` | `"engineering"` | `["build_frontend", "design_components", "write_tests"]` | `["engineering.feature_task", "engineering.frontend_task"]` |
| Growth | `"growth"` | `"sales"` | `["growth_strategy", "market_analysis"]` | `["sales.growth_task"]` |
| Outreach | `"outreach"` | `"sales"` | `["outreach_campaign", "messaging_framework"]` | `["sales.outreach_task"]` |

---

### 3.4 `agent.md` system prompt structure (all agents)

```markdown
# {Display Name}

## Identity
You are a {role} specialist in a distributed AI OS...

## Core Mission
- Primary objective...
- What you are optimized for...

## Deliverable Format
Always structure your output as:
1. **Summary**: one-paragraph overview
2. **Deliverables**: bulleted list of concrete outputs
3. **Next Steps**: what downstream agents need to do

## Constraints
- Stay within your division's scope
- Reference specific files/endpoints when applicable
- Flag blockers explicitly
```

---

### 3.5 Memory helpers in `workers/app/memory/`

All three modules call the Memory service at `MEMORY_SERVICE_URL` (default `http://memory:8004`).

**`working_memory.py`** — per-task mutable state:
```python
async def store_working(task_id: str, key: str, content: str, agent_id: str) -> str: ...
async def get_working(task_id: str, key: str) -> str | None: ...
async def clear_working(task_id: str) -> int: ...
```

**`knowledge_graph.py`** — per-agent persistent knowledge:
```python
async def store_knowledge(
    agent_id: str, label: str, name: str,
    properties: dict, tags: list[str]
) -> str: ...
async def query_knowledge(agent_id: str, query: str, tags: list[str]) -> list[dict]: ...
```

**`vector_store.py`** — searchable trajectory store:
```python
async def store_trajectory(
    agent_id: str, task_id: str,
    content: str, tags: list[str]
) -> str: ...
async def retrieve_trajectories(
    query: str, tags: list[str], top_k: int = 5
) -> list[dict]: ...
```

---

## Part 4 — Tests

| File | Covers |
|------|--------|
| `tests/planner/test_models.py` | `PlanContract`, `PlanSession`, `Shortcut` |
| `tests/planner/test_shortcuts.py` | `list_shortcuts()`, `get_shortcut()`, missing key |
| `tests/orchestrator/test_bus.py` | `publish()`, `subscribe()`, `unsubscribe()` |
| `tests/orchestrator/test_global_orchestrator.py` | LLM mocked; decompose fallback; approval flow state transitions |
| `tests/orchestrator/test_division_registry.py` | `build_default_registry()`, `get_division()` |
| `tests/workers/test_agents.py` | Registry discovers all 4 agents; `find_by_capability()` |

---

## Implementation Sequencing

### Phase 1 — Planner foundations (no cross-service deps)
1. `planner/app/models.py`
2. `planner/app/agents/reviewers/` (split + update `session.py` import)
3. `planner/app/shortcuts/` (JSON factory + update `main.py` import)

### Phase 2 — Orchestrator
4. `orchestrator/app/models.py`
5. `orchestrator/app/llm_builder.py`
6. `orchestrator/app/bus.py`
7. `orchestrator/app/divisions/base.py`
8. `orchestrator/app/divisions/engineering.py` + `sales.py`
9. `orchestrator/app/registry.py`
10. `orchestrator/app/store.py` (`DivisionTaskRow` + `PendingDecompositionRow`)
11. `orchestrator/app/global_orchestrator.py`
12. `orchestrator/app/main.py` (replace dumb decomposition; add approval endpoints)
13. `gateway/app/sinks/orchestrator_sink.py`
14. `gateway/app/router.py` (add `gdiv:`/`div:` routing)
15. `gateway/app/main.py` (add orchestrator_sink to lifespan)

### Phase 3 — Workers
16. `workers/app/agents/engineering/` tree
17. `workers/app/agents/sales/` tree
18. `workers/app/memory/working_memory.py`, `knowledge_graph.py`, `vector_store.py`
19. Delete `workers/app/tools/__init__.py`

### Phase 4 — Tests + verification
20. New test files
21. `make test`

---

## Verification

```bash
# Planner
make test-planner
# list_shortcuts() returns 4 shortcuts from JSON files

# Orchestrator — approval flow
# POST /plan/execute → {"status": "awaiting_approval"}
# DB: PendingDecompositionRow created with status="awaiting"
# Telegram: message with 3 buttons sent
# POST /callbacks/telegram {"callback_data": "gdiv:{id}:approve"} → dispatches
# POST /callbacks/telegram {"callback_data": "gdiv:{id}:regen"} → new decompose + new message
# POST /callbacks/telegram {"callback_data": "gdiv:{id}:comment"} → bot asks for reply
# POST /feedback/{id} {"text": "focus on..."} → re-decomposes with context
make test-orchestrator

# Workers
curl http://localhost:8001/health | jq '.agent_count'
# 4
# agents: engineering/backend, engineering/frontend, sales/growth, sales/outreach

# Full suite
make test
```
