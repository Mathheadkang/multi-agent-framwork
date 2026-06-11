"""Tests for orchestrator PostgreSQL store."""
import pytest
from app.store import (
    create_global_contract,
    get_global_contract,
    get_global_contract_by_plan,
    get_task_results,
    save_task_result,
    update_global_contract,
)


@pytest.mark.asyncio
async def test_create_and_get_global_contract(db_session):
    row = await create_global_contract(
        db_session,
        global_id="gc-1",
        plan_id="plan-1",
        data={"title": "Test Plan", "status": "pending"},
    )
    assert row.global_id == "gc-1"
    assert row.plan_id == "plan-1"
    assert row.status == "pending"

    fetched = await get_global_contract(db_session, "gc-1")
    assert fetched is not None
    assert fetched.global_id == "gc-1"


@pytest.mark.asyncio
async def test_get_global_contract_not_found(db_session):
    result = await get_global_contract(db_session, "nonexistent")
    assert result is None


@pytest.mark.asyncio
async def test_get_global_contract_by_plan(db_session):
    await create_global_contract(db_session, "gc-2", "plan-2", {"status": "pending"})
    row = await get_global_contract_by_plan(db_session, "plan-2")
    assert row is not None
    assert row.global_id == "gc-2"


@pytest.mark.asyncio
async def test_get_global_contract_by_plan_returns_none_when_missing(db_session):
    result = await get_global_contract_by_plan(db_session, "no-such-plan")
    assert result is None


@pytest.mark.asyncio
async def test_update_global_contract(db_session):
    await create_global_contract(db_session, "gc-3", "plan-3", {"status": "pending"})
    await update_global_contract(
        db_session, "gc-3", "executing", {"status": "executing", "progress": 0}
    )
    row = await get_global_contract(db_session, "gc-3")
    assert row.status == "executing"
    assert row.data["progress"] == 0


@pytest.mark.asyncio
async def test_save_and_get_task_results(db_session):
    await create_global_contract(db_session, "gc-4", "plan-4", {"status": "executing"})
    await save_task_result(
        db_session,
        global_id="gc-4",
        task_id="task-1",
        agent_key="engineering/coder",
        status="complete",
        output="Done!",
        error=None,
        data={"task_id": "task-1"},
    )
    results = await get_task_results(db_session, "gc-4")
    assert len(results) == 1
    assert results[0].task_id == "task-1"
    assert results[0].status == "complete"
    assert results[0].output == "Done!"
    assert results[0].error is None


@pytest.mark.asyncio
async def test_get_task_results_empty(db_session):
    await create_global_contract(db_session, "gc-5", "plan-5", {"status": "pending"})
    results = await get_task_results(db_session, "gc-5")
    assert results == []


@pytest.mark.asyncio
async def test_save_multiple_task_results(db_session):
    await create_global_contract(db_session, "gc-6", "plan-6", {"status": "executing"})
    for i in range(3):
        await save_task_result(
            db_session,
            global_id="gc-6",
            task_id=f"task-{i}",
            agent_key=f"div/agent{i}",
            status="complete",
            output=f"Output {i}",
            error=None,
            data={},
        )
    results = await get_task_results(db_session, "gc-6")
    assert len(results) == 3


@pytest.mark.asyncio
async def test_task_result_with_error(db_session):
    await create_global_contract(db_session, "gc-7", "plan-7", {"status": "executing"})
    await save_task_result(
        db_session,
        global_id="gc-7",
        task_id="task-err",
        agent_key="engineering/coder",
        status="failed",
        output="",
        error="Agent timeout",
        data={},
    )
    results = await get_task_results(db_session, "gc-7")
    assert results[0].error == "Agent timeout"
    assert results[0].status == "failed"
