"""Tests for the planner session store."""
import pytest
from app.store import (
    add_turn,
    create_session,
    get_active_session,
    get_latest_plan,
    get_session,
    get_turns,
    save_plan_snapshot,
    update_session_status,
    update_session_title,
)


@pytest.mark.asyncio
async def test_create_and_get_session(db_session):
    session = await create_session(
        db_session,
        user_session_id="telegram:100:42",
        source="telegram",
        channel_id="100",
        thread_id="5",
    )
    assert session.session_id != ""
    assert session.status == "COLLECTING_GOAL"
    assert session.thread_id == "5"


@pytest.mark.asyncio
async def test_get_active_session_returns_latest(db_session):
    uid = "telegram:200:10"
    s1 = await create_session(db_session, uid, "telegram", "200")
    await update_session_status(db_session, s1.session_id, "COMPLETE")

    s2 = await create_session(db_session, uid, "telegram", "200")
    active = await get_active_session(db_session, uid)
    assert active is not None
    assert active.session_id == s2.session_id


@pytest.mark.asyncio
async def test_get_active_session_none_when_all_complete(db_session):
    uid = "telegram:300:11"
    s = await create_session(db_session, uid, "telegram", "300")
    await update_session_status(db_session, s.session_id, "COMPLETE")
    active = await get_active_session(db_session, uid)
    assert active is None


@pytest.mark.asyncio
async def test_update_session_status(db_session):
    s = await create_session(db_session, "telegram:400:12", "telegram", "400")
    await update_session_status(db_session, s.session_id, "DISCUSSING")
    refreshed = await get_session(db_session, s.session_id)
    assert refreshed.status == "DISCUSSING"


@pytest.mark.asyncio
async def test_update_session_title(db_session):
    s = await create_session(db_session, "telegram:500:13", "telegram", "500")
    await update_session_title(db_session, s.session_id, "My MVP")
    refreshed = await get_session(db_session, s.session_id)
    assert refreshed.title == "My MVP"


@pytest.mark.asyncio
async def test_add_and_get_turns(db_session):
    s = await create_session(db_session, "telegram:600:14", "telegram", "600")
    await add_turn(db_session, s.session_id, "user", "What should I build?")
    await add_turn(db_session, s.session_id, "planner", "Tell me more about your idea.")

    turns = await get_turns(db_session, s.session_id)
    assert len(turns) == 2
    roles = {t["role"] for t in turns}
    assert roles == {"user", "planner"}


@pytest.mark.asyncio
async def test_get_turns_empty(db_session):
    s = await create_session(db_session, "telegram:700:15", "telegram", "700")
    turns = await get_turns(db_session, s.session_id)
    assert turns == []


@pytest.mark.asyncio
async def test_save_and_get_plan_snapshot(db_session):
    s = await create_session(db_session, "telegram:800:16", "telegram", "800")
    snap_id = await save_plan_snapshot(db_session, s.session_id, "## Goal\nBuild MVP")
    assert snap_id != ""

    plan = await get_latest_plan(db_session, s.session_id)
    assert plan == "## Goal\nBuild MVP"


@pytest.mark.asyncio
async def test_save_multiple_snapshots_returns_latest(db_session):
    s = await create_session(db_session, "telegram:900:17", "telegram", "900")
    await save_plan_snapshot(db_session, s.session_id, "Version 1")
    await save_plan_snapshot(db_session, s.session_id, "Version 2")

    plan = await get_latest_plan(db_session, s.session_id)
    assert plan == "Version 2"


@pytest.mark.asyncio
async def test_get_latest_plan_none_when_no_snapshots(db_session):
    s = await create_session(db_session, "telegram:1000:18", "telegram", "1000")
    plan = await get_latest_plan(db_session, s.session_id)
    assert plan is None
