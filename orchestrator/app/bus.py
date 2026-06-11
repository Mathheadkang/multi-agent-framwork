"""Internal asyncio pub/sub task bus.

Used by GlobalOrchestrator to track fan-in completion signals across division
tasks that have dependency relationships.

Usage:
    q = task_bus.subscribe()
    task_bus.publish(TaskBusEvent(...))   # from any coroutine
    event = await q.get()
    task_bus.unsubscribe(q)
"""

from __future__ import annotations

import asyncio

from .models import TaskBusEvent


class TaskBus:
    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[TaskBusEvent]] = []

    def subscribe(self) -> asyncio.Queue[TaskBusEvent]:
        """Register a new subscriber. Returns the queue to read from."""
        q: asyncio.Queue[TaskBusEvent] = asyncio.Queue()
        self._subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[TaskBusEvent]) -> None:
        """Remove a subscriber queue."""
        try:
            self._subscribers.remove(q)
        except ValueError:
            pass

    async def publish(self, event: TaskBusEvent) -> None:
        """Broadcast an event to all subscribers."""
        for q in list(self._subscribers):
            await q.put(event)


# Module-level singleton — import and use directly
task_bus = TaskBus()
