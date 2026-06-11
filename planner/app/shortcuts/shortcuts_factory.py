"""Shortcut factory — loads Shortcut definitions from JSON files.

Adding a new shortcut:
    1. Drop a new .json file in shortcuts_json/
    2. The file must match the Shortcut schema (see planner.app.models.Shortcut)
    3. Restart the service (or call _load_all.cache_clear() in tests)

No code changes needed.
"""

from __future__ import annotations

import json
import logging
import pathlib
from functools import lru_cache

from ..models import Shortcut

_DATA_DIR = pathlib.Path(__file__).parent / "shortcuts_json"


@lru_cache(maxsize=1)
def _load_all() -> dict[str, Shortcut]:
    shortcuts: dict[str, Shortcut] = {}
    for path in sorted(_DATA_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            shortcut = Shortcut(**data)
            shortcuts[shortcut.trigger.lstrip("/")] = shortcut
        except Exception as exc:
            logging.getLogger(__name__).error(
                "Failed to load shortcut from %s: %s", path.name, exc
            )
    return shortcuts


def list_shortcuts() -> list[Shortcut]:
    """Return all loaded shortcuts, sorted by trigger."""
    return list(_load_all().values())


def get_shortcut(name: str) -> Shortcut | None:
    """Return a shortcut by name (e.g. 'mvp') or trigger (e.g. '/mvp').

    Returns None if not found (matches the previous templates.py behaviour).
    """
    return _load_all().get(name.lstrip("/").lower())
