"""PostgreSQL-backed store for worker service state."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import Column, DateTime, String, Text, delete, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from ..config import settings

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)


class Base(DeclarativeBase):
    pass


# ── Conversation history ──────────────────────────────────────────────────────

class ConversationTurn(Base):
    """One human or assistant turn, scoped to a specific agent+task session.

    session_id format: "{agent_key}:{task_id}"  or  "{agent_key}:{source}:{channel_id}:{user_id}"
    """

    __tablename__ = "conversation_turns"

    id: Any = Column(String, primary_key=True)
    session_id: Any = Column(String, nullable=False, index=True)
    role: Any = Column(String, nullable=False)   # "human" | "assistant"
    content: Any = Column(Text, nullable=False)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


# ── Task state ────────────────────────────────────────────────────────────────

class TaskState(Base):
    """Tracks the lifecycle of a task so it can be resumed after restart.

    status: "running" | "complete" | "cancelled" | "failed"
    """

    __tablename__ = "task_state"

    task_id: Any = Column(String, primary_key=True)
    agent_key: Any = Column(String, nullable=False)
    status: Any = Column(String, nullable=False, default="running")
    error: Any = Column(Text, nullable=True)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: Any = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


# ── Discord channel ↔ agent mapping ──────────────────────────────────────────

class DiscordAgentChannel(Base):
    """Maps an agent key to a dedicated Discord channel for monitoring.

    Populated by the gateway Discord provisioner at startup.
    """

    __tablename__ = "discord_agent_channels"

    agent_key: Any = Column(String, primary_key=True)
    discord_channel_id: Any = Column(String, nullable=False, unique=True)
    updated_at: Any = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


# ── Discord thread ↔ task mapping ─────────────────────────────────────────────

class DiscordThreadTask(Base):
    """Maps a Discord thread ID to a task_id for per-task thread isolation."""

    __tablename__ = "discord_thread_tasks"

    thread_id: Any = Column(String, primary_key=True)
    task_id: Any = Column(String, nullable=False, index=True)
    agent_key: Any = Column(String, nullable=False)
    created_at: Any = Column(DateTime(timezone=True), server_default=func.now())


# ── DB init ───────────────────────────────────────────────────────────────────

async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables initialised")


async def reset_runtime_state() -> None:
    """Clear worker runtime state for repeatable local testing."""
    async with engine.begin() as conn:
        await conn.execute(delete(ConversationTurn))
        await conn.execute(delete(TaskState))
        await conn.execute(delete(DiscordThreadTask))
        await conn.execute(delete(DiscordAgentChannel))
    logger.warning("Worker runtime state reset on startup")


# ── Conversation history ──────────────────────────────────────────────────────

async def get_history(
    session: AsyncSession, session_id: str, limit: int = 20
) -> list[dict]:
    """Load the last `limit` turns for the given session."""
    result = await session.execute(
        select(ConversationTurn)
        .where(ConversationTurn.session_id == session_id)
        .order_by(ConversationTurn.created_at.desc())
        .limit(limit)
    )
    rows = result.scalars().all()
    return [{"role": r.role, "content": r.content} for r in reversed(rows)]


async def save_turn(
    session: AsyncSession, session_id: str, role: str, content: str
) -> None:
    """Append a human or assistant turn."""
    session.add(
        ConversationTurn(
            id=str(uuid.uuid4()),
            session_id=session_id,
            role=role,
            content=content,
        )
    )
    await session.commit()


async def clear_history(session: AsyncSession, session_id: str) -> int:
    """Delete all turns for a session. Returns number of rows deleted."""
    result = await session.execute(
        delete(ConversationTurn).where(ConversationTurn.session_id == session_id)
    )
    await session.commit()
    return result.rowcount


# ── Task state ────────────────────────────────────────────────────────────────

async def set_task_state(
    session: AsyncSession,
    task_id: str,
    status: str,
    agent_key: str = "",
) -> None:
    """Create or replace task state row."""
    existing = await session.get(TaskState, task_id)
    if existing:
        existing.status = status
        if agent_key:
            existing.agent_key = agent_key
    else:
        session.add(TaskState(task_id=task_id, agent_key=agent_key, status=status))
    await session.commit()


async def update_task_state(
    session: AsyncSession,
    task_id: str,
    status: str,
    error: str | None = None,
) -> None:
    """Update status (and optional error) for an existing task."""
    row = await session.get(TaskState, task_id)
    if row:
        row.status = status
        if error is not None:
            row.error = error
        await session.commit()


async def get_task_state(
    session: AsyncSession, task_id: str
) -> dict | None:
    """Return task state dict or None if not found."""
    row = await session.get(TaskState, task_id)
    if row is None:
        return None
    return {
        "task_id": row.task_id,
        "agent_key": row.agent_key,
        "status": row.status,
        "error": row.error,
    }


# ── Discord channel mapping ───────────────────────────────────────────────────

async def set_discord_channel(
    session: AsyncSession, agent_key: str, channel_id: str
) -> None:
    """Upsert agent_key → discord_channel_id mapping."""
    row = await session.get(DiscordAgentChannel, agent_key)
    if row:
        row.discord_channel_id = channel_id
    else:
        session.add(DiscordAgentChannel(agent_key=agent_key, discord_channel_id=channel_id))
    await session.commit()


async def get_discord_channel(
    session: AsyncSession, agent_key: str
) -> str | None:
    """Return the Discord channel ID for an agent, or None."""
    row = await session.get(DiscordAgentChannel, agent_key)
    return row.discord_channel_id if row else None


async def get_agent_for_channel(
    session: AsyncSession, channel_id: str
) -> str | None:
    """Reverse lookup: Discord channel ID → agent key."""
    result = await session.execute(
        select(DiscordAgentChannel).where(
            DiscordAgentChannel.discord_channel_id == channel_id
        )
    )
    row = result.scalar_one_or_none()
    return row.agent_key if row else None


async def list_discord_channels(
    session: AsyncSession,
) -> dict[str, str]:
    """Return all agent_key → channel_id mappings."""
    result = await session.execute(select(DiscordAgentChannel))
    return {row.agent_key: row.discord_channel_id for row in result.scalars().all()}


# ── Discord thread ↔ task mapping ─────────────────────────────────────────────

async def set_discord_thread_task(
    session: AsyncSession, thread_id: str, task_id: str, agent_key: str
) -> None:
    """Record that a Discord thread is showing progress for a task."""
    row = await session.get(DiscordThreadTask, thread_id)
    if row:
        row.task_id = task_id
        row.agent_key = agent_key
    else:
        session.add(
            DiscordThreadTask(thread_id=thread_id, task_id=task_id, agent_key=agent_key)
        )
    await session.commit()


async def get_task_for_thread(
    session: AsyncSession, thread_id: str
) -> str | None:
    """Return the task_id associated with a Discord thread."""
    row = await session.get(DiscordThreadTask, thread_id)
    return row.task_id if row else None
