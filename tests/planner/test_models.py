"""Tests for planner Pydantic models."""
import pytest
from app.models import Shortcut, PlanSession, PlanContract


# ── Shortcut ──────────────────────────────────────────────────────────────────

def test_shortcut_construction():
    s = Shortcut(
        title="Build MVP",
        trigger="/mvp",
        description="Quick MVP plan",
        goal="Ship a working MVP",
        divisions=["engineering", "sales"],
        steps=["Design", "Build", "Test"],
        acceptance_criteria=["Works end-to-end"],
    )
    assert s.title == "Build MVP"
    assert s.trigger == "/mvp"
    assert s.context == ""  # default


def test_shortcut_serialisation_roundtrip():
    s = Shortcut(
        title="API Sprint",
        trigger="/api",
        description="REST API scaffold",
        goal="Build REST API",
        divisions=["engineering"],
        steps=["Schema", "Endpoints"],
        acceptance_criteria=["OpenAPI spec passes"],
        context="Focus on auth.",
    )
    data = s.model_dump()
    restored = Shortcut(**data)
    assert restored == s


# ── PlanSession ───────────────────────────────────────────────────────────────

def test_plan_session_defaults():
    session = PlanSession(user_id="u1", channel_id="c1", source="telegram")
    assert session.session_id  # auto-generated
    assert session.state == "COLLECTING_GOAL"
    assert session.conversation == []
    assert session.shortcut is None


def test_plan_session_with_shortcut():
    shortcut = Shortcut(
        title="MVP", trigger="/mvp", description="MVP plan", goal="Ship MVP",
        divisions=["engineering"], steps=["Build it"], acceptance_criteria=["Ships"],
    )
    session = PlanSession(user_id="u1", channel_id="c1", source="telegram", shortcut=shortcut)
    assert session.shortcut is not None
    assert session.shortcut.trigger == "/mvp"


def test_plan_session_unique_ids():
    s1 = PlanSession(user_id="u1", channel_id="c1", source="telegram")
    s2 = PlanSession(user_id="u1", channel_id="c1", source="telegram")
    assert s1.session_id != s2.session_id


# ── PlanContract ──────────────────────────────────────────────────────────────

def test_plan_contract_defaults():
    contract = PlanContract(
        title="My Plan",
        description="Do the thing",
        divisions=["engineering"],
        tasks=[{"agent": "backend", "description": "Build API"}],
    )
    assert contract.global_id  # auto-generated
    assert contract.metadata == {}
    assert contract.source == ""
    assert contract.thread_id is None


def test_plan_contract_unique_ids():
    c1 = PlanContract(title="P1", description="d", divisions=["engineering"], tasks=[])
    c2 = PlanContract(title="P2", description="d", divisions=["engineering"], tasks=[])
    assert c1.global_id != c2.global_id


def test_plan_contract_serialisation():
    contract = PlanContract(
        title="Sprint",
        description="Build sprint",
        divisions=["engineering", "sales"],
        tasks=[{"key": "val"}],
        metadata={"priority": "high"},
        source="telegram",
        channel_id="ch1",
        thread_id="t1",
    )
    data = contract.model_dump()
    assert data["title"] == "Sprint"
    assert data["metadata"]["priority"] == "high"
    assert data["thread_id"] == "t1"
