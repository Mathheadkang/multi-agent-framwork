"""PostgreSQL-backed store for planning sessions."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import Column, DateTime, String, Text, and_, delete, desc, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .config import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)


class Base(DeclarativeBase):
    pass


class PlanningSession(Base):
    """One iterative planning conversation with a user.

    state machine:
      IDLE → COLLECTING_GOAL → DISCUSSING → FINALIZING → COMPLETE | CANCELLED

    Forum topic isolation:
      Each session is tied to one Telegram forum topic (thread_id).
      Multiple sessions for the same user create separate topics.
    """

    __tablename__ = "planning_sessions"

    session_id: Any = Column(String, primary_key=True)
    user_session_id: Any = Column(String, nullable=False, index=True)
    status: Any = Column(String, nullable=False, default="COLLECTING_GOAL")
    title: Any = Column(String, nullable=True)

    # Telegram forum topic
    source: Any = Column(String, nullable=False, default="telegram")
    channel_id: Any = Column(String, nullable=False, default="")
    thread_id: Any = Column(String, nullable=True)   # Telegram message_thread_id

    # Discord channel for reviewing
    discord_review_channel_id: Any = Column(String, nullable=True)

    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: Any = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class PlanningTurn(Base):
    """One message in a planning conversation."""

    __tablename__ = "planning_turns"

    id: Any = Column(String, primary_key=True)
    session_id: Any = Column(String, nullable=False, index=True)
    role: Any = Column(String, nullable=False)      # "user" | "planner" | "reviewer" | "teacher"
    content: Any = Column(Text, nullable=False)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


class PlanSnapshot(Base):
    """A versioned snapshot of the plan document within a session.

    Each time the planner produces a new draft, a snapshot is saved.
    The latest snapshot is the current plan.
    """

    __tablename__ = "plan_snapshots"

    id: Any = Column(String, primary_key=True)
    session_id: Any = Column(String, nullable=False, index=True)
    version: Any = Column(String, nullable=False)   # e.g. "v1", "v2"
    content: Any = Column(Text, nullable=False)     # Markdown text of the plan
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Planner database tables initialised")


async def reset_runtime_state() -> None:
    """Clear planner sessions and turns for test startup resets."""
    async with engine.begin() as conn:
        await conn.execute(delete(PlanningTurn))
        await conn.execute(delete(PlanSnapshot))
        await conn.execute(delete(PlanningSession))
    logger.warning("Planner runtime state reset on startup")


# ── Session CRUD ──────────────────────────────────────────────────────────────

async def create_session(
    db: AsyncSession,
    user_session_id: str,
    source: str,
    channel_id: str,
    thread_id: str | None = None,
    title: str = "",
) -> PlanningSession:
    session = PlanningSession(
        session_id=str(uuid.uuid4()),
        user_session_id=user_session_id,
        status="COLLECTING_GOAL",
        source=source,
        channel_id=channel_id,
        thread_id=thread_id,
        title=title,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


async def get_active_session(
    db: AsyncSession, user_session_id: str
) -> PlanningSession | None:
    """Return the most recent non-terminal session for this user."""
    result = await db.execute(
        select(PlanningSession)
        .where(
            PlanningSession.user_session_id == user_session_id,
            PlanningSession.status.notin_(["COMPLETE", "CANCELLED"]),
        )
        .order_by(PlanningSession.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_session(db: AsyncSession, session_id: str) -> PlanningSession | None:
    return await db.get(PlanningSession, session_id)


async def update_session_status(
    db: AsyncSession, session_id: str, status: str
) -> None:
    row = await db.get(PlanningSession, session_id)
    if row:
        row.status = status
        await db.commit()


async def update_session_thread_id(
    db: AsyncSession, session_id: str, thread_id: str
) -> None:
    row = await db.get(PlanningSession, session_id)
    if row:
        row.thread_id = thread_id
        await db.commit()


async def update_session_title(
    db: AsyncSession, session_id: str, title: str
) -> None:
    row = await db.get(PlanningSession, session_id)
    if row:
        row.title = title
        await db.commit()


# ── Turn CRUD ─────────────────────────────────────────────────────────────────

async def add_turn(
    db: AsyncSession, session_id: str, role: str, content: str
) -> None:
    db.add(
        PlanningTurn(
            id=str(uuid.uuid4()),
            session_id=session_id,
            role=role,
            content=content,
        )
    )
    await db.commit()


async def get_turns(
    db: AsyncSession, session_id: str, limit: int = 40
) -> list[dict]:
    result = await db.execute(
        select(PlanningTurn)
        .where(PlanningTurn.session_id == session_id)
        .order_by(PlanningTurn.created_at.desc())
        .limit(limit)
    )
    rows = result.scalars().all()
    return [{"role": r.role, "content": r.content} for r in reversed(rows)]


async def get_scope_turns(
    db: AsyncSession,
    source: str,
    channel_id: str,
    thread_id: str | None = None,
    limit: int = 120,
) -> list[dict]:
    """Load recent turns across all sessions within the same chat scope.

    This is used by compact workflows in group/thread chats where the summarizer
    should include messages from different users sharing one topic.
    """
    stmt = (
        select(PlanningTurn)
        .join(PlanningSession, PlanningTurn.session_id == PlanningSession.session_id)
        .where(
            and_(
                PlanningSession.source == source,
                PlanningSession.channel_id == channel_id,
            )
        )
    )

    if thread_id:
        stmt = stmt.where(PlanningSession.thread_id == thread_id)

    result = await db.execute(
        stmt.order_by(PlanningTurn.created_at.desc()).limit(limit)
    )
    rows = result.scalars().all()
    return [{"role": r.role, "content": r.content} for r in reversed(rows)]


# ── Plan snapshot CRUD ────────────────────────────────────────────────────────

async def save_plan_snapshot(
    db: AsyncSession, session_id: str, content: str
) -> str:
    """Save a new plan snapshot. Returns the snapshot ID."""
    # Get current version count
    result = await db.execute(
        select(PlanSnapshot)
        .where(PlanSnapshot.session_id == session_id)
        .order_by(PlanSnapshot.created_at.desc())
        .limit(1)
    )
    latest = result.scalar_one_or_none()
    if latest:
        n = int(latest.version.lstrip("v")) + 1
    else:
        n = 1
    snap_id = str(uuid.uuid4())
    db.add(
        PlanSnapshot(
            id=snap_id,
            session_id=session_id,
            version=f"v{n}",
            content=content,
        )
    )
    await db.commit()
    return snap_id


async def get_latest_plan(
    db: AsyncSession, session_id: str
) -> str | None:
    result = await db.execute(
        select(PlanSnapshot)
        .where(PlanSnapshot.session_id == session_id)
        .order_by(desc(PlanSnapshot.version))
        .limit(1)
    )
    row = result.scalar_one_or_none()
    return row.content if row else None
