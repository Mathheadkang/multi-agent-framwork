"""Backend-specific tools — API scaffolding, schema generation stubs."""

from __future__ import annotations


# Placeholder: backend agent tool-use helpers.
# Implement as needed when the backend agent gains tool-use capability.


def generate_openapi_stub(title: str, version: str = "0.1.0") -> dict:
    """Return a minimal OpenAPI 3.1 skeleton."""
    raise NotImplementedError("backend_tools: generate_openapi_stub not yet implemented")


def generate_migration(table_name: str, columns: list[dict]) -> str:
    """Return an Alembic migration stub for the given table."""
    raise NotImplementedError("backend_tools: generate_migration not yet implemented")
