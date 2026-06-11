# tutorial.md — Build This Repository from an Empty Folder

This guide walks through creating the full distributed AI operating system from scratch.

It covers:
- The exact folder/file creation order for each service
- How the services connect to each other
- The complete data flow from user message to agent response
- Code snippets for the critical connection points

---

## 0. System Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        UI LAYER                             │
│   Telegram (planning)      Discord (monitoring / control)   │
└───────────────────────┬─────────────────────────────────────┘
                        │ EventEnvelope (HTTP webhook)
┌───────────────────────▼─────────────────────────────────────┐
│              GATEWAY  (port 8000)                           │
│   EventBus → planner_queue or agent_queue                   │
└───────────┬──────────────────────────┬──────────────────────┘
            │ /events                  │ /events
┌───────────▼──────────┐   ┌───────────▼──────────────────────┐
│  PLANNER  (port 8002)│   │     WORKERS  (port 8001)         │
│  Planning sessions   │   │  Division agents: POST /task     │
│  Telegram forum topics│   │  Streaming progress → Discord   │
└───────────┬──────────┘   └───────────▲──────────────────────┘
            │ PlanContract              │ TaskContract
┌───────────▼──────────────────────────┴──────────────────────┐
│              ORCHESTRATOR  (port 8003)                      │
│  POST /plan/execute → decompose → dispatch to workers       │
└─────────────────────────────────────────────────────────────┘
            All services read/write ↓
┌─────────────────────────────────────────────────────────────┐
│               MEMORY  (port 8004)                           │
│  working (task) · knowledge (agent) · vector (trajectory)   │
└─────────────────────────────────────────────────────────────┘
```

**Data flow for a planning conversation:**
```
User sends Telegram message
  → Gateway EventBus detects planner command → planner_queue
  → Planner.handle_event() → LLM generates clarifying question
  → Gateway /outbound/send → Telegram reply
  → ... (iterative discussion) ...
  → User clicks Approve button (callback_query)
  → Planner sends PlanContract → POST /plan/execute (Orchestrator)
  → Orchestrator decomposes into TaskContracts → POST /task (Workers)
  → Workers run agents, stream progress → Discord channels
  → Workers POST /task/result → Orchestrator
  → Orchestrator builds summary → Telegram forum topic
