# Plan: Distributed AI Operating System

> This document supersedes the previous Discord monitoring plan. That work is now incorporated
> as the "Discord Provisioning" subsystem within the broader architecture.

---

## 0. Design Principles

**Core Philosophy: This is not a chat system. This is a distributed AI operating system.**

| Principle | Meaning |
|-----------|---------|
| Context Isolation | No shared history across tasks, agents, or divisions |
| Contract-Driven | Agents communicate via structured JSON contracts, not free-form messages |
| Event-Driven | All workflow coordination flows through the message bus |
| Separation of Concerns | UI routing, planning, orchestration, and execution are distinct layers |

---

## 1. System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        UI LAYER                             │
│   Telegram (entry/planning)  Discord (monitoring/control)   │
│   Feishu/Lark (file system)                                 │
└───────────────────────┬─────────────────────────────────────┘
                        │ EventEnvelope
┌───────────────────────▼─────────────────────────────────────┐
│              GATEWAY / ROUTER  (port 8000)                  │
│   EventBus → planner_sink or worker_sink                    │
└───────────┬─────────────────────────────────────────────────┘
            │ /events
┌───────────▼──────────────────────────────────────────────────┐
│   PLANNER  (port 8002)                                       │
│   Iterative planning via Telegram                            │
│   Reviewer slash commands: /review-technical, /review-biz    │
└───────────┬──────────────────────────────────────────────────┘
            │ PlanContract (JSON)
┌───────────▼──────────────────────────────────────────────────┐
│   ORCHESTRATOR  (port 8003)                                  │
│   Global Orchestrator  ─── Internal Task Bus (PostgreSQL)    │
│      ├── Engineering Orchestrator                            │
│      └── Sales Orchestrator                                  │
└───────────┬──────────────────────────────────────────────────┘
            │ TaskContract (JSON) via Internal Task Bus
┌───────────▼──────────────────────────────────────────────────┐
│   AGENT WORKERS  (port 8001 — refactored from old ai-agent)  │
│   Division agents: engineering/  sales/  ...                 │
└───────────┬──────────────────────────────────────────────────┘
            │ read/write
┌───────────▼──────────────────────────────────────────────────┐
│   MEMORY SYSTEM  (port 8004 — placeholder)                   │
│   Working Memory  ·  Knowledge Graph  ·  Vector Retrieval    │
└──────────────────────────────────────────────────────────────┘
```

---

## 2. Service Map

### Existing Services (refactored)

| Service | Port | Role | Changes |
|---------|------|------|---------|
| `gateway/` | 8000 | Platform I/O routing, EventBus | Add planner_sink, callback_query parsing, Discord provisioner |
| `ai-agent/` | 8001 | **Refactored → pure agent worker service** (old chat dispatch removed) | Strip legacy, add `POST /task`, division agents |

### New Services

| Service | Port | Role |
|---------|------|------|
| `planner/` | 8002 | Iterative planning with user; reviewer slash commands; produces PlanContract |
| `orchestrator/` | 8003 | Global + division orchestrators; task DAG execution (persisted in PostgreSQL) |
| `memory/` | 8004 | Unified memory service — placeholder |
| `nocodb` | 8005 | Self-hosted no-code DB UI (NocoDB) — CRUD for all PostgreSQL tables |

### Shared Resources (new directories, no service)

| Path | Purpose |
|------|---------|
| `contracts/` | Contract library — JSON files, version-controlled |
| `shared/` | Pydantic schemas shared across services (PlanContract, TaskContract, etc.) |

---

## 3. Directory Structure (Target State)

```
my_services/
├── gateway/                          (existing, minimal changes)
├── planner/                          NEW
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py                   FastAPI: /events (receives from gateway)
│       ├── config.py
│       ├── session.py                Planning session state machine
│       ├── agents/
│       │   ├── planner.py            Main planning LLM agent
│       │   └── reviewers/
│       │       ├── technical.py      Technical feasibility reviewer
│       │       └── business.py       Business/market reviewer
│       ├── shortcuts/                Pre-built workflow templates (JSON, no code needed)
│       │   ├── mvp.json              /mvp shortcut
│       │   ├── launch.json           /launch shortcut
│       │   └── api.json              /api shortcut
│       ├── store.py                  PostgreSQL: planning_sessions, session_messages, task_artifacts
│       └── models.py                 PlanContract, PlanSession, ShortcutTemplate schemas
├── orchestrator/                     NEW
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py                   FastAPI: /plan (receives PlanContract)
│       ├── config.py
│       ├── bus.py                    Internal task bus (asyncio.Queue, topics)
│       ├── global_orchestrator.py    DAG execution + cross-division contracts
│       ├── divisions/
│       │   ├── base.py               DivisionOrchestrator ABC
│       │   ├── engineering.py        Engineering division logic
│       │   └── sales.py              Sales division logic
│       ├── registry.py               Agent capability registry
│       ├── validator.py              Contract input/output validation (jsonschema)
│       └── models.py                 GlobalContract, TaskContract schemas
├── ai-agent/                         (refactored — old default/researcher/coder DELETED)
│   └── app/
│       ├── main.py                   (remove legacy chat dispatch + add task worker endpoint)
│       ├── agents/
│       │   ├── base.py               (add progress_callback, capabilities, supported_contracts)
│       │   ├── registry.py           (extend: division discovery + capability-based lookup)
│       │   ├── nerve.py              (DELETE — no longer needed; orchestrator does routing)
│       │   ├── llm_builder.py        (keep)
│       │   ├── engineering/          NEW division
│       │   │   ├── frontend/
│       │   │   │   ├── agent.py      capabilities: ["build_frontend"]
│       │   │   │   └── agent.md
│       │   │   └── backend/
│       │   │       ├── agent.py      capabilities: ["build_backend_api"]
│       │   │       └── agent.md
│       │   └── sales/                NEW division
│       │       ├── growth/
│       │       │   ├── agent.py      capabilities: ["growth_strategy"]
│       │       │   └── agent.md
│       │       └── outreach/
│       │           ├── agent.py      capabilities: ["outreach_campaign"]
│       │           └── agent.md
│       └── memory/
│           ├── store.py              (existing + discord_agent_channels table)
│           ├── working_memory.py     NEW placeholder
│           ├── knowledge_graph.py    NEW placeholder
│           └── vector_store.py       NEW placeholder
├── contracts/                        NEW (JSON files, not a service)
│   ├── _base_contract.json           Base schema definition
│   ├── global/
│   │   └── build_mvp_v1.json
│   ├── engineering/
│   │   ├── build_backend_api_v1.json
│   │   ├── build_frontend_v1.json
│   │   └── design_db_schema_v1.json
│   └── sales/
│       ├── launch_strategy_v1.json
│       └── outreach_campaign_v1.json
├── shared/                           NEW (Python package, mounted into services)
│   ├── contracts.py                  Pydantic models for PlanContract, GlobalContract, TaskContract
│   └── messages.py                   BusMessage schema
├── memory/                           NEW placeholder service
│   ├── Dockerfile
│   └── app/
│       ├── main.py                   FastAPI: /memory/store, /memory/retrieve
│       └── ...                       (placeholder — to be designed)
├── scripts/
├── tests/
│   ├── gateway/
│   ├── ai_agent/
│   ├── planner/                      NEW
│   └── orchestrator/                 NEW
└── docker-compose.yml                (add planner, orchestrator, memory services)
```

---

## 4. Layer Details

### 4.1 UI Layer

**Telegram** — Primary entry point for user interaction
- All planning interactions happen here
- User sends goal → routed to Planner service
- Planner responds with plan drafts via Telegram
- Approvals use **inline keyboard buttons** (see below) — not slash commands

**Telegram Inline Keyboard Buttons** (preferred over slash commands for approvals):
Telegram supports `InlineKeyboardMarkup` — buttons attached directly to a message that fire silent `callback_query` events when clicked (nothing is posted to the chat). This is the standard UI for approval flows in Telegram bots.

```
Planner sends message:
  "Here's the current plan: ..."
  [✅ Approve & Execute]  [✏️ Revise]  [❌ Cancel]
