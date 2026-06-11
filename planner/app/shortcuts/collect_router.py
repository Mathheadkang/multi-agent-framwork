"""CollectRouter — fast LLM router that maps a user description to a collection shortcut.

Given a free-form description like "I want to track competitor reviews on Reddit",
this router selects the best matching collect_*.json shortcut template,
or returns None if no template is a close match.
"""

from __future__ import annotations

import json
import logging
import pathlib

from langchain_core.messages import HumanMessage, SystemMessage

logger = logging.getLogger(__name__)

_SHORTCUTS_DIR = pathlib.Path(__file__).parent / "shortcuts_json"

_ROUTER_SYSTEM = """\
You are a routing assistant. Given a user description of a data collection task,
select the best matching collection template from the list below.

Reply with ONLY the template name (exactly as shown), or "none" if no template is a close match.
Do not explain your choice.
"""


def _load_collect_shortcuts() -> dict[str, dict]:
    """Load all collect_*.json shortcuts from the shortcuts directory."""
    shortcuts: dict[str, dict] = {}
    for path in sorted(_SHORTCUTS_DIR.glob("collect_*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            name = data.get("name") or path.stem
            shortcuts[name] = data
        except Exception as exc:
            logger.warning("Failed to load shortcut %s: %s", path.name, exc)
    return shortcuts


async def route_collect(description: str, llm) -> tuple[str | None, str]:
    """Match a user description to the best collect shortcut.

    Args:
        description: Free-form user text describing what they want to collect.
        llm: A LangChain chat model instance (fast/cheap model recommended).

    Returns:
        (shortcut_name, reason) where shortcut_name is the JSON 'name' field
        of the matched template, or None if no close match.
    """
    if not description or not description.strip():
        return None, "no description provided"

    shortcuts = _load_collect_shortcuts()
    if not shortcuts:
        return None, "no collection shortcuts available"

    # Build the options list for the LLM
    options_lines = []
    for name, data in shortcuts.items():
        display = data.get("display_name", name)
        desc = data.get("description", "")
        options_lines.append(f"- {name}: {display} — {desc}")

    options_text = "\n".join(options_lines)
    user_message = (
        f"Available templates:\n{options_text}\n\n"
        f"User description: {description.strip()}"
    )

    try:
        messages = [
            SystemMessage(content=_ROUTER_SYSTEM),
            HumanMessage(content=user_message),
        ]
        response = await llm.ainvoke(messages)
        result = response.content.strip().lower()

        if result == "none" or not result:
            return None, "no close match found"

        # Validate it's an actual shortcut name
        if result in shortcuts:
            display = shortcuts[result].get("display_name", result)
            return result, f"matched '{display}'"

        # Fuzzy check: LLM may have returned a partial name
        for name in shortcuts:
            if result in name or name in result:
                display = shortcuts[name].get("display_name", name)
                return name, f"matched '{display}' (partial)"

        return None, f"LLM returned unknown shortcut '{result}'"

    except Exception as exc:
        logger.warning("CollectRouter LLM call failed: %s", exc)
        return None, f"routing failed: {exc}"


def get_shortcut_context(shortcut_name: str) -> str:
    """Return a human-readable summary of a shortcut for use as CollectAgent context."""
    shortcuts = _load_collect_shortcuts()
    data = shortcuts.get(shortcut_name)
    if not data:
        return ""

    lines = [
        f"Template: {data.get('display_name', shortcut_name)}",
        f"Goal: {data.get('goal', '')}",
        f"Suggested divisions: {', '.join(data.get('divisions', []))}",
    ]

    hints = data.get("hints", {})
    if hints.get("sources"):
        lines.append(f"Common sources: {', '.join(hints['sources'])}")
    if hints.get("parameters"):
        lines.append(f"Key parameters: {', '.join(hints['parameters'])}")

    steps = data.get("steps", [])
    if steps:
        lines.append("\nSuggested steps to cover:")
        for step in steps:
            lines.append(f"  - {step}")

    return "\n".join(lines)
