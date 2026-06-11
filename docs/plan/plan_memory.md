# Memory System Design

Decisions locked in for Phase 6. Alternatives kept as reference in case of migration.

---

## Tier 1: Working Memory (Per-Task Context)

**Purpose**: Give the agent running a specific task access to everything relevant to that task —
the contract, prior tool calls, intermediate outputs, and relevant retrieved memories — within
a single coherent context window.

### ✅ Decision: Option B — PostgreSQL working memory

- `working_memory(task_id, key, value_json, updated_at)` table
- Agent writes intermediate state as it runs (tool calls, partial results, progress notes)
- On task resume after restart: reload from DB by `task_id`
- Observable from NocoDB without any extra tooling
- **Pros**: Durable, observable, resumable, no extra infra
- **Cons**: DB writes on every tool call — mitigate with batching (write every N calls or on `await` boundary)

**Schema**:
```sql
working_memory (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id     VARCHAR NOT NULL,
  key         VARCHAR NOT NULL,        -- e.g. "tool_calls", "partial_output", "context"
  value_json  JSONB NOT NULL,
  updated_at  TIMESTAMPTZ DEFAULT now(),
  UNIQUE (task_id, key)               -- upsert by (task_id, key)
)
```

**Lifecycle**: created when task starts → updated as agent runs → archived (status=`complete`) when task finishes → deleted after retention period (configurable, default 7 days).

<details>
<summary>Alternatives (for future reference)</summary>

**Option A: In-memory dict** — zero infra, zero latency, but lost on restart. Good for local dev/testing only.

**Option C: Redis hash** — fast reads/writes, natural TTL cleanup, but adds Redis dependency. Consider if write latency from PostgreSQL becomes a bottleneck at scale.

</details>

---

## Tier 2: Knowledge Graph (Per-Agent / Per-Division Persistent State)

**Purpose**: Store relationships between entities across tasks — what concepts an agent has encountered,
decisions made, lessons learned, dependencies between components. Allows an agent to reason about
"I've built an auth system for this project before; here's what the schema looked like."

### ✅ Decision: Option A — PostgreSQL graph tables

Two tables: `kg_nodes` and `kg_edges`.

**Schema**:
```sql
kg_nodes (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id        VARCHAR NOT NULL,     -- e.g. "engineering/backend"
  division        VARCHAR,
  label           VARCHAR NOT NULL,     -- e.g. "Component", "Decision", "Lesson"
  name            VARCHAR NOT NULL,     -- e.g. "auth_system", "postgres_schema_v2"
  properties_json JSONB DEFAULT '{}',
  created_at      TIMESTAMPTZ DEFAULT now()
)

kg_edges (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  from_node   UUID REFERENCES kg_nodes(id) ON DELETE CASCADE,
  to_node     UUID REFERENCES kg_nodes(id) ON DELETE CASCADE,
  relation    VARCHAR NOT NULL,         -- e.g. "DEPENDS_ON", "SUPERSEDES", "LEARNED_FROM"
  weight      FLOAT DEFAULT 1.0,
  created_at  TIMESTAMPTZ DEFAULT now()
)
```

- Query: `SELECT * FROM kg_nodes n JOIN kg_edges e ON n.id = e.from_node WHERE n.name = 'auth_system'`
- Traversal depth is typically 1–2 hops for agent use cases — SQL handles this fine
- Browsable and editable via NocoDB

<details>
<summary>Alternatives (for future reference)</summary>

**Option B: Neo4j** — Cypher queries, native graph algorithms. Migrate here if traversal depth regularly exceeds 3 hops or you need graph-specific algorithms (community detection, shortest path). Adds a Docker service.

**Option C: NetworkX in-process** — Python-native, no extra infra, but entire graph in memory. Suitable only if graph stays small (<10K nodes).

</details>

---

## Tier 3: Vector Retrieval (Global Trajectory Store)

**Purpose**: Given a new task description, retrieve the most similar successful past trajectories,
code snippets, or lessons learned. Enables agents to learn from past runs.

### ✅ Decision: Option D — PostgreSQL JSON + full-text search (starting point)

- Store trajectories as JSONB in PostgreSQL; retrieval via `tsvector` full-text search
- No embedding calls needed for Phase 6 — keyword matching is sufficient to validate the interface
- Upgrade path: add `pgvector` extension later without changing any caller code (only swaps the backend class)

**Schema**:
```sql
trajectories (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  task_id         VARCHAR NOT NULL,
  agent_id        VARCHAR NOT NULL,
  division        VARCHAR,
  description     TEXT NOT NULL,        -- task description (used for search)
  content_json    JSONB NOT NULL,        -- full trajectory: input, tool_calls, output
  search_vector   TSVECTOR              -- generated from description, auto-updated via trigger
                  GENERATED ALWAYS AS (to_tsvector('english', description)) STORED,
  created_at      TIMESTAMPTZ DEFAULT now()
)

CREATE INDEX ON trajectories USING GIN(search_vector);
```

**Query**: `SELECT * FROM trajectories WHERE search_vector @@ plainto_tsquery('english', $query) ORDER BY ts_rank(search_vector, ...) DESC LIMIT 5`