```

When the user clicks a button:
- A `callback_query` event arrives at the gateway Telegram adapter
- Gateway wraps it as an `EventEnvelope` with `event_type=callback` and `metadata.callback_data`
- The Planner service handles it by session state (no LLM call needed — pure routing)
- The planner edits the original Telegram message to replace buttons with a status line (e.g., "✅ Approved — dispatching to Orchestrator...")

The same pattern is used for division orchestrator sign-off (see §4.4).

**Callback data format** (64-byte Telegram limit):
```
"plan:{plan_id}:approve"
"plan:{plan_id}:revise"
"plan:{plan_id}:cancel"
"div:{task_id}:{division}:proceed"
"div:{task_id}:{division}:cancel"
```

**Discord** — Monitoring and control dashboard
- Organized by categories (see Section 7)
- Each component gets a channel
- Each task execution gets a thread within that channel
- Task history, LLM output streaming, and `!stop` happen in threads

**Feishu/Lark** — File system
- Receives final `plan.md` after planning is approved
- Receives task artifacts (code, reports, etc.) on completion
- Existing Feishu adapter in gateway handles file uploads

---

### 4.2 Gateway / Router

**Existing EventBus is kept unchanged** — it handles platform message routing.

**New routing rules in `gateway/app/router.py`** (currently implicit; needs to be made explicit):

```
source == telegram AND event_type == callback              → planner_sink  (inline button click)
source == telegram AND text starts with /plan              → planner_sink
source == telegram AND text starts with /goal              → planner_sink
source == telegram AND text starts with /finalize          → planner_sink
source == telegram AND text starts with /review-technical  → planner_sink
source == telegram AND text starts with /review-business   → planner_sink
source == telegram AND text starts with /teacher           → planner_sink  (works without active session)
source == telegram AND text starts with /{shortcut}        → planner_sink  (e.g. /mvp, /launch)
source == telegram AND session is active planning session  → planner_sink  (free-form replies)
source == discord AND channel_id in agent_channels         → worker_sink   (task execution)
default                                                    → (unrouted / ignored)
```

The gateway Telegram adapter must parse `callback_query` updates (Telegram sends these when inline buttons are clicked) and emit `EventEnvelope` with `event_type=callback`, `metadata.callback_data=<string>`.

**New `planner_sink`** — mirrors `agent_sink`, POSTs to planner service at port 8002.

**Discord Provisioner** — called at gateway startup (from previous plan, expanded):
- Now provisions categories + channels for ALL components (planner, orchestrators, agents)
- Uses division metadata from ai-agent `GET /agents` and orchestrator `GET /divisions`
- See Section 7 for full channel structure

---

### 4.3 Planner Layer (`planner/` service)

**Purpose**: Convert a user's goal into a `PlanContract` through an iterative, multi-agent review process.

**Planning Session State Machine**:
```
IDLE
  → [user sends /plan, /goal, or a shortcut command via Telegram]
COLLECTING_GOAL
  → [planner agent generates initial plan draft]
  → [send draft to Telegram — no buttons yet, just the plan text]
DISCUSSING
  → [user sends free-form feedback → planner revises → repeat N rounds]
  → [user invokes a reviewer slash command when satisfied with the draft]
    → /review-technical  → TechnicalReviewer runs → posts critique to Telegram
    → /review-business   → BusinessReviewer runs  → posts critique to Telegram
  → [user may call multiple reviewers and continue discussing]
  → [user types /finalize OR clicks ✅ Approve & Execute]
FINALIZING
  → [upload plan.md to Feishu]
  → [POST PlanContract to orchestrator]
  → [send Telegram message: "✅ Plan dispatched to Orchestrator"]