```

---

## 1. Final Target Structure

```
my_services/
├── gateway/              Platform I/O, EventBus, routing
├── workers/              Division agent execution service
│   └── app/
│       ├── agents/
│       │   ├── base.py
│       │   ├── registry.py       Discovers agents/{division}/{name}/
│       │   ├── llm_builder.py
│       │   └── {division}/
│       │       └── {name}/
│       │           ├── agent.py
│       │           └── agent.md
│       ├── memory/
│       │   └── store.py          conversation_turns, task_state, discord channels
│       └── main.py               POST /task, /task/cancel, /task/{id}/status
├── planner/              Iterative planning via Telegram
│   └── app/
│       ├── agents/               PlannerAgent, TechnicalReviewer, TeacherAgent
│       ├── shortcuts/            Pre-built shortcut templates (/mvp, /launch, etc.)
│       ├── session.py            Planning state machine
│       ├── store.py              planning_sessions, planning_turns, plan_snapshots
│       └── main.py               POST /events, GET /shortcuts
├── orchestrator/         Plan decomposition and task dispatch
│   └── app/
│       ├── store.py              global_contracts, task_results
│       ├── validator.py          Contract schema validation
│       └── main.py               POST /plan/execute, POST /task/result
├── memory/               Three-tier memory storage
│   └── app/
│       ├── models.py             MemoryRecord, MemoryQuery, MemoryTier
│       ├── backends/
│       │   ├── base.py           MemoryBackend ABC
│       │   ├── stub.py           No-op stub
│       │   └── postgres_json.py  Full three-tier PostgreSQL backend
│       └── main.py               POST /memory/store, POST /memory/retrieve
├── contracts/            JSON contract schemas
│   ├── base_contract.json
│   └── {division}/
│       └── {name}.json
├── shared/               Cross-service Pydantic models
│   └── contracts.py      PlanContract, GlobalContract, TaskContract, TaskResult
├── tests/
│   ├── gateway/
│   ├── workers/
│   ├── contracts/
│   ├── planner/
│   ├── orchestrator/
│   └── memory/
├── scripts/
├── docs/
├── .github/workflows/
│   ├── build-and-push.yml    matrix: [gateway, workers, planner, orchestrator, memory]
│   └── deploy.yml
├── docker-compose.yml
├── docker-compose.override.yml
├── .env.example
├── Makefile
└── pytest.ini
```

---

## 2. Step-by-Step Build Order

### Step 0 — Initialize the root

Create first (infrastructure before application):
- `README.md`
- `.env.example`
- `docker-compose.yml`
- `docker-compose.override.yml`
- `Makefile`
- `pytest.ini`
- `.gitignore`
- `scripts/init-db.sh`

```bash
mkdir -p my_services
cd my_services
mkdir -p gateway workers planner orchestrator memory contracts shared
mkdir -p tests/{gateway,workers,contracts,planner,orchestrator,memory}
mkdir -p docs/{guidance,plan,lessons} .github/workflows
```

Why first: these files define orchestration, env contract, and development workflow before app code.

---

### Step 1 — Build the gateway service

**Creation order:**
```
gateway/app/config.py        → env settings (all other modules import this)
gateway/app/models.py        → EventEnvelope, OutboundMessage (shared contracts)
gateway/app/adapters/base.py → ChannelAdapter ABC
gateway/app/bus.py           → EventBus with dual queue (agent + planner)
gateway/app/api/outbound.py  → POST /outbound/send
gateway/app/api/ws.py        → WebSocket /ws/events
gateway/app/api/inbound.py   → includes adapter routers
gateway/app/adapters/telegram.py   → parse thread_id into metadata
gateway/app/adapters/discord.py    → _provision_agent_channels() at startup
gateway/app/adapters/wechat.py
gateway/app/adapters/feishu.py
gateway/app/router.py        → _PLANNER_COMMANDS set, routing rules
gateway/app/main.py          → create_app(), lifespan, start bus.run() + bus.run_planner()
gateway/Dockerfile
gateway/requirements.txt
```

**Key design decisions:**

The EventBus has two queues:
```python
# gateway/app/bus.py
_PLANNER_COMMANDS = {
    "plan", "goal", "finalize", "review-technical", "review-business",
    "teacher", "explain", "mvp", "launch", "api", "research",
}

class EventBus:
    def __init__(self):
        self._agent_queue: asyncio.Queue   # → workers
        self._planner_queue: asyncio.Queue # → planner

    async def publish(self, event: EventEnvelope):
        if _route_to_planner(event):
            await self._planner_queue.put(event)
        else:
            await self._agent_queue.put(event)
        # ... broadcast to WS subscribers ...

    async def run(self, agent_url: str): ...        # consumes _agent_queue
    async def run_planner(self, planner_url: str): ... # consumes _planner_queue
```

Telegram adapter parses `message_thread_id` into `metadata` so the planner can reply to the correct thread:
```python
# gateway/app/adapters/telegram.py
async def parse_inbound(self, request: Request) -> list[EventEnvelope]:
    body = await request.json()
    thread_id = body.get("message", {}).get("message_thread_id")
    metadata = {}
    if thread_id:
        metadata["thread_id"] = str(thread_id)
    return [EventEnvelope(..., metadata=metadata)]

async def send_message(self, channel_id: str, text: str, **kwargs) -> bool:
    thread_id = kwargs.pop("thread_id", None)
    payload = {"chat_id": channel_id, "text": text}
    if thread_id:
        payload["message_thread_id"] = int(thread_id)
    ...
```

---

### Step 2 — Build the workers service

Workers replaced the old `ai-agent` service. The key difference: it receives `TaskContracts` (not raw messages) and runs agents fire-and-forget.

**Creation order:**
```
workers/app/config.py
workers/app/memory/store.py         → conversation_turns, task_state, discord_agent_channels
workers/app/agents/base.py          → BaseAgent ABC with progress_callback
workers/app/agents/llm_builder.py
workers/app/agents/registry.py      → discovers agents/{division}/{name}/agent.py
workers/app/agents/{division}/{name}/agent.md
workers/app/agents/{division}/{name}/agent.py
workers/app/main.py                 → POST /task, /agents, /divisions, /health
workers/Dockerfile
workers/requirements.txt
```

**Division-based registry discovery:**
```python
# workers/app/agents/registry.py
def _iter_agent_specs(agents_dir: Path):
    for child in agents_dir.iterdir():
        if not child.is_dir():
            continue
        if (child / "agent.py").exists():
            # flat agent: agents/name/agent.py
            yield child, "default", child.name
        else:
            # division: agents/division/name/agent.py
            for grandchild in child.iterdir():
                if grandchild.is_dir() and (grandchild / "agent.py").exists():
                    yield grandchild, child.name, grandchild.name
