"""DivisionOrchestrator registry.

Explicit (not auto-discovered) to avoid side-effects at import time.
Call build_default_registry() once at application startup.
"""

from __future__ import annotations

from .divisions.base import DivisionOrchestrator
from .divisions.data import DataOrchestrator
from .divisions.engineering import EngineeringOrchestrator
from .divisions.market import MarketOrchestrator
from .divisions.sales import SalesOrchestrator

_registry: dict[str, DivisionOrchestrator] = {}


def build_default_registry() -> dict[str, DivisionOrchestrator]:
    """Instantiate and register all known division orchestrators."""
    global _registry
    _registry = {
        "engineering": EngineeringOrchestrator(),
        "sales": SalesOrchestrator(),
        "market": MarketOrchestrator(),
        "data": DataOrchestrator(),
    }
    return _registry


def get_registry() -> dict[str, DivisionOrchestrator]:
    """Return the full registry keyed by division name."""
    return _registry


def get_division(name: str) -> DivisionOrchestrator | None:
    """Look up a division orchestrator by name."""
    return _registry.get(name)