COMPLETE
```

> **Key change from earlier design**: Reviewers are **not** called automatically after each round. They are invoked on-demand via slash commands when the user decides the draft is ready for a review pass. This keeps the planning loop tight (user ↔ planner) and lets the user decide when to bring in reviewers.

> **Note on `/finalize`**: Triggers finalization on the current draft without any LLM call — pure state transition. Use after calling reviewers and incorporating their feedback. The `✅ Approve & Execute` inline button (sent alongside the latest plan draft) does the same thing via button click.

**Agents in Planner**:

| Agent | Triggered by | Session required? | Role |
|-------|-------------|-------------------|------|
| `PlannerAgent` | Any free-form message in active session | Yes | Main LLM: converts goal → task DAG; incorporates feedback |
| `TechnicalReviewer` | `/review-technical` | Yes | Reviews feasibility, tech risks, missing dependencies |
| `BusinessReviewer` | `/review-business` | Yes | Reviews market fit, resource needs, priority ordering |
| `TeacherAgent` | `/teacher <question>` | No (but context-aware) | Explains terminology, concepts, and what is happening in the current plan |

**TeacherAgent**:
- Can be called **at any time**, regardless of whether a planning session is active
- When called inside an active session, it receives the current plan draft as context so it can explain specific tasks, divisions, contracts, and DAG structure
- When called outside a session, it answers general questions about the system architecture and terminology
- Does **not** modify the plan or session state — pure read-only Q&A
- Responds directly to the Telegram message in the same topic thread (or general chat if no session)
- Uses a cheap/fast model (same tier as reviewers) — answers should be concise and plain-language
- System prompt focuses it on: explaining AI OS concepts, contract terminology, division roles, DAG concepts, and what the user's plan means in plain English

**Example**:
```
User: /teacher what is a task DAG?

Teacher: A DAG (Directed Acyclic Graph) is a way of describing tasks and their
dependencies — "eng_2 depends on eng_1" means eng_1 must finish before eng_2
can start. "Acyclic" means there are no circular dependencies (A can't wait for
B if B is already waiting for A). In your current plan, eng_db → eng_api → eng_ui
forms a chain: database first, then API, then UI.
```

Reviewer and teacher slash commands work without session context checks failing silently — `/review-*` returns an error if no session is active; `/teacher` always works.

**PlanContract Schema**:
```json
{
  "contract_type": "plan_contract_v1",
  "plan_id": "uuid",
  "goal": "string",
  "input": {},
  "tasks": [
    {
      "task_id": "string",
      "division": "engineering | sales | ...",
      "description": "string",
      "dependencies": ["task_id"]
    }
  ],
  "created_at": "ISO8601",
  "approved_by": "user_id"
}
```

**Telegram UX** (mimics Claude Code plan mode):
```
User: /plan Build an AI-powered CRM

Planner: 📋 Draft plan:
  • eng_1: Build data model and API         [no deps]
  • sales_1: Define ICP and outreach        [no deps]
  • eng_2: Build frontend dashboard         [→ eng_1]

  (Use /review-technical or /review-business when ready, or keep discussing)

User: Add auth to eng_1 and include an onboarding flow

Planner: 📋 Updated plan:
  • eng_1: Build data model, API, and auth  [no deps]
  • eng_3: Build onboarding flow            [→ eng_1]
  • sales_1: Define ICP and outreach        [no deps]
  • eng_2: Build frontend dashboard         [→ eng_1]

User: /review-technical

🔍 Technical Review:
  ✅ Auth included in eng_1 — good
  ⚠️  eng_3 (onboarding) has no frontend dep — consider adding → eng_2
  ✅ No circular dependencies

User: Good point, fix eng_3 to depend on eng_2

Planner: 📋 Updated plan:
  • eng_1: Build data model, API, and auth  [no deps]
  • sales_1: Define ICP and outreach        [no deps]
  • eng_2: Build frontend dashboard         [→ eng_1]
  • eng_3: Build onboarding flow            [→ eng_2]

  [✅ Approve & Execute]  [❌ Cancel]

User: (clicks ✅ Approve & Execute)

Planner: ✅ Plan finalized. Uploading to Feishu... Done.
         🚀 Dispatching to Orchestrator...
```

---

### 4.3b Pre-Built Workflow Shortcuts

For common scenarios that don't need planning (the task structure is already known), slash commands skip the Planner layer entirely and dispatch a pre-defined `PlanContract` directly to the Orchestrator.

**How it works**:
1. User types `/mvp My product idea here`
2. Gateway routes to Planner service (same sink)
3. Planner detects it's a known shortcut — does NOT invoke LLM
4. Loads the matching template from `planner/app/shortcuts/`
5. Fills in `input.description` from the user's text
6. Sends a preview to Telegram (no review rounds) with buttons [▶️ Run] [❌ Cancel]
7. On approval, dispatches directly to Orchestrator

**Shortcut template format** (`planner/app/shortcuts/{name}.json`):
```json
{
  "shortcut_id": "mvp",
  "display_name": "Build MVP",
  "description": "Standard MVP build: backend API, frontend UI, DB schema",
  "plan_template": {
    "goal": "Build MVP for: {input.description}",
    "tasks": [
      { "task_id": "eng_db", "division": "engineering", "description": "Design DB schema for {input.description}", "dependencies": [] },
      { "task_id": "eng_api", "division": "engineering", "description": "Build backend API", "dependencies": ["eng_db"] },
      { "task_id": "eng_ui", "division": "engineering", "description": "Build frontend UI", "dependencies": ["eng_api"] },
      { "task_id": "sales_gtm", "division": "sales", "description": "Prepare go-to-market strategy", "dependencies": ["eng_api"] }
    ]
  }
}
```

**Initial shortcut commands** (placeholders — expand as needed):

| Command | Shortcut ID | Pre-wired divisions |
|---------|------------|---------------------|
| `/mvp <description>` | `mvp` | engineering (db→api→ui), sales (gtm) |
| `/launch <product>` | `launch` | sales (outreach + launch strategy) |
| `/api <spec>` | `api` | engineering (db→api) |
| `/research <topic>` | `research` | (placeholder — add research division later) |

New shortcuts are added by dropping a JSON file in `planner/app/shortcuts/` — no code changes needed.

---

### 4.4 Orchestrator Layer (`orchestrator/` service)

**Hierarchical Structure**:
```
Global Orchestrator
  ├── Engineering Orchestrator
  │     ├── routes to: frontend agent, backend agent
  └── Sales Orchestrator
        ├── routes to: growth agent, outreach agent
```

**Global Orchestrator** responsibilities:
1. Receive `PlanContract` from Planner
2. Convert to `GlobalContract` with cross-division I/O schemas
3. Build execution DAG from task dependencies
4. Dispatch tasks to division orchestrators respecting dependency order
5. Collect outputs and coordinate cross-division data passing
6. Report overall status to Discord `#global-orchestrator` channel

