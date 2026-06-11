"""Outreach-specific tools — sequence and template stubs."""

from __future__ import annotations


# Placeholder: outreach specialist tool-use helpers.
# Implement as needed when the outreach agent gains tool-use capability.


def render_template(template: str, variables: dict) -> str:
    """Substitute {{variable}} placeholders in a template string."""
    result = template
    for key, value in variables.items():
        result = result.replace("{{" + key + "}}", str(value))
    return result


def validate_sequence(steps: list[dict]) -> list[str]:
    """Return a list of validation warnings for an outreach sequence."""
    raise NotImplementedError("outreach_tools: validate_sequence not yet implemented")