```

**BaseAgent with progress_callback:**
```python
# workers/app/agents/base.py
class BaseAgent(ABC):
    name: str
    division: str = "default"
    description: str
    capabilities: list[str] = []
    supported_contracts: list[str] = []

    @abstractmethod
    async def run(
        self,
        message: str,
        session_id: str,
        history: list[dict],
        db: AsyncSession,
        progress_callback: Callable[[str], Awaitable[None]] | None = None,
    ) -> str: ...
```

**Fire-and-forget task dispatch:**
```python
# workers/app/main.py
@app.post("/task")
async def receive_task(payload: TaskContract) -> dict:
    task_id = payload.task_id or str(uuid.uuid4())
    asyncio.create_task(_run_task(task_id, payload))  # fire-and-forget
    return {"ok": True, "task_id": task_id, "status": "accepted"}
```

---

### Step 3 — Build the contracts library

**Creation order:**
```
contracts/base_contract.json
contracts/engineering/feature_task.json
contracts/engineering/bug_fix.json
contracts/engineering/code_review.json
contracts/sales/outreach.json
contracts/sales/proposal.json
shared/contracts.py              → PlanContract, GlobalContract, TaskContract, TaskResult
```

**Shared Pydantic contract hierarchy:**
```python
# shared/contracts.py
class PlanContract(BaseModel):   # planner → orchestrator
    plan_id: str
    title: str
    goal: str
    divisions: list[str]
    steps: list[str]
    acceptance_criteria: list[str] = []
    reply_source: str = ""
    reply_channel_id: str = ""
    reply_thread_id: str = ""

class TaskContract(BaseModel):   # orchestrator → workers
    task_id: str
    plan_id: str = ""
    contract_type: str           # "engineering.feature_task"
    agent_key: str               # "engineering/coder"
    task_description: str
    acceptance_criteria: list[str] = []
    required_capabilities: list[str] = []
    reply_source: str = ""
    reply_channel_id: str = ""
    reply_thread_id: str = ""

class TaskResult(BaseModel):     # workers → orchestrator
    task_id: str
    plan_id: str = ""
    agent_key: str
    status: TaskStatus
    output: str
    error: str | None = None
```

---

### Step 4 — Build the planner service

**Creation order:**
```
planner/app/config.py            → database_url, gateway_url, orchestrator_url
planner/app/store.py             → planning_sessions, planning_turns, plan_snapshots
planner/app/agents/llm.py        → build_planner_llm(fast=False)
planner/app/agents/planner_agent.py  → respond(), generate_plan()
planner/app/agents/reviewer.py   → TechnicalReviewer, BusinessReviewer
planner/app/agents/teacher.py    → TeacherAgent
planner/app/shortcuts/templates.py   → _SHORTCUTS dict, get_shortcut(), list_shortcuts()
planner/app/session.py           → PlannerSession state machine
planner/app/main.py              → POST /events, GET /shortcuts, GET /commands
planner/Dockerfile
planner/requirements.txt
```

**Planning state machine:**
```
COLLECTING_GOAL → DISCUSSING → FINALIZING → COMPLETE | CANCELLED
```

**Session handler routing:**
```python
# planner/app/session.py
async def handle_event(self, db, source, channel_id, user_id, text, ...):
    session = await get_active_session(db, user_session_id)

    # Callback (inline button click)
    if event_type == "callback":
        return await self._handle_callback(db, session, text, ...)

    # Shortcut commands (/mvp, /launch, etc.)
    if text.startswith("/") and cmd in _SHORTCUT_TRIGGERS:
        return await self._handle_shortcut(db, session, cmd, ...)

    # Control commands
    if text == "/finalize": return await self._handle_finalize(...)
    if text == "/cancel":   return await self._handle_cancel(...)

    # Free-form message → planner agent
    return await self._handle_message(db, session, text, ...)
