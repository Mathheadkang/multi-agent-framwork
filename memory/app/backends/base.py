"""MemoryBackend ABC — any storage backend must implement this interface.

Swap backends by changing the concrete class in memory/app/main.py:
    backend: MemoryBackend = PostgresJsonBackend(database_url=settings.database_url)
    # later:
    backend: MemoryBackend = PgVectorBackend(database_url=..., embedder=embedder)
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import MemoryQuery, MemoryRecord, MemoryRetrieveResponse


class MemoryBackend(ABC):

    @abstractmethod
    async def store(self, record: MemoryRecord) -> str:
        """Persist a memory record. Returns the assigned record_id."""
        ...

    @abstractmethod
    async def retrieve(self, query: MemoryQuery) -> MemoryRetrieveResponse:
        """Retrieve top-k relevant records matching the query."""
        ...

    @abstractmethod
    async def delete(self, record_id: str) -> bool:
        """Delete a record by ID. Returns True if deleted, False if not found."""
        ...

    @abstractmethod
    async def delete_by_task(self, task_id: str) -> int:
        """Delete all records for a given task_id. Returns count deleted."""
        ...

    @abstractmethod
    async def health(self) -> dict:
        """Return backend health info, e.g. {"backend": "postgres_json", "status": "ok"}."""
        ...
