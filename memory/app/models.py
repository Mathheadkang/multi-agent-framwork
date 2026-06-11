"""Memory service Pydantic models.

Three memory tiers:
  working   — per-task ephemeral state (tool calls, partial output, context notes)
  knowledge — per-agent/division persistent facts (knowledge graph nodes)
  vector    — global trajectory store (full-text search; pgvector upgrade path)

Tags follow the convention: "key:value"
  Common tag keys:
    project:  — e.g. "project:my-saas"   → scope retrieval to a project
    from:     — e.g. "from:engineering/backend"  → who produced this
    to:       — e.g. "to:engineering/frontend"   → intended recipient
    type:     — e.g. "type:api-spec"     → artifact classification
    division: — e.g. "division:engineering"
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import json
from typing import Any
import uuid

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class MemoryTier(str, Enum):
    working = "working"
    knowledge = "knowledge"
    vector = "vector"


class MemoryRecord(BaseModel):
    """A single unit of memory being stored or retrieved.

    Tags enable multi-dimensional filtering:
        record = MemoryRecord(
            agent_id="engineering/backend",
            task_id="task-123",
            tier=MemoryTier.vector,
            content="Built auth API with JWT tokens and refresh logic...",
            tags=["project:my-saas", "from:engineering/backend", "type:trajectory",
                  "to:engineering/frontend"],
        )
    """
    record_id: str = Field(default_factory=_uuid)
    agent_id: str                               # e.g. "engineering/backend"
    task_id: str | None = None                  # linked task, if any
    tier: MemoryTier
    content: str                                # plain text or JSON-serialised
    tags: list[str] = []                        # ["project:x", "from:y", "to:z", "type:w"]
    metadata: dict[str, Any] = {}
    created_at: datetime = Field(default_factory=_now)


class MemoryQuery(BaseModel):
    """Query parameters for retrieval.

    tag_filter: all specified tags must be present on a matching record.
    """
    query_text: str = ""                        # used for full-text / keyword search
    agent_id: str | None = None                 # scope to a specific agent
    task_id: str | None = None                  # scope to a specific task (working memory)
    tier: MemoryTier | None = None              # filter to one tier
    tags: list[str] = []                        # all tags must match (AND filter)
    top_k: int = 5
    filters: dict[str, Any] = {}               # extra key→value metadata filters


class MemoryResult(BaseModel):
    """One retrieved memory record with a relevance score (0.0–1.0)."""
    record: MemoryRecord
    score: float = 1.0


class MemoryRetrieveResponse(BaseModel):
    results: list[MemoryResult]
    query_text: str
    total_found: int


class MemoryStoreResponse(BaseModel):
    record_id: str
    ok: bool


# ── Knowledge graph models (convenience wrappers) ─────────────────────────────

class KnowledgeNode(BaseModel):
    """A named entity in an agent's knowledge graph.

    Stored as a MemoryRecord with tier=knowledge and a synthetic content string.
    """
    node_id: str = Field(default_factory=_uuid)
    agent_id: str
    division: str = ""
    label: str                       # e.g. "Component", "Decision", "Lesson"
    name: str                        # e.g. "auth_system", "postgres_schema_v2"
    properties: dict[str, Any] = {}
    tags: list[str] = []

    def to_record(self) -> MemoryRecord:
        return MemoryRecord(
            record_id=self.node_id,
            agent_id=self.agent_id,
            tier=MemoryTier.knowledge,
            content=f"{self.label}: {self.name}\n{json.dumps(self.properties)}",
            tags=self.tags + [f"label:{self.label}", f"division:{self.division}"],
            metadata={"node_id": self.node_id, "label": self.label, "name": self.name,
                      "properties": self.properties, "division": self.division},
        )