**Upgrade to pgvector** (when keyword search is no longer sufficient):
1. `CREATE EXTENSION IF NOT EXISTS vector;`
2. `ALTER TABLE trajectories ADD COLUMN embedding VECTOR(768);`
3. Swap `PostgresJsonBackend` → `PgVectorBackend` in `memory/app/main.py` — one line
4. Back-fill embeddings for existing rows

<details>
<summary>Alternatives (for future reference)</summary>

**Option A: pgvector** — semantic search, same PostgreSQL instance, ~1-day migration from Option D. First upgrade target.

**Option B: Chroma** — dedicated vector DB Docker service, purpose-built for embeddings. Consider if pgvector query latency exceeds 100ms at scale.

**Option C: Qdrant** — production-grade, payload filtering + vector search combined. Consider at >500K vectors.

</details>

---

## Embedding Model Config

Default: **Google `text-embedding-004`** (768-dim, good quality, reuses existing `GOOGLE_API_KEY`).

Configurable via environment variables so the model can be swapped without code changes:

```
# memory/.env (or added to root .env)

# Embedding provider: google | openai | local
MEMORY_EMBEDDING_PROVIDER=google

# Model name — must match the chosen provider
MEMORY_EMBEDDING_MODEL=text-embedding-004

# Local only: path to sentence-transformers model (used when PROVIDER=local)
# MEMORY_EMBEDDING_LOCAL_MODEL=sentence-transformers/all-MiniLM-L6-v2
```

**Supported provider/model combinations**:

| `MEMORY_EMBEDDING_PROVIDER` | `MEMORY_EMBEDDING_MODEL` | Dim | Notes |
|-----------------------------|--------------------------|-----|-------|
| `google` *(default)* | `text-embedding-004` | 768 | Reuses `GOOGLE_API_KEY` |
| `openai` | `text-embedding-3-small` | 1536 | Reuses `OPENAI_API_KEY` |
| `openai` | `text-embedding-3-large` | 3072 | Higher quality, higher cost |
| `local` | `sentence-transformers/all-MiniLM-L6-v2` | 384 | Free, runs in-process |
| `local` | `nomic-embed-text` | 768 | Better local option (via Ollama) |

**Embedder factory** (`memory/app/embedder.py`):

```python
class EmbedderConfig(BaseSettings):
    memory_embedding_provider: str = "google"
    memory_embedding_model: str = "text-embedding-004"
    memory_embedding_local_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    google_api_key: str = ""
    openai_api_key: str = ""

class EmbedderBase(ABC):
    @abstractmethod
    async def embed(self, text: str) -> list[float]: ...

    @abstractmethod
    def dimension(self) -> int: ...

def build_embedder(config: EmbedderConfig) -> EmbedderBase:
    """Factory — select embedder from config. No code change needed to switch."""
    if config.memory_embedding_provider == "google":
        return GoogleEmbedder(config.google_api_key, config.memory_embedding_model)
    elif config.memory_embedding_provider == "openai":
        return OpenAIEmbedder(config.openai_api_key, config.memory_embedding_model)
    elif config.memory_embedding_provider == "local":
        return LocalEmbedder(config.memory_embedding_local_model)
    else:
        raise ValueError(f"Unknown embedding provider: {config.memory_embedding_provider}")
```

> **Note**: For Phase 6 starting with Option D (no vector search), the embedder is not called yet. It is wired up and validated at startup (health check) so that switching to pgvector in the upgrade step is a one-line backend swap with no config changes needed.

---

## Memory Service Contract (ABC + Pydantic)

The memory system is a **separate Docker service** (port 8004). All other services call it over HTTP. To make the backend swappable (PostgreSQL today, vector DB tomorrow), the service exposes a fixed REST API and the Python client is defined as an ABC — any backend must implement it.

### Pydantic Data Models (`memory/app/models.py`)

```python
from pydantic import BaseModel, Field
from typing import Any, Literal
from datetime import datetime

class MemoryRecord(BaseModel):
    """A single unit of memory being stored."""
    record_id: str                          # UUID, assigned by service
    agent_id: str                           # e.g. "engineering/backend"
    task_id: str | None = None              # linked task, if any
    tier: Literal["working", "knowledge", "vector"]
    content: str                            # plain text or JSON-serialised
    metadata: dict[str, Any] = {}           # arbitrary tags (division, contract_id, etc.)
    created_at: datetime = Field(default_factory=datetime.utcnow)

class MemoryQuery(BaseModel):
    """Query sent to the retrieval endpoint."""
    query_text: str                         # natural-language or task description
    agent_id: str | None = None             # scope to a specific agent (optional)
    tier: Literal["working", "knowledge", "vector"] | None = None
    top_k: int = 5                          # number of results to return
    filters: dict[str, Any] = {}            # extra metadata filters

class MemoryResult(BaseModel):
    """One retrieved memory record with a relevance score."""
    record: MemoryRecord
    score: float                            # 0.0–1.0, higher = more relevant

class MemoryRetrieveResponse(BaseModel):
    results: list[MemoryResult]
    query_text: str
    total_found: int

class MemoryStoreResponse(BaseModel):
    record_id: str
    ok: bool
```

