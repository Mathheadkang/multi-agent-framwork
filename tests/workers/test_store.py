"""Unit tests for the worker service memory store (SQLite in-memory)."""
import pytest
from app.memory.store import (
    clear_history,
    get_agent_for_channel,
    get_discord_channel,
    get_history,
    get_task_for_thread,
    get_task_state,
    list_discord_channels,
    save_turn,
    set_discord_channel,
    set_discord_thread_task,
    set_task_state,
    update_task_state,
)

SESSION_ID = "engineering/coder:task-abc"


# ── Conversation history ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_save_and_get_history(db_session):
    await save_turn(db_session, SESSION_ID, "human", "write a fizzbuzz")
    await save_turn(db_session, SESSION_ID, "assistant", "here is fizzbuzz")

    history = await get_history(db_session, SESSION_ID)
    assert len(history) == 2
    roles = {t["role"] for t in history}
    assert roles == {"human", "assistant"}
    contents = {t["content"] for t in history}
    assert "write a fizzbuzz" in contents
    assert "here is fizzbuzz" in contents


@pytest.mark.asyncio
async def test_get_history_empty(db_session):
    history = await get_history(db_session, "nonexistent:session")
    assert history == []


@pytest.mark.asyncio
async def test_get_history_respects_limit(db_session):
    sid = "engineering/coder:task-limit"
    for i in range(10):
        await save_turn(db_session, sid, "human", f"msg {i}")

    history = await get_history(db_session, sid, limit=3)
    assert len(history) == 3


@pytest.mark.asyncio
async def test_clear_history(db_session):
    sid = "engineering/coder:task-clear"
    await save_turn(db_session, sid, "human", "test")
    await save_turn(db_session, sid, "assistant", "reply")

    deleted = await clear_history(db_session, sid)
    assert deleted == 2
    assert await get_history(db_session, sid) == []


# ── Task state ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_and_get_task_state(db_session):
    await set_task_state(db_session, "task-1", "running", agent_key="engineering/coder")
    state = await get_task_state(db_session, "task-1")
    assert state is not None
    assert state["status"] == "running"
    assert state["agent_key"] == "engineering/coder"
    assert state["error"] is None


@pytest.mark.asyncio
async def test_update_task_state(db_session):
    await set_task_state(db_session, "task-2", "running", agent_key="engineering/coder")
    await update_task_state(db_session, "task-2", "complete")
    state = await get_task_state(db_session, "task-2")
    assert state["status"] == "complete"


@pytest.mark.asyncio
async def test_update_task_state_with_error(db_session):
    await set_task_state(db_session, "task-3", "running", agent_key="engineering/coder")
    await update_task_state(db_session, "task-3", "failed", error="LLM timeout")
    state = await get_task_state(db_session, "task-3")
    assert state["status"] == "failed"
    assert state["error"] == "LLM timeout"


@pytest.mark.asyncio
async def test_get_task_state_missing(db_session):
    state = await get_task_state(db_session, "no-such-task")
    assert state is None


# ── Discord channel mapping ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_and_get_discord_channel(db_session):
    await set_discord_channel(db_session, "engineering/coder", "1234567890")
    ch = await get_discord_channel(db_session, "engineering/coder")
    assert ch == "1234567890"


@pytest.mark.asyncio
async def test_get_discord_channel_missing(db_session):
    ch = await get_discord_channel(db_session, "no-such-agent")
    assert ch is None


@pytest.mark.asyncio
async def test_set_discord_channel_upserts(db_session):
    await set_discord_channel(db_session, "engineering/coder", "111")
    await set_discord_channel(db_session, "engineering/coder", "222")
    ch = await get_discord_channel(db_session, "engineering/coder")
    assert ch == "222"


@pytest.mark.asyncio
async def test_get_agent_for_channel(db_session):
    await set_discord_channel(db_session, "sales/closer", "9999")
    agent_key = await get_agent_for_channel(db_session, "9999")
    assert agent_key == "sales/closer"


@pytest.mark.asyncio
async def test_get_agent_for_channel_missing(db_session):
    agent_key = await get_agent_for_channel(db_session, "no-such-channel")
    assert agent_key is None


@pytest.mark.asyncio
async def test_list_discord_channels(db_session):
    await set_discord_channel(db_session, "engineering/coder", "ch-coder")
    await set_discord_channel(db_session, "engineering/tester", "ch-tester")
    mapping = await list_discord_channels(db_session)
    assert mapping["engineering/coder"] == "ch-coder"
    assert mapping["engineering/tester"] == "ch-tester"


# ── Discord thread ↔ task mapping ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_set_and_get_thread_task(db_session):
    await set_discord_thread_task(db_session, "thread-1", "task-abc", "engineering/coder")
    task_id = await get_task_for_thread(db_session, "thread-1")
    assert task_id == "task-abc"


@pytest.mark.asyncio
async def test_get_thread_task_missing(db_session):
    task_id = await get_task_for_thread(db_session, "no-such-thread")
    assert task_id is None