**GlobalContract Schema**:
```json
{
  "contract_type": "global_contract_v1",
  "contract_id": "string",
  "plan_id": "string (ref to PlanContract)",
  "input_schema": {},
  "output_schema": {},
  "subtasks": [
    {
      "task_id": "string",
      "division": "string",
      "contract_id": "string (ref to contract library)",
      "depends_on": ["task_id"]
    }
  ]
}
```

**Division Orchestrator** responsibilities:
1. Receive a division-scoped task from the internal task bus
2. Break down into subtasks using contract library
3. Match subtasks to agents via capability registry
4. **Forward step breakdown to Telegram** for user visibility (and optional sign-off)
5. Dispatch subtasks as `TaskContract` instances
6. Handle retries and failures per contract constraints
7. Report execution progress to Discord division channel

**Division Orchestrator → Telegram Forward**:
After step breakdown is complete, the division orchestrator sends a structured summary to Telegram before execution begins:

```
🔧 Engineering Orchestrator — Task: "Build MVP API"

Planned steps:
  1. design_db_schema_v1 → backend agent     [no deps]
  2. build_backend_api_v1 → backend agent    [→ step 1]

  [▶️ Proceed]  [❌ Cancel Division]
```

- If user clicks **▶️ Proceed** (or ignores for N minutes — auto-proceed timeout), execution starts
- If user clicks **❌ Cancel Division**, that division's tasks are cancelled; other divisions continue
- The auto-proceed timeout (e.g., 5 minutes) prevents blocking the whole system on a missed notification
- The timeout duration is configurable per division in `orchestrator/app/config.py`

