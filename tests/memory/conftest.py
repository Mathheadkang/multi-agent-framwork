"""Memory service test fixtures."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.backends.postgres_json import Base, PostgresJsonBackend


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def pg_backend(db_engine):
    """PostgresJsonBackend wired to an in-memory SQLite engine (no init() call needed)."""
    b = PostgresJsonBackend.__new__(PostgresJsonBackend)
    b._engine = db_engine
    b._session = async_sessionmaker(db_engine, expire_on_commit=False)
    yield b