```

**Approval buttons format:**
```python
# planner/app/session.py
def _approval_keyboard(session_id: str) -> dict:
    return {"inline_keyboard": [[
        {"text": "✅ Approve & Execute", "callback_data": f"plan:{session_id}:approve"},
        {"text": "✏️ Revise",            "callback_data": f"plan:{session_id}:reject"},
    ]]}
```

When Approve is clicked:
1. Session status → `COMPLETE`
2. POST `PlanContract` to orchestrator `/plan/execute`
3. Gateway sends reply with execution started message

---

### Step 5 — Build the orchestrator service

**Creation order:**
```
orchestrator/app/config.py       → database_url, gateway_url, workers_url
orchestrator/app/store.py        → orchestrator_global_contracts, orchestrator_task_results
orchestrator/app/validator.py    → ContractValidator (already existed for contracts/)
orchestrator/app/main.py         → POST /plan/execute, POST /task/result, GET /plan/{id}/status
orchestrator/Dockerfile
orchestrator/requirements.txt
```

**Plan decomposition:**
```python
# orchestrator/app/main.py
def _decompose_to_tasks(request: PlanExecuteRequest) -> list[dict]:
    tasks = []
    for division in request.divisions:
        contract_type = f"{division}.feature_task"
        tasks.append({
            "task_id": str(uuid.uuid4()),
            "plan_id": request.plan_id,
            "contract_type": contract_type,
            "agent_key": division,      # workers resolves by division
            "task_description": f"{request.goal}\n\nSteps:\n" + ...,
            "acceptance_criteria": request.acceptance_criteria,
            "reply_source": request.reply_source,
            "reply_channel_id": request.reply_channel_id,
            "reply_thread_id": request.reply_thread_id,
        })
    return tasks
```

**Result aggregation:**

When `POST /task/result` is received from a worker:
1. Save the result to `orchestrator_task_results`
2. Check if all expected division tasks have completed
3. If yes: update `GlobalContract` status → send summary to Telegram

---

### Step 6 — Build the memory service

The Memory service (inspired by agency-agents multi-tag architecture) provides three tiers:

| Tier | Table | Access pattern |
|------|-------|----------------|
| `working` | `working_memory` | Upsert by `(task_id, key)` — mutable during task |
| `knowledge` | `memory_records` (tier=knowledge) | Write once, query by agent/tags |
| `vector` | `trajectories` + `memory_records` | Full-text keyword search (pgvector upgrade path) |

**Creation order:**
```
memory/app/config.py
memory/app/models.py             → MemoryRecord, MemoryQuery, MemoryTier, KnowledgeNode
memory/app/backends/base.py      → MemoryBackend ABC
memory/app/backends/stub.py      → StubMemoryBackend (no-op, logs everything)
memory/app/backends/postgres_json.py → Full three-tier backend
memory/app/main.py               → POST /memory/store, POST /memory/retrieve, DELETE ...
memory/Dockerfile
memory/requirements.txt
```

**Tag-based retrieval** (from agency-agents pattern):
```python
# Tags follow "key:value" convention
record = MemoryRecord(
    agent_id="engineering/backend",
    task_id="task-123",
    tier=MemoryTier.vector,
    content="Built JWT auth API with refresh token rotation",
    tags=[
        "project:my-saas",              # scope to a project
        "from:engineering/backend",     # who produced this
        "to:engineering/frontend",      # intended recipient
        "type:trajectory",              # artifact classification
    ],
)

# Retrieve: AND semantics — all specified tags must match
query = MemoryQuery(
    query_text="authentication",
    tags=["project:my-saas", "type:trajectory"],
    top_k=5,
)
```

**Retrieval integration at task boundaries:**
```
1. TaskContract arrives at POST /task
   ↓ POST /memory/retrieve  tier=vector, query=task_description
     → inject top-5 similar past trajectories into agent context
   ↓ POST /memory/retrieve  tier=knowledge, tags=["project:X"]
     → inject known entities/decisions for this division

2. Agent runs → writes tool calls to working memory
   ↓ POST /memory/store  tier=working, key="tool_calls"

3. Task completes
   ↓ POST /memory/store  tier=vector, type=trajectory
   ↓ DELETE /memory/task/{task_id}  (clean up working memory)
