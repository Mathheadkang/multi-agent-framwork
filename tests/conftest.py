"""Root conftest — shared pytest configuration."""
import pytest


# Use asyncio as the default event loop for all async tests
pytest_plugins = ("pytest_asyncio",)
