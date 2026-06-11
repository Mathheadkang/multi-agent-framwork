"""Tests for memory backends — StubBackend and PostgresJsonBackend."""
import pytest
from app.backends.stub import StubMemoryBackend
from app.models import MemoryQuery, MemoryRecord, MemoryTier


# ── Stub backend ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_stub_store_returns_record_id():
    backend = StubMemoryBackend()
    record = MemoryRecord(agent_id="eng/coder", tier=MemoryTier.working, content="hello")
    result = await backend.store(record)
    assert result == record.record_id


@pytest.mark.asyncio
async def test_stub_retrieve_returns_empty():
    backend = StubMemoryBackend()
    response = await backend.retrieve(MemoryQuery(query_text="anything"))
    assert response.results == []
    assert response.total_found == 0


@pytest.mark.asyncio
async def test_stub_delete_returns_false():
    backend = StubMemoryBackend()
    assert await backend.delete("nonexistent") is False


@pytest.mark.asyncio
async def test_stub_delete_by_task_returns_zero():
    backend = StubMemoryBackend()
    assert await backend.delete_by_task("task-1") == 0


@pytest.mark.asyncio
async def test_stub_health():
    backend = StubMemoryBackend()
    h = await backend.health()
    assert h["backend"] == "stub"
    assert h["status"] == "ok"


# ── PostgresJsonBackend ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_pg_store_and_retrieve(pg_backend):
    record = MemoryRecord(
        agent_id="engineering/backend",
        task_id="task-1",
        tier=MemoryTier.working,
        content="Tool call: create_file('auth.py')",
        tags=["project:saas", "from:engineering/backend"],
        metadata={"key": "tool_calls"},
    )
    record_id = await pg_backend.store(record)
    assert record_id == record.record_id

    response = await pg_backend.retrieve(MemoryQuery(
        query_text="create_file",
        agent_id="engineering/backend",
        tier=MemoryTier.working,
    ))
    assert response.total_found == 1
    assert response.results[0].record.record_id == record.record_id


@pytest.mark.asyncio
async def test_pg_tag_filter_and_semantics(pg_backend):
    """All specified tags must be present (AND semantics)."""
    r1 = MemoryRecord(
        agent_id="a", tier=MemoryTier.vector, content="JWT auth built",
        tags=["project:saas", "from:backend", "type:trajectory"],
    )
    r2 = MemoryRecord(
        agent_id="a", tier=MemoryTier.vector, content="DB schema designed",
        tags=["project:saas", "from:backend", "type:schema"],
    )
    await pg_backend.store(r1)
    await pg_backend.store(r2)

    # Only r1 has "type:trajectory"
    resp = await pg_backend.retrieve(MemoryQuery(
        query_text="", tags=["project:saas", "type:trajectory"]
    ))
    assert resp.total_found == 1
    assert resp.results[0].record.record_id == r1.record_id


@pytest.mark.asyncio
async def test_pg_retrieve_by_task_id(pg_backend):
    r = MemoryRecord(
        agent_id="eng/coder", task_id="task-42", tier=MemoryTier.working,
        content="partial output", tags=[],
    )
    await pg_backend.store(r)

    resp = await pg_backend.retrieve(MemoryQuery(query_text="", task_id="task-42"))
    assert resp.total_found == 1
    assert resp.results[0].record.task_id == "task-42"


@pytest.mark.asyncio
async def test_pg_retrieve_top_k_limit(pg_backend):
    for i in range(5):
        await pg_backend.store(MemoryRecord(
            agent_id="a", tier=MemoryTier.vector, content=f"trajectory {i}",
        ))
    resp = await pg_backend.retrieve(MemoryQuery(query_text="trajectory", top_k=3))
    assert len(resp.results) <= 3


@pytest.mark.asyncio
async def test_pg_delete(pg_backend):
    r = MemoryRecord(agent_id="a", tier=MemoryTier.working, content="to delete")
    await pg_backend.store(r)

    deleted = await pg_backend.delete(r.record_id)
    assert deleted is True

    # Second delete returns False
    deleted_again = await pg_backend.delete(r.record_id)
    assert deleted_again is False


@pytest.mark.asyncio
async def test_pg_delete_nonexistent(pg_backend):
    assert await pg_backend.delete("no-such-id") is False


@pytest.mark.asyncio
async def test_pg_delete_by_task(pg_backend):
    for _ in range(3):
        await pg_backend.store(MemoryRecord(
            agent_id="a", task_id="task-del", tier=MemoryTier.working, content="x",
        ))
    count = await pg_backend.delete_by_task("task-del")
    assert count == 3

    resp = await pg_backend.retrieve(MemoryQuery(query_text="", task_id="task-del"))
    assert resp.total_found == 0


@pytest.mark.asyncio
async def test_pg_working_memory_upsert(pg_backend):
    """Storing working memory with the same task_id+key should upsert."""
    r1 = MemoryRecord(
        agent_id="a", task_id="task-u", tier=MemoryTier.working,
        content="first value", metadata={"key": "context"},
    )
    r2 = MemoryRecord(
        agent_id="a", task_id="task-u", tier=MemoryTier.working,
        content="updated value", metadata={"key": "context"},
    )
    await pg_backend.store(r1)
    await pg_backend.store(r2)

    # The memory_records table should have 2 rows (different record_ids)
    # Working_memory table should have only 1 row (upserted)
    from app.backends.postgres_json import WorkingMemoryRow
    from sqlalchemy import select
    async with pg_backend._session() as db:
        result = await db.execute(
            select(WorkingMemoryRow).where(WorkingMemoryRow.task_id == "task-u")
        )
        rows = list(result.scalars().all())
    assert len(rows) == 1
    assert rows[0].value_json["content"] == "updated value"


@pytest.mark.asyncio
async def test_pg_health(pg_backend):
    h = await pg_backend.health()
    assert h["backend"] == "postgres_json"
    assert h["status"] == "ok"
    assert "record_count" in h


@pytest.mark.asyncio
async def test_pg_knowledge_tier_stored(pg_backend):
    from app.models import KnowledgeNode
    node = KnowledgeNode(
        agent_id="engineering/backend",
        division="engineering",
        label="Component",
        name="auth_api",
        properties={"type": "REST"},
        tags=["project:saas"],
    )
    await pg_backend.store(node.to_record())

    resp = await pg_backend.retrieve(MemoryQuery(
        query_text="auth_api",
        agent_id="engineering/backend",
        tier=MemoryTier.knowledge,
    ))
    assert resp.total_found == 1
    assert "Component" in resp.results[0].record.content
