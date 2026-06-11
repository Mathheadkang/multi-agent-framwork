"""BaseAgent ABC — every agent in the registry implements this."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession


class BaseAgent(ABC):
    # ── Required class-level metadata ──────────────────────────────────────

    #: Slug used as the agent's identifier within its division.
    #: Must be lowercase, no spaces, no slashes.
    name: str

    #: One or two sentences describing what this agent does.
    #: Fed to orchestrators when selecting an agent for a task.
    description: str

    # ── Optional metadata ───────────────────────────────────────────────────

    #: Human-friendly display name.
    display_name: str = ""

    #: Short usage hint, e.g. "/engineering/coder <task>".
    usage_hint: str = ""

    #: Division this agent belongs to, e.g. "engineering", "sales".
    #: Injected by the registry from the directory structure if not set here.
    division: str = "default"

    #: Capability tags this agent advertises, e.g. ["write_code", "run_tests"].
    #: Used by orchestrators to find the right agent for a capability requirement.
    capabilities: list[str] = []

    #: Contract types this agent can handle, e.g. ["engineering/feature_task"].
    #: Must match keys in the contracts/ library.
    supported_contracts: list[str] = []

    # ── Core interface ──────────────────────────────────────────────────────

    @abstractmethod
    async def run(
        self,
        message: str,
        session_id: str,
        history: list[dict],
        db: AsyncSession,
        progress_callback: Callable[[str], Awaitable[None]] | None = None,
    ) -> str:
        """Process a task message and return the agent's reply.

        Args:
            message:           The task description or user input.
            session_id:        Scoped to this agent+task, e.g.
                               "engineering/coder:task-uuid".
            history:           Prior turns for this session loaded from DB.
            db:                Active AsyncSession for additional DB queries.
            progress_callback: Optional async callable — call with partial output
                               strings as they are generated (for streaming to
                               Discord threads or Telegram messages).

        Returns:
            The agent's final reply string.
        """
