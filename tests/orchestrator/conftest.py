"""Orchestrator test fixtures — in-memory SQLite database."""
import os

# Must be set before any app imports
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("GATEWAY_URL", "http://localhost:8000")
os.environ.setdefault("WORKERS_URL", "http://localhost:8001")

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.store import Base


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(db_engine):
    Session = async_sessionmaker(db_engine, expire_on_commit=False)
    async with Session() as session:
        yield session
