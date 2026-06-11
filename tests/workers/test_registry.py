"""Unit tests for the division-aware agent registry."""
import os
import sys
import importlib
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from app.agents.registry import (
    _iter_agent_specs,
    find_by_capability,
    find_by_contract,
    get_agent,
    list_agents,
    list_divisions,
    agents_for_division,
)
from app.agents.base import BaseAgent


# ── Helpers to create stub agents ────────────────────────────────────────────

def _make_agent(
    name: str,
    division: str = "default",
    capabilities: list | None = None,
    supported_contracts: list | None = None,
) -> BaseAgent:
    class StubAgent(BaseAgent):
        async def run(self, message, session_id, history, db, progress_callback=None):
            return "ok"

    agent = StubAgent.__new__(StubAgent)
    agent.name = name
    agent.division = division
    agent.description = f"stub {name}"
    agent.display_name = name.title()
    agent.usage_hint = f"/{name}"
    agent.capabilities = capabilities or []
    agent.supported_contracts = supported_contracts or []
    return agent


# ── Registry population helper ────────────────────────────────────────────────

def _populate_registry(agents: list) -> dict:
    """Build a registry dict from a list of stub agents."""
    reg: dict = {}
    for a in agents:
        key = f"{a.division}/{a.name}" if a.division != "default" else a.name
        reg[key] = a
    return reg


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_find_by_capability_matches():
    coder = _make_agent("coder", "engineering", capabilities=["write_code", "run_tests"])
    reviewer = _make_agent("reviewer", "engineering", capabilities=["run_tests", "review_code"])
    reg = _populate_registry([coder, reviewer])

    with patch("app.agents.registry._registry", reg):
        matches = find_by_capability("run_tests")
    assert len(matches) == 2
    names = {a.name for a in matches}
    assert names == {"coder", "reviewer"}


def test_find_by_capability_no_match():
    coder = _make_agent("coder", "engineering", capabilities=["write_code"])
    reg = _populate_registry([coder])

    with patch("app.agents.registry._registry", reg):
        matches = find_by_capability("deploy")
    assert matches == []


def test_find_by_contract_matches():
    coder = _make_agent(
        "coder", "engineering",
        supported_contracts=["engineering/feature_task", "engineering/bug_fix"]
    )
    reg = _populate_registry([coder])

    with patch("app.agents.registry._registry", reg):
        matches = find_by_contract("engineering/feature_task")
    assert len(matches) == 1
    assert matches[0].name == "coder"


def test_find_by_contract_no_match():
    coder = _make_agent("coder", "engineering", supported_contracts=["engineering/feature_task"])
    reg = _populate_registry([coder])

    with patch("app.agents.registry._registry", reg):
        matches = find_by_contract("sales/outreach")
    assert matches == []


def test_list_divisions():
    coder = _make_agent("coder", "engineering")
    closer = _make_agent("closer", "sales")
    default = _make_agent("default")
    reg = _populate_registry([coder, closer, default])

    with patch("app.agents.registry._registry", reg):
        divs = list_divisions()
    assert "engineering" in divs
    assert "sales" in divs
    assert "default" in divs


def test_agents_for_division():
    coder = _make_agent("coder", "engineering")
    tester = _make_agent("tester", "engineering")
    closer = _make_agent("closer", "sales")
    reg = _populate_registry([coder, tester, closer])

    with patch("app.agents.registry._registry", reg):
        eng_agents = agents_for_division("engineering")
    assert len(eng_agents) == 2
    names = {a.name for a in eng_agents}
    assert names == {"coder", "tester"}


def test_get_agent_by_key():
    coder = _make_agent("coder", "engineering")
    reg = _populate_registry([coder])

    with patch("app.agents.registry._registry", reg):
        agent = get_agent("engineering/coder")
    assert agent is not None
    assert agent.name == "coder"


def test_get_agent_missing():
    with patch("app.agents.registry._registry", {}):
        agent = get_agent("engineering/nonexistent")
    assert agent is None


def test_list_agents_sorted():
    b = _make_agent("b_agent", "engineering")
    a = _make_agent("a_agent", "engineering")
    reg = _populate_registry([b, a])

    with patch("app.agents.registry._registry", reg):
        agents = list_agents()
    assert agents[0].name == "a_agent"
    assert agents[1].name == "b_agent"
