"""PostgreSQL-backed store for orchestrator state."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, ForeignKey, JSON, String, Text, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .config import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class GlobalContractRow(Base):
    """Persisted state for a GlobalContract (plan execution run).

    The full GlobalContract is stored as JSONB for flexibility; key fields
    are promoted to columns for efficient querying.
    """

    __tablename__ = "orchestrator_global_contracts"

    global_id: Any = Column(String, primary_key=True)
    plan_id: Any = Column(String, nullable=False, index=True)
    status: Any = Column(String, nullable=False, default="pending")
    # JSONB blob — full GlobalContract model_dump()
    data: Any = Column(JSON, nullable=False, default=dict)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: Any = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class TaskResultRow(Base):
    """One TaskResult received from a worker."""

    __tablename__ = "orchestrator_task_results"

    id: Any = Column(String, primary_key=True)
    global_id: Any = Column(String, nullable=False, index=True)
    task_id: Any = Column(String, nullable=False, index=True)
    agent_key: Any = Column(String, nullable=False)
    status: Any = Column(String, nullable=False)
    output: Any = Column(String, nullable=False, default="")
    error: Any = Column(String, nullable=True)
    data: Any = Column(JSON, nullable=False, default=dict)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Orchestrator database tables initialised")


async def reset_runtime_state() -> None:
    """Clear orchestrator contracts/results for test startup resets."""
    async with engine.begin() as conn:
        await conn.execute(delete(TaskResultRow))
        await conn.execute(delete(DivisionTaskRow))
        await conn.execute(delete(PendingDecompositionRow))
        await conn.execute(delete(GlobalContractRow))
    logger.warning("Orchestrator runtime state reset on startup")


# ── GlobalContract CRUD ───────────────────────────────────────────────────────

async def create_global_contract(
    db: AsyncSession,
    global_id: str,
    plan_id: str,
    data: dict,
) -> GlobalContractRow:
    row = GlobalContractRow(
        global_id=global_id,
        plan_id=plan_id,
        status="pending",
        data=data,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def get_global_contract(
    db: AsyncSession, global_id: str
) -> GlobalContractRow | None:
    return await db.get(GlobalContractRow, global_id)


async def get_global_contract_by_plan(
    db: AsyncSession, plan_id: str
) -> GlobalContractRow | None:
    result = await db.execute(
        select(GlobalContractRow)
        .where(GlobalContractRow.plan_id == plan_id)
        .order_by(GlobalContractRow.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def update_global_contract(
    db: AsyncSession, global_id: str, status: str, data: dict
) -> None:
    row = await db.get(GlobalContractRow, global_id)
    if row:
        row.status = status
        row.data = data
        await db.commit()


# ── TaskResult CRUD ───────────────────────────────────────────────────────────

async def save_task_result(
    db: AsyncSession,
    global_id: str,
    task_id: str,
    agent_key: str,
    status: str,
    output: str,
    error: str | None,
    data: dict,
) -> None:
    db.add(
        TaskResultRow(
            id=str(uuid.uuid4()),
            global_id=global_id,
            task_id=task_id,
            agent_key=agent_key,
            status=status,
            output=output,
            error=error,
            data=data,
        )
    )
    await db.commit()


async def get_task_results(
    db: AsyncSession, global_id: str
) -> list[TaskResultRow]:
    result = await db.execute(
        select(TaskResultRow)
        .where(TaskResultRow.global_id == global_id)
        .order_by(TaskResultRow.created_at)
    )
    return list(result.scalars().all())


# ── DivisionTask ──────────────────────────────────────────────────────────────

class DivisionTaskRow(Base):
    """One division-level task produced by GlobalOrchestrator decomposition."""

    __tablename__ = "orchestrator_division_tasks"

    id: Any = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    global_id: Any = Column(String, ForeignKey("orchestrator_global_contracts.global_id"), nullable=False)
    division: Any = Column(String, nullable=False)
    task_summary: Any = Column(Text, nullable=False)
    capabilities: Any = Column(JSON, default=list)
    contracts: Any = Column(JSON, default=list)   # list of TaskContract dicts dispatched
    status: Any = Column(String, default="pending")  # pending|awaiting|running|complete|failed
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())
    completed_at: Any = Column(DateTime(timezone=True), nullable=True)


async def create_division_task(
    db: AsyncSession,
    global_id: str,
    division: str,
    task_summary: str,
    capabilities: list[str],
) -> DivisionTaskRow:
    row = DivisionTaskRow(
        id=str(uuid.uuid4()),
        global_id=global_id,
        division=division,
        task_summary=task_summary,
        capabilities=capabilities,
        contracts=[],
        status="pending",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def update_division_task_status(
    db: AsyncSession, task_id: str, status: str
) -> None:
    row = await db.get(DivisionTaskRow, task_id)
    if row:
        row.status = status
        if status in ("complete", "failed"):
            row.completed_at = datetime.utcnow()
        await db.commit()


# ── PendingDecomposition ──────────────────────────────────────────────────────

class PendingDecompositionRow(Base):
    """Global decomposition awaiting user approval via Telegram."""

    __tablename__ = "orchestrator_pending_decompositions"

    global_id: Any = Column(String, primary_key=True)
    decomposition: Any = Column(JSON, nullable=False)  # GlobalDecompositionResult dict
    status: Any = Column(
        String, default="awaiting"
    )  # awaiting | awaiting_comment | approved | regenerating | cancelled
    feedback: Any = Column(Text, nullable=True)
    source: Any = Column(String, nullable=False)
    channel_id: Any = Column(String, nullable=False)
    thread_id: Any = Column(String, nullable=True)
    message_id: Any = Column(String, nullable=True)  # Telegram message ID (for editing)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())
    approved_at: Any = Column(DateTime(timezone=True), nullable=True)


async def create_pending_decomposition(
    db: AsyncSession,
    global_id: str,
    decomposition: dict,
    source: str,
    channel_id: str,
    thread_id: str = "",
) -> PendingDecompositionRow:
    row = PendingDecompositionRow(
        global_id=global_id,
        decomposition=decomposition,
        status="awaiting",
        source=source,
        channel_id=channel_id,
        thread_id=thread_id or None,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def get_pending_decomposition(
    db: AsyncSession, global_id: str
) -> PendingDecompositionRow | None:
    return await db.get(PendingDecompositionRow, global_id)


async def update_pending_decomposition(
    db: AsyncSession,
    global_id: str,
    status: str,
    *,
    feedback: str | None = None,
    message_id: str | None = None,
    decomposition: dict | None = None,
) -> None:
    row = await db.get(PendingDecompositionRow, global_id)
    if not row:
        return
    row.status = status
    if feedback is not None:
        row.feedback = feedback
    if message_id is not None:
        row.message_id = message_id
    if decomposition is not None:
        row.decomposition = decomposition
    if status == "approved":
        row.approved_at = datetime.utcnow()
    await db.commit()


async def get_pending_by_message_id(
    db: AsyncSession, message_id: str
) -> PendingDecompositionRow | None:
    result = await db.execute(
        select(PendingDecompositionRow)
        .where(PendingDecompositionRow.message_id == message_id)
        .limit(1)
    )
    return result.scalar_one_or_none()
