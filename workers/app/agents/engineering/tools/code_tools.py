"""Shared engineering tools — file I/O helpers, linting stubs."""

from __future__ import annotations


# Placeholder: file scaffolding helpers used by both frontend and backend agents.
# Implement as needed when agents gain tool-use capability.


def scaffold_file(path: str, content: str) -> dict:
    """Write content to path and return status."""
    raise NotImplementedError("code_tools: scaffold_file not yet implemented")


def run_linter(path: str) -> dict:
    """Run a linter on the given file and return findings."""
    raise NotImplementedError("code_tools: run_linter not yet implemented")