**Division Orchestrator System Prompt** (see detailed example in user's spec).
Key constraint: the orchestrator **never executes tasks**, only produces structured subtask definitions.

**Agent Capability Registry** (in orchestrator):
```json
{
  "agent_id": "backend_agent_v1",
  "service": "ai-agent",
  "endpoint": "http://workers:8001/task",
  "domain": "engineering",
  "capabilities": ["build_backend_api", "database_design"],
  "supported_contracts": ["build_backend_api_v1", "design_db_schema_v1"],
  "status": "active"
}
```

Registry is loaded from `contracts/` directory at startup + from `GET /agents` on ai-agent service.

---

### 4.5 Contract System

**Contract = Schema + Registry + Validator + Execution Protocol**

**Base Contract Schema** (all contracts inherit):
```json
{
  "contract_id": "string",
  "version": "v1",
  "task_type": "string",
  "domain": "engineering | sales | legal | ...",
  "input_schema": { "type": "object", "properties": {}, "required": [] },
  "output_schema": { "type": "object", "properties": {}, "required": [] },
  "constraints": {
    "max_tokens": 4000,
    "timeout": 60,
    "retries": 2
  },
  "assume": ["string"],
  "guarantee": ["string"],
  "success_criteria": ["string"]
}
```

**Contract Library** (`contracts/` directory — JSON files, version-controlled):
- Loaded into orchestrator at startup
- Division orchestrators SELECT from library (never invent new contracts)
- New contracts added by committing a new JSON file

**Validation** (in `orchestrator/app/validator.py`):
- `validate_input(contract, data)` — jsonschema validation before agent call
- `validate_output(contract, data)` — jsonschema validation after agent returns
- Validation failures trigger retry logic per `constraints.retries`

**TaskContract** (sent from orchestrator to agent):
```json
{
  "contract_type": "task_contract_v1",
  "task_id": "string",
  "contract_id": "string (ref to contract library)",
  "correlation_id": "global_contract_id",
  "agent_id": "string",
  "input": {},
  "discord_thread_id": "string (for progress streaming)",
  "created_at": "ISO8601"
}
```

---

### 4.6 Message Bus Design

**Decision: Keep Two Buses. They serve distinct concerns.**

| Bus | Location | Transport | Purpose |
|-----|----------|-----------|---------|
| **Platform Bus** | `gateway/app/bus.py` | asyncio.Queue (in-process) | UI message routing: Telegram/Discord → planner or agent |
| **Task Bus** | `orchestrator/app/bus.py` | asyncio.Queue (in-process) | Workflow execution: orchestrator → division orchestrators → agents |

**Why not merge**: The platform bus deals with real-time user I/O (low latency, best-effort delivery). The task bus needs task state persistence, retry logic, and dependency ordering. Merging adds complexity with no benefit on a single-server deployment.

**Platform Bus** (unchanged from existing): routes `EventEnvelope` to sinks.

**Task Bus Topics** (`orchestrator/app/bus.py`):
```
tasks.global          → Global Orchestrator processes PlanContract
tasks.engineering     → Engineering Orchestrator processes division tasks
tasks.sales           → Sales Orchestrator processes division tasks
events.task.completed → Task result published for dependent tasks to proceed
events.agent.output   → Partial output (progress streaming)
events.error          → Task failure, retry or escalate
```

**Task Bus Message Schema**:
```json
{
  "message_id": "uuid",
  "correlation_id": "global_contract_id",
  "task_id": "task_456",
  "topic": "tasks.engineering",
  "producer": "global_orchestrator",
  "consumer": "engineering_orchestrator",
  "type": "task_dispatch | task_result | task_error | agent_output",
  "payload": {},
  "timestamp": "ISO8601"
}
```

**Task Bus Implementation**: asyncio.Queue per topic, with a dispatcher that fans out to consumers. Task state (pending/running/completed/failed) persisted in PostgreSQL so it survives restarts.

---

### 4.7 Agent Workers

**BaseAgent changes** (from previous plan, carried forward):
- `run()` gains optional `progress_callback: Callable[[str], Awaitable[None]] | None`
- New: agents also expose `capabilities: list[str]` class attribute
- New: agents also expose `supported_contracts: list[str]` class attribute

**New agent endpoint on ai-agent service**: `POST /task`
- Receives `TaskContract`
- Validates input against contract schema
- Runs the matching agent
- Validates output
- Returns `TaskResult` to orchestrator

**Division Agent Structure**:
```
ai-agent/app/agents/
├── engineering/
│   ├── __init__.py            (division metadata)
│   ├── frontend/
│   │   └── agent.py           capabilities: ["build_frontend", "consume_api"]
│   └── backend/
│       └── agent.py           capabilities: ["build_backend_api", "database_design"]
└── sales/
    ├── __init__.py
    ├── growth/
    │   └── agent.py           capabilities: ["growth_strategy", "market_analysis"]
    └── outreach/
        └── agent.py           capabilities: ["outreach_campaign", "email_copywriting"]
```

**Registry extension** (`agents/registry.py`):
- Auto-discovers flat agents (existing): `agents/{name}/agent.py`
- Auto-discovers division agents (new): `agents/{division}/{name}/agent.py`
- `find_by_capability(cap)` → list of agents with that capability
- `find_by_contract(contract_id)` → list of agents supporting that contract

---

### 4.8 Per-Agent Model Selection (Suggestions)

The system has many agents with varying task complexity. Using a large expensive model everywhere wastes money; using a small model for complex orchestration decisions degrades quality. This section proposes ways to configure the model per agent.

**Recommended model tiers** (starting point):

| Agent / Component | Suggested tier | Rationale |
|-------------------|---------------|-----------|
| Global Orchestrator | Large (Sonnet / Gemini Pro) | Complex cross-division reasoning |
| Division Orchestrators | Medium (Flash / Haiku) | Structured decomposition, well-defined output |
| PlannerAgent | Large | Creative, multi-step reasoning with user |
| TechnicalReviewer / BusinessReviewer | Medium | Focused critique, shorter output |
| TeacherAgent | Small / Medium | Q&A, plain-language answers |
| Backend / Frontend agents | Large | Code generation quality matters |
| Growth / Outreach agents | Medium | Structured text, less code |

---

**Option A: Per-agent config file alongside `agent.py` (recommended for Phase 5)**

Each agent directory gets an `agent_config.json`:
```json
{
  "model_provider": "google",
  "model_name": "gemini-2.0-flash",
  "fallback_provider": "anthropic",
  "fallback_model": "claude-haiku-4-5-20251001"
}
```
- Registry reads `agent_config.json` at load time and passes it to `llm_builder.build_llm()`
- If absent, falls back to the global provider priority in `.env`
- **Pros**: Config lives next to the agent; easy to version-control; no UI needed for initial setup
- **Cons**: Requires file edit + redeploy to change

**Option B: NocoDB model override (recommended for runtime changes without redeploy)**

Add a `agent_model_config` table in PostgreSQL:
```sql
agent_model_config (
  agent_id        VARCHAR PRIMARY KEY,   -- e.g. "engineering/backend"
  provider        VARCHAR,               -- "google" | "anthropic" | "openai"
  model_name      VARCHAR,               -- e.g. "gemini-2.0-flash"
  updated_at      TIMESTAMPTZ
)
```
- Worker service reads this table at task dispatch time (with a short TTL in-memory cache)
- Override via NocoDB — click a cell, change the model name, save
- If no row exists for an agent, falls back to `agent_config.json` → env priority
- **Pros**: Runtime changes without redeploy; visual table editing via NocoDB; full audit trail
- **Cons**: DB read per task (mitigated by cache)

**Option C: Discord slash command for quick changes**

In the agent's Discord channel (e.g., `#backend`):
```
/model set gemini-2.0-flash
```
This updates the `agent_model_config` table for that agent. Restricted to admin users.
Complements Option B — NocoDB for bulk edits, Discord command for quick single-agent changes.

**Option D: Telegram `/agent-model` command**
```
/agent-model backend gemini-2.0-flash
/agent-model list
```
Similar to Option C but accessible from Telegram. Useful when you're in a planning session and realize an agent's model needs adjusting before dispatching.

> **Recommendation**: Implement **Option A** in Phase 5 (file-based default per agent). Add **Option B** (NocoDB table) in Phase 5 as well since NocoDB is already running. Add **Option C or D** commands later as convenience wrappers that write to the same table.

---

### 4.9 Memory System (Placeholder)

Three memory tiers — interfaces defined now, implementations deferred:

| Tier | Scope | Purpose | Placeholder Location |
|------|-------|---------|---------------------|
| **Working Memory** | Per-task | Context window for current task execution | `ai-agent/app/memory/working_memory.py` |
| **Knowledge Graph** | Per-agent / Per-division | Relationships between concepts, past decisions | `ai-agent/app/memory/knowledge_graph.py` |
| **Vector Retrieval** | Global | Successful trajectories, lessons learned, code snippets | `ai-agent/app/memory/vector_store.py` |

**Memory retrieval flow** (future):
```
Task arrives → fetch relevant memories (vector search on task description)
Agent runs   → working memory tracks tool calls + intermediate results
Task done    → if successful, store trajectory in vector store
             → update knowledge graph with new relationships
```

**`memory/` service** (placeholder): Will expose a typed REST API — see `docs/plan/plan_memory.md` for the full service contract and ABC interface definition. For now, a stub that logs and returns empty results.

---

## 5. Discord Channel Structure

**Full channel map auto-provisioned at gateway startup**:

```
Discord Server
│
├── 📂 PLANNER
│   ├── #planner                   Planning sessions (threads = one per session)
│   ├── #technical-reviewer        /review-technical output (threads = one per review call)
│   ├── #business-reviewer         /review-business output
│   └── #teacher                   /teacher Q&A log (threads = one per question)
│
├── 📂 GLOBAL ORCHESTRATOR
│   └── #global-orchestrator       DAG execution status (threads = one per PlanContract)
│
├── 📂 ENGINEERING DIVISION
│   ├── #engineering-orchestrator  Task breakdown output (threads = one per division task)
│   ├── #backend                   Backend agent (threads = one per task)
│   └── #frontend                  Frontend agent (threads = one per task)
│
└── 📂 SALES DIVISION
    ├── #sales-orchestrator
    ├── #growth
    └── #outreach
```

**Thread-per-task isolation**:
- When a new `TaskContract` arrives for an agent, create a new Discord thread in that agent's channel
- Thread name: `task_{task_id}_{short_description}`
- All LLM streaming output, tool calls, and intermediate results post to the thread
- Final result is pinned in the thread
- `!stop` in a thread cancels that specific task (not all tasks for the agent)
- Thread is archived after task completion

**Auto-provisioning logic** (gateway startup, expanded from previous plan):
1. Fetch division/agent metadata from `GET workers:8001/agents` and `GET orchestrator:8003/divisions`
2. For each division: find or create category `{DIVISION} DIVISION`
3. Create `#{division}-orchestrator` channel in that category
4. Create `#{agent-name}` channel for each agent in that division
5. Create `PLANNER` category with planner/reviewer channels
6. Create `GLOBAL ORCHESTRATOR` category
7. Register all channel IDs back to orchestrator and ai-agent via internal endpoints
8. Store in `discord_agent_channels` and new `discord_orchestrator_channels` tables

---

## 6. Contract Library (Initial Set)

Files under `contracts/` — committed to repo, loaded at orchestrator startup:

```
contracts/
├── _base_contract.json
├── global/
│   └── build_mvp_v1.json
├── engineering/
│   ├── build_backend_api_v1.json     input: api_spec, db_schema → output: api_code, endpoints
│   ├── build_frontend_v1.json        input: api_spec, design_spec → output: ui_code, components
│   ├── design_db_schema_v1.json      input: requirements → output: schema_sql, erd
│   └── integrate_api_v1.json         input: api_spec, frontend_code → output: integrated_code
└── sales/
    ├── launch_strategy_v1.json        input: product_description → output: go_to_market_plan
    └── outreach_campaign_v1.json      input: icp_profile → output: email_sequences, targeting
```

---

## 7. Data Flow Examples

### Planning Flow
```
User (Telegram): /plan Build AI CRM
  → Gateway → planner_sink → POST planner:8002/events
  → PlannerAgent generates draft → reply posted to Telegram + logged to Discord #planner thread
  → [user and planner discuss N rounds via free-form messages]
  → User: /review-technical
  → TechnicalReviewer runs → critique posted to Telegram + logged to Discord #technical-reviewer thread
  → [user incorporates feedback, continues discussing]
  → User clicks ✅ Approve & Execute (or types /finalize)
  → plan.md uploaded to Feishu
  → POST orchestrator:8003/plan with PlanContract
```

### Task Execution Flow
```
Orchestrator receives PlanContract
  → Global Orchestrator builds GlobalContract, starts DAG
  → Task eng_1 has no deps → dispatch to tasks.engineering topic
  → Engineering Orchestrator receives task
    → selects contract: build_backend_api_v1
    → finds agent: backend_agent (has capability build_backend_api)
    → validates input against contract input_schema
    → POST workers:8001/task with TaskContract
      → creates Discord thread in #backend: "task_eng_1_build_api"
      → backend agent runs with progress_callback → streams to thread
      → returns TaskResult
    → validates output against contract output_schema
    → publishes events.task.completed for eng_1
  → Task eng_2 depends on eng_1 → now unblocked → dispatch to tasks.engineering
  → Task sales_1 depends on eng_1 → now unblocked → dispatch to tasks.sales
```

---

## 8. What Changes in Existing Files

### `gateway/app/adapters/telegram.py`
- Parse `message.message_thread_id` from all inbound updates; include in `EventEnvelope.metadata.thread_id`
- Parse `callback_query.message.message_thread_id` for button clicks within topics
- Add `create_forum_topic(chat_id, name) -> int` method (returns `message_thread_id`)
- Pass `message_thread_id` in all `sendMessage` / `sendPhoto` / etc. calls when `metadata.thread_id` is set
- Add parsing for `callback_query` updates → emit `EventEnvelope(event_type=callback, metadata={callback_data, message_id, thread_id})`
- Add `edit_message(chat_id, message_id, text, reply_markup, thread_id?)` method
- Add `send_message_with_buttons(chat_id, text, inline_keyboard, thread_id?)` method

### `gateway/app/bus.py`
- Keep unchanged. Add a new `planner_sink` to the sink list.

### `gateway/app/main.py`
- Add `planner_sink` to lifespan startup
- Add routing rules: Telegram `callback_query` events AND `/plan`, `/goal`, `/finalize`, shortcut commands → planner_sink

### `gateway/app/adapters/discord.py`
- Expand `_provision_agent_channels()` to provision full channel structure (categories, orchestrator channels, agent channels)
- Thread creation: new method `create_thread(channel_id, task_id, name) -> thread_id`

### `ai-agent/app/agents/` — Deleted
- `default/`, `researcher/`, `coder/` — **DELETED**. Clean slate for new division agents.
- `nerve.py` — **DELETE** (routing responsibility moves to orchestrator)

### `ai-agent/app/agents/base.py`
- Add `progress_callback` to `run()` (from previous plan)
- Add `capabilities: list[str] = []` class attribute
- Add `supported_contracts: list[str] = []` class attribute

### `ai-agent/app/agents/registry.py`
- Replace flat discovery (`agents/{name}/agent.py`) with division discovery (`agents/{division}/{name}/agent.py`)
- Add `find_by_capability(cap) -> list[BaseAgent]`
- Add `find_by_contract(contract_id) -> list[BaseAgent]`

### `ai-agent/app/main.py`
- Remove legacy chat dispatch (`_dispatch`, `/list`, `/help`, `/reset`, `/clear`, `/settings`, nerve routing)
- Add `POST /task` endpoint (receives TaskContract, runs agent worker mode)
- Add `GET /divisions` endpoint (returns division structure for provisioner)
- Keep fire-and-forget task execution with `!stop` support
- Discord thread_id routing (progress → specific thread)

### `ai-agent/app/memory/store.py`
- Add `discord_agent_channels` table (from previous plan)
- Add `discord_thread_tasks` table: `(task_id, discord_thread_id, agent_name, status)`
- Add `task_state` table: `(task_id, status, contract_id, input_json, output_json, created_at, updated_at)` — for task bus durability

### `planner/app/store.py` (new)
- `planning_sessions` table: `(session_id, telegram_chat_id, thread_id, topic_name, status, current_draft, created_at, updated_at)`
- `session_messages` table: `(id, session_id, thread_id, message_id, role, reviewer_type, content, timestamp)`
- `task_artifacts` table: `(artifact_id, task_id, contract_id, artifact_key, content_type, content, created_at)` — shared with orchestrator

### `gateway/app/config.py`
- **Rename** `telegram_webhook_url: str = ""` → `tailscale_base_url: str = ""` (reads `TAILSCALE_BASE_URL` env var)
- Add `discord_monitor_guild_id`, `discord_monitor_category_name` (from previous plan, now multiple categories)
- Add `planner_url: str = "http://planner:8002"`
- Add `orchestrator_url: str = "http://orchestrator:8003"`

### `gateway/app/adapters/telegram.py`
- **Rename** `self._webhook_url = settings.telegram_webhook_url` → `settings.tailscale_base_url`
- Update log message: `"TAILSCALE_BASE_URL not set — skipping Telegram webhook registration"`
- Webhook URL construction unchanged: `f"{settings.tailscale_base_url.rstrip('/')}/adapters/telegram/webhook"`

### `.env.example`
- **Remove** `TELEGRAM_WEBHOOK_URL=https://yourdomain.example.com` line (already superseded by `TAILSCALE_BASE_URL=`)
- Update comment on `TAILSCALE_BASE_URL` to mention it is also used for Telegram webhook registration

> **Manual action required**: After deploying this refactor, rename `TELEGRAM_WEBHOOK_URL` → `TAILSCALE_BASE_URL` in your `.env` file on the server.

---

## 9. Implementation Phases

### Phase 1: Foundation (Core Infrastructure)
Clean up legacy code and establish the base interfaces that all subsequent phases build on.

1. `gateway/app/config.py` + `gateway/app/adapters/telegram.py` + `.env.example` — **rename `TELEGRAM_WEBHOOK_URL` → `TAILSCALE_BASE_URL`** (also rename `.env` on server manually)
2. `ai-agent/app/agents/nerve.py` — **DELETE**
3. `ai-agent/app/main.py` — strip legacy chat dispatch; stub out `POST /task` and `GET /divisions`
4. `ai-agent/app/agents/base.py` — add `progress_callback`, `capabilities`, `supported_contracts`
5. `ai-agent/app/agents/registry.py` — replace flat discovery with division discovery
6. `ai-agent/app/memory/store.py` — add `discord_agent_channels`, `discord_thread_tasks`, `task_state` tables
7. `gateway/app/adapters/telegram.py` — add `message_thread_id` parsing, `create_forum_topic`, thread-aware send/edit
8. `gateway/app/adapters/discord.py` — basic provisioner (categories + channels from division metadata)
9. `docker-compose.yml` — add NocoDB service on port 8005
10. Test: registry discovers division agents; Discord categories provisioned; Telegram topics round-trip works

### Phase 2: Contract System + Registry
Build the contract infrastructure before adding orchestration logic.

1. `contracts/` directory — initial contract JSON files
2. `shared/contracts.py` — Pydantic models for all contract types
3. `ai-agent/app/agents/base.py` — add `capabilities`, `supported_contracts`
4. `ai-agent/app/agents/registry.py` — `find_by_capability`, `find_by_contract`, division discovery
5. `orchestrator/app/validator.py` — jsonschema validation
6. Test: contract validation and agent lookup work correctly

### Phase 3: Planner Service
7. `planner/` — full service: PlannerAgent, reviewers, session state machine
8. `gateway/` — add planner_sink, routing rules
9. `gateway/app/adapters/discord.py` — add Planner category provisioning
10. Test: full planning loop via Telegram, plan.md upload to Feishu

### Phase 4: Orchestrator Service
11. `orchestrator/` — Global Orchestrator, division orchestrators, task bus
12. `ai-agent/app/main.py` — add `POST /task` worker endpoint
13. Discord thread creation per task
14. `gateway/app/adapters/discord.py` — full provisioner with all categories
15. Test: full flow from PlanContract → task execution → Discord threads

### Phase 5: Division Agents
16. `ai-agent/app/agents/engineering/` — backend, frontend agents
17. `ai-agent/app/agents/sales/` — growth, outreach agents
18. Register capabilities and contracts
19. Test: end-to-end "build MVP" goal → all tasks executed in Discord threads

### Phase 6: Memory System (Placeholders → Implementation)
20. `ai-agent/app/memory/working_memory.py` — task-scoped context window management
21. `ai-agent/app/memory/vector_store.py` — trajectory storage and retrieval
22. `ai-agent/app/memory/knowledge_graph.py` — relationship graph
23. `memory/` service — unified memory API

---

## 10. Decisions & Open Questions

### ✅ Resolved

**Q1 — Orchestrator as separate service**: **Separate services confirmed.**
- `planner/` = port 8002, `orchestrator/` = port 8003
- Old `ai-agent/` service is refactored in-place → becomes the **worker service** on port 8001 (all legacy chat dispatch removed)
- New Docker Compose service name: `workers` (was `ai-agent`)

**Q2 — Task bus durability**: **PostgreSQL confirmed.**
- All dispatched tasks written to a `task_state` table in PostgreSQL before going onto the asyncio.Queue
- On orchestrator restart: query `task_state WHERE status IN ('pending', 'running')` and replay
- Task state transitions: `pending → running → completed | failed | cancelled`

**Q3 — Feishu file upload**: **Action required — manual setup.**
The Feishu adapter currently only handles messaging. To upload `plan.md`, you need to:
1. In Feishu Open Platform, enable the `drive:drive` permission scope for the bot app
2. Get the `folder_token` of the target folder (from Feishu Drive URL: `https://your-company.feishu.cn/drive/folder/{folder_token}`)
3. Add `FEISHU_DRIVE_FOLDER_TOKEN` to `.env`
4. The planner service will call `POST /open-apis/drive/v1/files/upload_all` with the plan.md content
   - API docs: `https://open.feishu.cn/document/server-docs/docs/drive-v1/upload/upload_all`
5. The existing Feishu adapter in gateway needs a new `upload_file(folder_token, filename, content)` method

**Q4 — Cross-division artifact storage**: **PostgreSQL `task_artifacts` table confirmed.**
```sql
task_artifacts (
  artifact_id   UUID PRIMARY KEY,
  task_id       VARCHAR NOT NULL,       -- producing task
  contract_id   VARCHAR NOT NULL,
  artifact_key  VARCHAR NOT NULL,       -- matches output_schema property name
  content_type  VARCHAR,                -- "text/plain", "application/json", etc.
  content       TEXT,
  created_at    TIMESTAMPTZ
)
```
When `sales_1` needs output from `eng_1`, the orchestrator fetches `artifact_key=api_spec WHERE task_id=eng_1` before constructing `sales_1`'s TaskContract input.

---

### ✅ Q5 — Planning Session Persistence: **Telegram Topics confirmed**

**Decision**: Use Telegram Forum Topics (threads) for session isolation. Bot thread mode is already enabled.

**How it works**:
- The Telegram group is a supergroup with "Forum Topics" enabled
- Each new planning session or job triggers `createForumTopic` → returns a `ForumTopic` with a `message_thread_id`
- All subsequent messages for that session are sent/received with `message_thread_id` set
- Multiple sessions (topics) run in parallel — each in its own thread — completely isolated
- All thread messages are synced to PostgreSQL as they arrive for durability and CRUD access (see below)

**Telegram API used**:
- `createForumTopic(chat_id, name, icon_color?)` → creates a new topic, returns `message_thread_id`
- `sendMessage(chat_id, text, message_thread_id=...)` → send to specific topic
- `editMessageText(chat_id, message_id, text, message_thread_id=...)` → edit inline buttons in topic
- Inbound: every message update includes `message.message_thread_id` → gateway extracts this and puts it in `EventEnvelope.metadata.thread_id`

**Gateway Telegram adapter changes**:
- Parse `message.message_thread_id` from all incoming updates; include in `EventEnvelope.metadata`
- Parse `callback_query.message.message_thread_id` for button clicks within topics
- Add `create_forum_topic(chat_id, name) -> int` method (returns `message_thread_id`)
- Pass `message_thread_id` in all `sendMessage` calls when `metadata.thread_id` is set
- The planner service calls `create_forum_topic` at session start and stores the returned ID

**PostgreSQL schema for thread sync**:
```sql
planning_sessions (
  session_id        UUID PRIMARY KEY,
  telegram_chat_id  VARCHAR NOT NULL,
  thread_id         INTEGER NOT NULL,          -- Telegram message_thread_id
  topic_name        VARCHAR NOT NULL,
  status            VARCHAR NOT NULL,          -- active | complete | cancelled
  current_draft     JSONB,                     -- latest PlanContract draft
  created_at        TIMESTAMPTZ,
  updated_at        TIMESTAMPTZ,
  UNIQUE (telegram_chat_id, thread_id)
)

session_messages (
  id                UUID PRIMARY KEY,
  session_id        UUID REFERENCES planning_sessions,
  thread_id         INTEGER NOT NULL,
  message_id        INTEGER,                   -- Telegram message_id (for edits)
  role              VARCHAR NOT NULL,          -- user | planner | reviewer
  reviewer_type     VARCHAR,                   -- technical | business | null
  content           TEXT NOT NULL,
  timestamp         TIMESTAMPTZ
)
```

**Session routing logic** (in planner service):
- Message arrives with `thread_id` in metadata
- Look up `planning_sessions WHERE thread_id = X AND status = 'active'`
- If found → resume session (load `current_draft` + last N messages from `session_messages`)
- If not found + message is `/plan` or `/goal` → create new topic + new session row
- New sessions for parallel jobs each get their own topic (parallel execution fully supported)

---

### ✅ Q8 — PostgreSQL CRUD UI

You want to freely manage data in PostgreSQL (view, edit, delete planning sessions, tasks, artifacts, etc.) from Telegram or Discord. Three approaches, not mutually exclusive:

---

**Option A: NocoDB — self-hosted no-code DB UI (recommended)**
- NocoDB connects to your existing PostgreSQL and exposes a spreadsheet/Airtable-style UI
- Full CRUD: click to edit cells, filter rows, bulk delete, create records
- Add as a Docker service; access via Tailscale (no public port needed)
- Zero schema changes — reads your existing tables directly
- Also has a REST API and can trigger webhooks on record changes

```yaml
# docker-compose addition
nocodb:
  image: nocodb/nocodb:latest
  ports: ["8005:8080"]    # internal only, access via Tailscale
  environment:
    NC_DB: "pg://postgres:5432?u=appuser&p=${APP_DB_PASSWORD}&d=myservices"
  networks: [data]
```

Access URL: `${TAILSCALE_BASE_URL}:8005` (e.g. `https://your-machine.tail6c059c.ts.net:8005`).
Add `TAILSCALE_BASE_URL=` to `.env` — same base URL already used by `TELEGRAM_WEBHOOK_URL`.

**Pros**: Best UX, no code, full SQL power behind it, handles JOINs and filtering well.
**Cons**: Another Docker service (~200MB image); requires Tailscale access to browse.

---

**Option B: Adminer — minimal web SQL client**
- Single Docker container, ~10MB. Provides a basic web SQL interface (run queries, browse tables, edit rows).
- Less polished than NocoDB but extremely lightweight.

```yaml
adminer:
  image: adminer
  ports: ["8006:8080"]
  networks: [data]
```

**Pros**: Tiny, instant, no config needed.
**Cons**: Raw SQL feel; no visual filters; less friendly for non-SQL users.

---

**Option C: Telegram/Discord bot CRUD commands (for quick ops)**
For small targeted operations without opening a browser, add admin slash commands to the gateway:

| Platform | Command | Action |
|----------|---------|--------|
| Telegram | `/admin list-sessions` | Show active planning sessions |
| Telegram | `/admin cancel-session {id}` | Cancel a session |
| Telegram | `/admin list-tasks` | Show running/pending tasks |
| Telegram | `/admin cancel-task {task_id}` | Cancel a task |
| Discord | `/admin db-query {sql}` | Run a SELECT query (read-only, admin-only channel) |
| Discord | `/admin clear-artifacts {task_id}` | Delete artifacts for a task |

These are implemented as a new `admin_sink` in the gateway and a lightweight `admin/` module (or just extra endpoints on the planner/orchestrator). Access is restricted by `user_id` allowlist in config.

**Pros**: Quick ops without leaving Telegram/Discord; great for monitoring.
**Cons**: Limited to pre-defined operations; no visual table browsing.

---

**Recommendation**: Run **NocoDB** (Option A) as a Docker service for full CRUD browsing, plus add a small set of **Telegram admin commands** (Option C) for the most common quick ops (cancel task, list sessions). Adminer is a good fallback if NocoDB feels heavy.

---

### ❓ Still Open

**Q6 — Discord thread permissions**: Discord threads require `CREATE_PUBLIC_THREADS` bot permission. Verify this is enabled in the Discord Developer Portal before Phase 4 implementation.

**Q7 — Memory tier boundaries**: Deferred to Phase 6. See `docs/plan/plan_memory.md` for implementation options.
