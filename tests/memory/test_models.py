"""Tests for memory service Pydantic models."""
from app.models import MemoryRecord, MemoryQuery, MemoryResult, MemoryTier, KnowledgeNode


def test_memory_record_defaults():
    r = MemoryRecord(agent_id="engineering/backend", tier=MemoryTier.working, content="hello")
    assert r.record_id != ""
    assert r.tags == []
    assert r.metadata == {}
    assert r.task_id is None


def test_memory_record_with_tags():
    r = MemoryRecord(
        agent_id="engineering/backend",
        tier=MemoryTier.vector,
        content="Built JWT auth",
        tags=["project:saas", "from:engineering/backend", "type:trajectory"],
    )
    assert "project:saas" in r.tags
    assert "type:trajectory" in r.tags


def test_memory_query_defaults():
    q = MemoryQuery(query_text="JWT auth")
    assert q.top_k == 5
    assert q.tags == []
    assert q.tier is None
    assert q.agent_id is None


def test_memory_tier_values():
    assert MemoryTier.working == "working"
    assert MemoryTier.knowledge == "knowledge"
    assert MemoryTier.vector == "vector"


def test_knowledge_node_to_record():
    node = KnowledgeNode(
        agent_id="engineering/backend",
        division="engineering",
        label="Component",
        name="auth_system",
        properties={"type": "JWT"},
        tags=["project:saas"],
    )
    record = node.to_record()
    assert record.tier == MemoryTier.knowledge
    assert record.agent_id == "engineering/backend"
    assert "Component" in record.content
    assert "auth_system" in record.content
    assert "label:Component" in record.tags
    assert "division:engineering" in record.tags
    assert "project:saas" in record.tags


def test_knowledge_node_record_id_matches():
    node = KnowledgeNode(
        agent_id="engineering/backend",
        label="Decision",
        name="use_postgres",
    )
    record = node.to_record()
    assert record.record_id == node.node_id