```

**Swapping backends — one line:**
```python
# memory/app/main.py
backend: MemoryBackend = PostgresJsonBackend(database_url=settings.database_url)
# Later: backend = PgVectorBackend(database_url=..., embedder=build_embedder(config))
```

---

### Step 7 — Wire docker-compose

```yaml
# docker-compose.yml
services:
  postgres:   ...
  tailscale:  ...
  nocodb:     ports: ["8005:8080"]
  gateway:    ...  AGENT_URL: http://workers:8001, PLANNER_URL: http://planner:8002
  workers:    ...  GATEWAY_URL: http://gateway:8000
  planner:    ...  GATEWAY_URL: http://gateway:8000, ORCHESTRATOR_URL: http://orchestrator:8003
  orchestrator: ... GATEWAY_URL: http://gateway:8000, WORKERS_URL: http://workers:8001
  memory:     ...  DATABASE_URL: postgresql+asyncpg://...
```

**Local dev overrides** (`docker-compose.override.yml`):
```yaml
services:
  gateway:      { build: { context: ./gateway }, ports: ["8000:8000"] }
  workers:      { build: { context: ./workers }, ports: ["8001:8001"] }
  planner:      { build: { context: ./planner }, ports: ["8002:8002"] }
  orchestrator: { build: { context: ./orchestrator }, ports: ["8003:8003"] }
  memory:       { build: { context: ./memory }, ports: ["8004:8004"] }
  nocodb:       { ports: ["8005:8080"] }
  postgres:     { ports: ["5432:5432"] }
  tailscale:    { profiles: [production] }  # disabled locally
```

---

### Step 8 — Add CI/CD

**`.github/workflows/build-and-push.yml`**:
```yaml
strategy:
  matrix:
    service: [gateway, workers, planner, orchestrator, memory]
steps:
  - uses: docker/build-push-action@v6
    with:
      context: ./${{ matrix.service }}
      push: true
      tags: ${{ steps.meta.outputs.tags }}
```

**`Makefile`**:
```makefile
test: test-gateway test-workers test-contracts test-planner test-orchestrator test-memory

test-gateway:     PYTHONPATH=gateway     pytest tests/gateway/ -v
test-workers:     PYTHONPATH=workers     pytest tests/workers/ -v
test-contracts:                          pytest tests/contracts/ -v
test-planner:     PYTHONPATH=planner     pytest tests/planner/ -v
test-orchestrator:PYTHONPATH=orchestrator pytest tests/orchestrator/ -v
test-memory:      PYTHONPATH=memory      pytest tests/memory/ -v
```

---

### Step 9 — Add tests

One test subdirectory per service. All tests use SQLite in-memory for speed (no PostgreSQL needed).

**Fixture pattern for DB tests:**
```python
# tests/{service}/conftest.py
import os
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()
```

**Fixture pattern for FastAPI endpoint tests:**
```python
@pytest.fixture
def async_client(test_engine):
    import app.main as main_mod
    test_session = async_sessionmaker(test_engine, expire_on_commit=False)
    with patch.object(main_mod, "SessionLocal", test_session):
        with patch("app.main.init_db", new=AsyncMock()):
            yield AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
