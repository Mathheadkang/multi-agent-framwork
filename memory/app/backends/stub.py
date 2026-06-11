"""Stub memory backend — no-op, logs every call.

Used during early wiring / in environments where the DB is not yet available.
Switch to PostgresJsonBackend once the DB is ready.
"""

from __future__ import annotations

import logging

from .base import MemoryBackend
from ..models import MemoryQuery, MemoryRecord, MemoryRetrieveResponse

logger = logging.getLogger(__name__)


class StubMemoryBackend(MemoryBackend):

    async def store(self, record: MemoryRecord) -> str:
        logger.info(
            "[StubMemory] store tier=%s agent=%s task=%s record_id=%s tags=%s",
            record.tier, record.agent_id, record.task_id, record.record_id, record.tags,
        )
        return record.record_id

    async def retrieve(self, query: MemoryQuery) -> MemoryRetrieveResponse:
        logger.info(
            "[StubMemory] retrieve q=%r tier=%s agent=%s tags=%s top_k=%d",
            query.query_text, query.tier, query.agent_id, query.tags, query.top_k,
        )
        return MemoryRetrieveResponse(
            results=[],
            query_text=query.query_text,
            total_found=0,
        )

    async def delete(self, record_id: str) -> bool:
        logger.info("[StubMemory] delete record_id=%s", record_id)
        return False

    async def delete_by_task(self, task_id: str) -> int:
        logger.info("[StubMemory] delete_by_task task_id=%s", task_id)
        return 0

    async def health(self) -> dict:
        return {"backend": "stub", "status": "ok"}
