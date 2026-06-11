"""Pre-built shortcut templates for common planning workflows.

Each shortcut is a dictionary that can be merged into a planning session
to pre-populate the goal, divisions, steps, and acceptance criteria.

Usage:
    from planner.app.shortcuts.templates import get_shortcut, list_shortcuts

    template = get_shortcut("mvp")
    # → {"title": "...", "goal": "...", "divisions": [...], "steps": [...], ...}
"""

from __future__ import annotations

_SHORTCUTS: dict[str, dict] = {
    "mvp": {
        "title": "Build an MVP",
        "trigger": "/mvp",
        "description": "Launch a minimal viable product end-to-end",
        "goal": "Design, build, and ship an MVP that validates the core value proposition.",
        "divisions": ["engineering", "sales"],
        "steps": [
            "Define the core problem and target user",
            "Design the minimal feature set",
            "Set up repository and development environment",
            "Implement core backend logic",
            "Implement minimal frontend/UI",
            "Write basic tests",
            "Deploy to staging environment",
            "Prepare launch messaging and outreach",
            "Gather initial user feedback",
        ],
        "acceptance_criteria": [
            "Core user flow works end-to-end",
            "Deployed and accessible",
            "At least 3 potential users contacted",
        ],
        "context": {
            "shortcut": "mvp",
            "phase": "discovery",
        },
    },

    "launch": {
        "title": "Product Launch",
        "trigger": "/launch",
        "description": "Plan and execute a product launch campaign",
        "goal": "Coordinate a successful product launch with technical and marketing readiness.",
        "divisions": ["engineering", "sales"],
        "steps": [
            "Confirm feature freeze and release branch",
            "Run full regression tests",
            "Write release notes",
            "Prepare landing page / product description",
            "Draft press release and outreach emails",
            "Schedule launch date announcement",
            "Monitor post-launch metrics",
        ],
        "acceptance_criteria": [
            "No critical bugs open",
            "Outreach sent to at least 10 prospects",
            "Metrics dashboard set up",
        ],
        "context": {
            "shortcut": "launch",
            "phase": "launch",
        },
    },

    "api": {
        "title": "Build an API",
        "trigger": "/api",
        "description": "Design and implement a new API endpoint or service",
        "goal": "Design, implement, document, and test a new API.",
        "divisions": ["engineering"],
        "steps": [
            "Define API contract (request/response schemas)",
            "Implement endpoint logic",
            "Add authentication and authorization",
            "Write unit and integration tests",
            "Generate OpenAPI documentation",
            "Deploy and verify in staging",
        ],
        "acceptance_criteria": [
            "All tests pass",
            "OpenAPI spec generated",
            "Authentication works correctly",
            "No sensitive data exposed",
        ],
        "context": {
            "shortcut": "api",
            "phase": "development",
            "required_capabilities": ["write_code", "run_tests"],
        },
    },

    "research": {
        "title": "Research Task",
        "trigger": "/research",
        "description": "Deep research on a topic with structured output",
        "goal": "Conduct structured research and produce a summary report.",
        "divisions": ["engineering"],
        "steps": [
            "Clarify the research question and scope",
            "Survey existing solutions and prior art",
            "Identify key tradeoffs",
            "Draft findings summary",
            "Present recommendations",
        ],
        "acceptance_criteria": [
            "Research question answered",
            "At least 3 alternatives compared",
            "Recommendation with rationale provided",
        ],
        "context": {
            "shortcut": "research",
            "phase": "discovery",
        },
    },
}


def list_shortcuts() -> list[dict]:
    """Return all shortcut templates with their trigger and description."""
    return [
        {"trigger": v["trigger"], "title": v["title"], "description": v["description"]}
        for v in _SHORTCUTS.values()
    ]


def get_shortcut(name: str) -> dict | None:
    """Return a shortcut template by name (e.g. 'mvp') or trigger (e.g. '/mvp')."""
    key = name.lstrip("/").lower()
    return _SHORTCUTS.get(key)
