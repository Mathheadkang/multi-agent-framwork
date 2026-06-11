"""PostgresJsonBackend — three-tier memory storage on a single PostgreSQL database.

Tier 1 (working):   working_memory table — per-task mutable state, upsert by (task_id, key)
Tier 2 (knowledge): memory_records with tier="knowledge" — knowledge graph nodes + edges
Tier 3 (vector):    trajectories table with full-text tsvector search

All records are also stored in memory_records for unified retrieval; the tier-specific tables
provide optimised access patterns (e.g. upsert for working memory, FTS for trajectories).

Upgrade path to pgvector: swap _full_text_search() for an embedding-based cosine search
without touching any other code.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from sqlalchemy import Column, DateTime, Index, String, Text, func, select, text
from sqlalchemy import JSON, Integer
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase

from .base import MemoryBackend
from ..models import MemoryQuery, MemoryRecord, MemoryResult, MemoryRetrieveResponse, MemoryTier

logger = logging.getLogger(__name__)


# ── ORM models ────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class MemoryRecordRow(Base):
    """Unified record store — all three tiers land here."""
    __tablename__ = "memory_records"

    record_id: Any = Column(String, primary_key=True)
    agent_id: Any = Column(String, nullable=False, index=True)
    task_id: Any = Column(String, nullable=True, index=True)
    tier: Any = Column(String, nullable=False, index=True)
    content: Any = Column(Text, nullable=False)
    tags: Any = Column(JSON, nullable=False, default=list)         # list[str]
    metadata_: Any = Column("metadata", JSON, nullable=False, default=dict)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


class WorkingMemoryRow(Base):
    """Tier 1 — mutable per-task state. Upsert by (task_id, key)."""
    __tablename__ = "working_memory"

    id: Any = Column(String, primary_key=True)
    task_id: Any = Column(String, nullable=False, index=True)
    key: Any = Column(String, nullable=False)     # e.g. "tool_calls", "partial_output"
    value_json: Any = Column(JSON, nullable=False)
    updated_at: Any = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TrajectoryRow(Base):
    """Tier 3 — one trajectory per completed task, full-text searchable."""
    __tablename__ = "trajectories"

    id: Any = Column(String, primary_key=True)
    task_id: Any = Column(String, nullable=False, index=True)
    agent_id: Any = Column(String, nullable=False)
    division: Any = Column(String, nullable=True)
    description: Any = Column(Text, nullable=False)          # used for keyword search
    content_json: Any = Column(JSON, nullable=False)         # full trajectory blob
    tags: Any = Column(JSON, nullable=False, default=list)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


async def _init_tables(engine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Memory service database tables initialised")


# ── Backend implementation ────────────────────────────────────────────────────

class PostgresJsonBackend(MemoryBackend):
    """Full three-tier memory backend backed by PostgreSQL.

    - Tier 1 (working): upsert into working_memory by (task_id, key)
    - Tier 2 (knowledge): stored in memory_records with tier="knowledge"
    - Tier 3 (vector): stored in memory_records + trajectories; retrieved via
      full-text keyword search (upgrade to pgvector without changing callers)
    """

    def __init__(self, database_url: str) -> None:
        self._engine = create_async_engine(database_url, echo=False, pool_pre_ping=True)
        self._session = async_sessionmaker(self._engine, expire_on_commit=False)

    async def init(self) -> None:
        await _init_tables(self._engine)

    async def dispose(self) -> None:
        await self._engine.dispose()

    # ── store ──────────────────────────────────────────────────────────────────

    async def store(self, record: MemoryRecord) -> str:
        async with self._session() as db:
            # Always write to unified store
            await self._upsert_record(db, record)

            # Also write to tier-specific table
            if record.tier == MemoryTier.working and record.task_id:
                await self._store_working(db, record)
            elif record.tier == MemoryTier.vector:
                await self._store_trajectory(db, record)

            await db.commit()

        logger.debug(
            "Stored memory tier=%s agent=%s record_id=%s tags=%s",
            record.tier, record.agent_id, record.record_id, record.tags,
        )
        return record.record_id

    async def _upsert_record(self, db: AsyncSession, record: MemoryRecord) -> None:
        existing = await db.get(MemoryRecordRow, record.record_id)
        if existing:
            existing.content = record.content
            existing.tags = record.tags
            existing.metadata_ = record.metadata
        else:
            db.add(MemoryRecordRow(
                record_id=record.record_id,
                agent_id=record.agent_id,
                task_id=record.task_id,
                tier=record.tier.value,
                content=record.content,
                tags=record.tags,
                metadata_=record.metadata,
            ))

    async def _store_working(self, db: AsyncSession, record: MemoryRecord) -> None:
        """Upsert working memory keyed by (task_id, key from metadata or record_id)."""
        key = record.metadata.get("key", record.record_id)
        result = await db.execute(
            select(WorkingMemoryRow)
            .where(WorkingMemoryRow.task_id == record.task_id)
            .where(WorkingMemoryRow.key == key)
            .limit(1)
        )
        row = result.scalar_one_or_none()
        if row:
            row.value_json = {"content": record.content, "tags": record.tags, **record.metadata}
        else:
            db.add(WorkingMemoryRow(
                id=str(uuid.uuid4()),
                task_id=record.task_id,
                key=key,
                value_json={"content": record.content, "tags": record.tags, **record.metadata},
            ))

    async def _store_trajectory(self, db: AsyncSession, record: MemoryRecord) -> None:
        """Store or update a trajectory record."""
        result = await db.execute(
            select(TrajectoryRow)
            .where(TrajectoryRow.id == record.record_id)
            .limit(1)
        )
        row = result.scalar_one_or_none()
        task_id = record.task_id or record.record_id
        division = record.metadata.get("division", "")
        content_blob = record.metadata.get("content_json", {"content": record.content})
        if row:
            row.description = record.content[:500]
            row.content_json = content_blob
            row.tags = record.tags
        else:
            db.add(TrajectoryRow(
                id=record.record_id,
                task_id=task_id,
                agent_id=record.agent_id,
                division=division,
                description=record.content[:500],
                content_json=content_blob,
                tags=record.tags,
            ))

    # ── retrieve ───────────────────────────────────────────────────────────────

    async def retrieve(self, query: MemoryQuery) -> MemoryRetrieveResponse:
        async with self._session() as db:
            rows = await self._query_records(db, query)

        results = [
            MemoryResult(record=self._row_to_record(r), score=1.0)
            for r in rows
        ]
        return MemoryRetrieveResponse(
            results=results,
            query_text=query.query_text,
            total_found=len(results),
        )

    async def _query_records(
        self, db: AsyncSession, query: MemoryQuery
    ) -> list[MemoryRecordRow]:
        stmt = select(MemoryRecordRow)

        if query.agent_id:
            stmt = stmt.where(MemoryRecordRow.agent_id == query.agent_id)
        if query.task_id:
            stmt = stmt.where(MemoryRecordRow.task_id == query.task_id)
        if query.tier:
            stmt = stmt.where(MemoryRecordRow.tier == query.tier.value)

        stmt = stmt.order_by(MemoryRecordRow.created_at.desc())
        stmt = stmt.limit(query.top_k * 4)  # over-fetch then filter by tags

        result = await db.execute(stmt)
        rows = list(result.scalars().all())

        # Filter by all required tags (AND semantics) — Python-side for portability
        if query.tags:
            tag_set = set(query.tags)
            rows = [r for r in rows if tag_set.issubset(set(r.tags or []))]

        # Keyword filter on content
        if query.query_text.strip():
            kw = query.query_text.lower()
            rows = [r for r in rows if kw in r.content.lower()]

        return rows[: query.top_k]

    @staticmethod
    def _row_to_record(row: MemoryRecordRow) -> MemoryRecord:
        return MemoryRecord(
            record_id=row.record_id,
            agent_id=row.agent_id,
            task_id=row.task_id,
            tier=MemoryTier(row.tier),
            content=row.content,
            tags=row.tags or [],
            metadata=row.metadata_ or {},
            created_at=row.created_at,
        )

    # ── delete ─────────────────────────────────────────────────────────────────

    async def delete(self, record_id: str) -> bool:
        async with self._session() as db:
            row = await db.get(MemoryRecordRow, record_id)
            if not row:
                return False
            await db.delete(row)
            await db.commit()
        return True

    async def delete_by_task(self, task_id: str) -> int:
        async with self._session() as db:
            result = await db.execute(
                select(MemoryRecordRow).where(MemoryRecordRow.task_id == task_id)
            )
            rows = list(result.scalars().all())
            for r in rows:
                await db.delete(r)
            # Also delete working memory entries
            wm_result = await db.execute(
                select(WorkingMemoryRow).where(WorkingMemoryRow.task_id == task_id)
            )
            for r in wm_result.scalars().all():
                await db.delete(r)
            await db.commit()
        return len(rows)

    # ── health ─────────────────────────────────────────────────────────────────

    async def health(self) -> dict:
        try:
            async with self._session() as db:
                result = await db.execute(select(func.count()).select_from(MemoryRecordRow))
                count = result.scalar_one()
            return {"backend": "postgres_json", "status": "ok", "record_count": count}
        except Exception as exc:
            return {"backend": "postgres_json", "status": "error", "error": str(exc)}
