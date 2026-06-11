"""Agent registry — auto-discovers agents from flat and division subdirectories.

Supported layouts:
  agents/{name}/agent.py            (flat, division="default")
  agents/{division}/{name}/agent.py (division-aware)

Both layouts may coexist.  The registry key for each agent is:
  "{division}/{name}"  for division agents
  "{name}"             for flat agents (division stored as "default")
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Iterator

from .base import BaseAgent

logger = logging.getLogger(__name__)

# Populated at startup by load()
_registry: dict[str, BaseAgent] = {}


# ── Discovery ─────────────────────────────────────────────────────────────────

def _iter_agent_specs() -> Iterator[tuple[str, str, str]]:
    """Yield (module_path, division, name) for every agent.py found.

    Flat layout:      agents/{name}/agent.py
    Division layout:  agents/{division}/{name}/agent.py

    A flat agent is one whose *direct* subdirectory contains agent.py.
    A division agent is one whose subdirectory contains *another* subdirectory
    that contains agent.py.
    """
    agents_dir = Path(__file__).parent

    for child in sorted(agents_dir.iterdir()):
        if not child.is_dir() or child.name.startswith("_"):
            continue

        flat_agent = child / "agent.py"
        if flat_agent.exists():
            # Flat layout
            yield (f"app.agents.{child.name}.agent", "default", child.name)
            continue

        # Division layout — child is the division directory
        division = child.name
        for sub in sorted(child.iterdir()):
            if not sub.is_dir() or sub.name.startswith("_"):
                continue
            agent_file = sub / "agent.py"
            if agent_file.exists():
                yield (
                    f"app.agents.{division}.{sub.name}.agent",
                    division,
                    sub.name,
                )


def _load_agents() -> dict[str, BaseAgent]:
    registry: dict[str, BaseAgent] = {}

    for module_path, division, name in _iter_agent_specs():
        try:
            mod = importlib.import_module(module_path)
        except Exception as exc:
            logger.error("Failed to import agent module %s: %s", module_path, exc)
            continue

        agent_cls = getattr(mod, "Agent", None)
        if agent_cls is None:
            logger.warning("Module %s has no 'Agent' class — skipping", module_path)
            continue
        if not (isinstance(agent_cls, type) and issubclass(agent_cls, BaseAgent)):
            logger.warning(
                "Module %s 'Agent' class does not subclass BaseAgent — skipping",
                module_path,
            )
            continue

        try:
            instance: BaseAgent = agent_cls()
        except Exception as exc:
            logger.error("Failed to instantiate Agent from %s: %s", module_path, exc)
            continue

        if not instance.name:
            logger.warning("Agent from %s has no name — skipping", module_path)
            continue

        # Inject division from directory structure if not set on the class
        if not instance.division:
            instance.division = division

        # Registry key: "division/name" for division agents, plain "name" for flat
        key = f"{instance.division}/{instance.name}" if instance.division != "default" else instance.name
        registry[key] = instance
        logger.info(
            "Loaded agent: %s (division=%s display=%s)",
            key,
            instance.division,
            instance.display_name or instance.name,
        )

    return registry


# ── Public API ────────────────────────────────────────────────────────────────

def get_registry() -> dict[str, BaseAgent]:
    """Return the full loaded registry keyed by agent slug."""
    return _registry


def get_agent(key: str) -> BaseAgent | None:
    """Look up by full key (e.g. 'engineering/coder' or 'default')."""
    return _registry.get(key)


def list_agents() -> list[BaseAgent]:
    """All loaded agents sorted by key."""
    return sorted(_registry.values(), key=lambda a: a.name)


def list_divisions() -> list[str]:
    """Sorted list of unique division names."""
    return sorted({a.division for a in _registry.values() if a.division})


def agents_for_division(division: str) -> list[BaseAgent]:
    """Return all agents belonging to a given division."""
    return [a for a in _registry.values() if a.division == division]


def find_by_capability(capability: str) -> list[BaseAgent]:
    """Return agents whose capabilities list contains the given capability."""
    return [a for a in _registry.values() if capability in (a.capabilities or [])]


def find_by_contract(contract_type: str) -> list[BaseAgent]:
    """Return agents that declare support for the given contract type."""
    return [
        a for a in _registry.values()
        if contract_type in (a.supported_contracts or [])
    ]


def load() -> None:
    """Discover and load all agents. Call once at application startup."""
    global _registry
    _registry = _load_agents()
    logger.info(
        "Agent registry loaded: %d agents across divisions: %s",
        len(_registry),
        list_divisions(),
    )