```

**Test counts (all passing):**

| Service | Tests |
|---------|-------|
| gateway | 20 |
| workers | 46 |
| contracts | 23 |
| planner | 30 |
| orchestrator | 28 |
| memory | 30 |
| **Total** | **177** |

---

## 3. Key Contracts Between Services

### Gateway → Planner / Workers

`EventEnvelope` (defined in `gateway/app/models.py`):
```python
{
  "id": "uuid",
  "source": "telegram",
  "event_type": "message",          # or "callback" for inline buttons
  "channel_id": "12345",
  "user_id": "67890",
  "user_display_name": "alice",
  "text": "/finalize",
  "metadata": {"thread_id": "42"}   # Telegram forum topic thread
}
```

### Planner → Orchestrator

`POST /plan/execute`:
```json
{
  "plan_id": "uuid",
  "title": "Build MVP",
  "goal": "Build a minimum viable product for a SaaS",
  "divisions": ["engineering", "sales"],
  "steps": ["Set up DB schema", "Build API", "Build UI", "Launch"],
  "acceptance_criteria": ["API latency < 200ms"],
  "reply_source": "telegram",
  "reply_channel_id": "-1001234567890",
  "reply_thread_id": "42"
}
```

### Orchestrator → Workers

`POST /task`:
```json
{
  "task_id": "uuid",
  "plan_id": "uuid",
  "contract_type": "engineering.feature_task",
  "agent_key": "engineering",
  "task_description": "Build a minimum viable product...\n\nSteps:\n- Set up DB...",
  "acceptance_criteria": ["API latency < 200ms"],
  "reply_source": "telegram",
  "reply_channel_id": "-1001234567890",
  "reply_thread_id": "42"
}
```

### Workers → Orchestrator

`POST /task/result`:
```json
{
  "task_id": "uuid",
  "global_id": "uuid",
  "agent_key": "engineering/coder",
  "status": "complete",
  "output": "Feature shipped. PR #42 merged. Tests passing."
}
```

### Any service → Memory

`POST /memory/store`:
```json
{
  "agent_id": "engineering/backend",
  "task_id": "task-123",
  "tier": "vector",
  "content": "Built JWT auth API with refresh tokens",
  "tags": ["project:my-saas", "from:engineering/backend", "type:trajectory"]
}
```

`POST /memory/retrieve`:
```json
{
  "query_text": "authentication system",
  "tags": ["project:my-saas"],
  "top_k": 5
}
```

---

## 4. Adding a New Agent (Zero Config)

Create `workers/app/agents/{division}/{name}/`:

```python
# workers/app/agents/engineering/infra/agent.py
from ...base import BaseAgent

class Agent(BaseAgent):
    name = "infra"
    division = "engineering"
    display_name = "Infrastructure Agent"
    description = "Provisions cloud infrastructure, writes Terraform/Helm/Kubernetes manifests."
    capabilities = ["terraform", "kubernetes", "aws"]
    supported_contracts = ["engineering.feature_task"]

    async def run(self, message, session_id, history, db, progress_callback=None):
        if progress_callback:
            await progress_callback("Analyzing infrastructure requirements...")
        # ... LLM call ...
        return reply
```

On next restart:
- Registry discovers `engineering/infra` automatically
- `GET /agents` returns it
- Discord provisioner creates `#infra` channel under "AI Agents" category
- Messages in `#infra` route to this agent
- Contracts with `division: engineering` can be dispatched to it

No changes to registry.py, main.py, docker-compose.yml, or any other file.

---

## 5. Upgrade Path: Adding pgvector to Memory

When full-text search becomes insufficient (semantic similarity needed):

1. Add pgvector extension to PostgreSQL:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ALTER TABLE trajectories ADD COLUMN embedding VECTOR(768);
   CREATE INDEX ON trajectories USING ivfflat (embedding vector_cosine_ops);
   ```

2. Implement `PgVectorBackend(MemoryBackend)` with cosine similarity retrieval

3. Swap one line in `memory/app/main.py`:
   ```python
   # Before:
   backend: MemoryBackend = PostgresJsonBackend(database_url=settings.database_url)
   # After:
   backend: MemoryBackend = PgVectorBackend(database_url=settings.database_url,
                                             embedder=build_embedder(config))
   ```

All callers (`POST /memory/store`, `POST /memory/retrieve`) work identically — no caller code changes needed.

---

## 6. Troubleshooting Build Order Issues

**Import error on startup** → a module is being imported before its dependency is defined. Fix: check the creation order in Step 2.

**`AttributeError: 'SQLiteTypeCompiler' has no attribute 'visit_JSONB'`** → using PostgreSQL-specific `JSONB` type in tests that use SQLite. Fix: use `JSON` from `sqlalchemy` instead of `JSONB` from `sqlalchemy.dialects.postgresql`.

**`NameError: name 'X' is not defined` in main.py** → forgot to add `X` to the import block. Fix: check all symbols imported from store.py.

**Tests hang / timeout** → an `asyncio.create_task()` call inside an endpoint is spawning a background task that tries to make HTTP requests. Wrap in `respx.mock` in the test to intercept them.

**`no such table: X` in tests** → test fixture calls the FastAPI app but `init_db()` was not mocked. Fix: `patch("app.main.init_db", new=AsyncMock())` in the async_client fixture.
