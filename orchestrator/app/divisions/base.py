"""DivisionOrchestrator ABC.

Every division (engineering, sales, …) implements this interface. The global
orchestrator calls these methods — it never dispatches tasks directly.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import DivisionCapabilities, DivisionTaskDescription


class DivisionOrchestrator(ABC):
    #: Must match the division name used in agent directories and PlanContract.
    division: str = ""

    @abstractmethod
    async def get_agent_capabilities(self) -> DivisionCapabilities:
        """Return a snapshot of available agents and their capabilities.

        Called by GlobalOrchestrator when building the LLM decomposition prompt.
        Implementations should call GET workers:8001/agents?division={self.division}.
        """
        ...

    @abstractmethod
    async def decompose(
        self,
        task_desc: DivisionTaskDescription,
        plan_context: str,
    ) -> list[dict]:
        """Break a DivisionTaskDescription into concrete TaskContract dicts.

        Returns a list of TaskContract-compatible dicts ready to POST to workers.
        """
        ...

    @abstractmethod
    async def dispatch(self, contracts: list[dict]) -> list[str]:
        """POST each contract to the workers service.

        Returns a list of task_id strings for tracking.
        """
        ...
