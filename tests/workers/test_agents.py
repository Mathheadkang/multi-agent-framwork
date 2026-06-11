"""Integration test: verify the four real agents are discovered by the registry."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("GATEWAY_URL", "http://localhost:8000")
os.environ.setdefault("ANTHROPIC_API_KEY", "")
os.environ.setdefault("GOOGLE_API_KEY", "")
os.environ.setdefault("OPENAI_API_KEY", "")

import pytest
from app.agents import registry


@pytest.fixture(autouse=True)
def loaded_registry():
    registry.load()
    yield


def test_registry_discovers_four_agents():
    agents = registry.list_agents()
    assert len(agents) == 4, f"Expected 4 agents, got {len(agents)}: {[a.name for a in agents]}"


def test_registry_has_backend_agent():
    agent = registry.get_agent("engineering/backend")
    assert agent is not None
    assert agent.name == "backend"
    assert agent.division == "engineering"


def test_registry_has_frontend_agent():
    agent = registry.get_agent("engineering/frontend")
    assert agent is not None
    assert agent.name == "frontend"
    assert agent.division == "engineering"


def test_registry_has_growth_agent():
    agent = registry.get_agent("sales/growth")
    assert agent is not None
    assert agent.name == "growth"
    assert agent.division == "sales"


def test_registry_has_outreach_agent():
    agent = registry.get_agent("sales/outreach")
    assert agent is not None
    assert agent.name == "outreach"
    assert agent.division == "sales"


def test_find_by_capability_build_backend_api():
    matches = registry.find_by_capability("build_backend_api")
    names = {a.name for a in matches}
    assert "backend" in names


def test_find_by_capability_build_frontend():
    matches = registry.find_by_capability("build_frontend")
    names = {a.name for a in matches}
    assert "frontend" in names


def test_find_by_capability_growth_strategy():
    matches = registry.find_by_capability("growth_strategy")
    names = {a.name for a in matches}
    assert "growth" in names


def test_find_by_capability_outreach_campaign():
    matches = registry.find_by_capability("outreach_campaign")
    names = {a.name for a in matches}
    assert "outreach" in names


def test_find_by_contract_engineering_feature_task():
    matches = registry.find_by_contract("engineering.feature_task")
    names = {a.name for a in matches}
    assert "backend" in names
    assert "frontend" in names


def test_agents_for_engineering_division():
    agents = registry.agents_for_division("engineering")
    names = {a.name for a in agents}
    assert names == {"backend", "frontend"}


def test_agents_for_sales_division():
    agents = registry.agents_for_division("sales")
    names = {a.name for a in agents}
    assert names == {"growth", "outreach"}


def test_list_divisions_includes_engineering_and_sales():
    divs = registry.list_divisions()
    assert "engineering" in divs
    assert "sales" in divs