### REST API Endpoints (`memory/app/main.py`)

| Method | Path | Body | Returns | Description |
|--------|------|------|---------|-------------|
| `POST` | `/memory/store` | `MemoryRecord` | `MemoryStoreResponse` | Store a new memory |
| `POST` | `/memory/retrieve` | `MemoryQuery` | `MemoryRetrieveResponse` | Retrieve top-k relevant memories |
| `DELETE` | `/memory/{record_id}` | — | `{"ok": true}` | Delete a specific record |
| `DELETE` | `/memory/task/{task_id}` | — | `{"ok": true, "deleted": N}` | Delete all working memory for a task |
| `GET` | `/memory/health` | — | `{"status": "ok", "backend": "...", "embedder": "..."}` | Health + backend + embedder info |

### Python ABC for Backend (`memory/app/backends/base.py`)

```python
from abc import ABC, abstractmethod
from app.models import MemoryRecord, MemoryQuery, MemoryRetrieveResponse

class MemoryBackend(ABC):
    """
    Any storage backend must implement this interface.
    Swap backends by changing the concrete class in memory/app/main.py.
    """

    @abstractmethod
    async def store(self, record: MemoryRecord) -> str:
        """Persist a memory record. Returns the assigned record_id."""
        ...

    @abstractmethod
    async def retrieve(self, query: MemoryQuery) -> MemoryRetrieveResponse:
        """Retrieve top-k relevant records matching the query."""
        ...

    @abstractmethod
    async def delete(self, record_id: str) -> bool:
        """Delete a record by ID. Returns True if deleted, False if not found."""
        ...

    @abstractmethod
    async def delete_by_task(self, task_id: str) -> int:
        """Delete all records for a given task_id. Returns count deleted."""
        ...

    @abstractmethod
    async def health(self) -> dict:
        """Return backend health info, e.g. {"backend": "postgres_json", "status": "ok"}."""
        ...
```

### Concrete Backend Stub (`memory/app/backends/stub.py`)

No-op — logs every call, stores nothing. Used in early wiring before `PostgresJsonBackend` is ready.

```python
class StubMemoryBackend(MemoryBackend):
    async def store(self, record: MemoryRecord) -> str:
        logger.info("[StubMemory] store: %s", record.record_id)
        return record.record_id

    async def retrieve(self, query: MemoryQuery) -> MemoryRetrieveResponse:
        logger.info("[StubMemory] retrieve: %s", query.query_text)
        return MemoryRetrieveResponse(results=[], query_text=query.query_text, total_found=0)

    async def delete(self, record_id: str) -> bool:
        return False

    async def delete_by_task(self, task_id: str) -> int:
        return 0

    async def health(self) -> dict:
        return {"backend": "stub", "status": "ok"}
```

### Type-checking contract compliance

1. **ABC** — `@abstractmethod` raises `TypeError` at instantiation if any method is missing (dev time)
2. **Pydantic** — enforces field types at the HTTP boundary (runtime)

To swap backends, only one line changes in `memory/app/main.py`:
```python
backend: MemoryBackend = PostgresJsonBackend(database_url=settings.database_url)
# later: backend: MemoryBackend = PgVectorBackend(database_url=settings.database_url, embedder=embedder)
```

---

## Retrieval Integration Points

```
1. TaskContract arrives at POST /task (worker service)
   ↓
2. [Tier 3] POST /memory/retrieve  query=task_description, tier="vector"
   → top-5 similar past trajectories injected into agent context
   ↓
3. [Tier 2] POST /memory/retrieve  query=key_entities, tier="knowledge"
   → known entities/decisions for this agent/division
   ↓
4. [Tier 1] POST /memory/store  tier="working", key="context"
   → working memory created with retrieved context pre-populated
   ↓
5. Agent runs; writes tool calls + partial output to working memory
   ↓
6. Task completes
   ↓
7. [Tier 2] POST /memory/store  tier="knowledge"  → new entities/relationships
8. [Tier 3] POST /memory/store  tier="vector"     → full trajectory stored
9. DELETE /memory/task/{task_id}                  → working memory archived
```

---

## Phase 6 Implementation Order

1. Define Pydantic models (`memory/app/models.py`) and embedder config (`memory/app/embedder.py`)
2. Implement `MemoryBackend` ABC (`memory/app/backends/base.py`) and `StubMemoryBackend`
3. Wire REST endpoints in `memory/app/main.py` — all calls go to `StubMemoryBackend`
4. Integrate worker service: call `POST /memory/store` and `POST /memory/retrieve` at task boundaries
5. Implement `PostgresJsonBackend` (**Tier 3 Option D** — full-text search) + `PostgresWorkingMemoryBackend` (**Tier 1 Option B**) + PostgreSQL graph tables (**Tier 2 Option A**)
6. Swap stub → real backends — validate via NocoDB that data flows into the three table groups
7. Wire embedder factory; validate `GET /memory/health` returns correct provider/model
8. When keyword search proves insufficient: add `pgvector`, implement `PgVectorBackend`, swap one line
