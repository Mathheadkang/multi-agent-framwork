"""Abstract base class for channel adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from fastapi import APIRouter, Request

from ..models import EventEnvelope


class ChannelAdapter(ABC):
    """Each platform adapter mounts its own webhook routes and normalises payloads."""

    @property
    @abstractmethod
    def source_name(self) -> str:
        """EventSource string identifier (e.g. 'telegram')."""

    @abstractmethod
    def get_router(self) -> APIRouter:
        """Return an APIRouter with all webhook endpoints for this adapter."""

    @abstractmethod
    async def parse_inbound(self, request: Request) -> list[EventEnvelope]:
        """Normalise a raw inbound request into EventEnvelopes."""

    @abstractmethod
    async def send_message(
        self, channel_id: str, text: str, **kwargs: Any
    ) -> bool:
        """Send a message to the given channel. Returns True on success."""

    async def setup(self) -> None:
        """Optional startup hook (e.g. webhook registration). No-op by default."""

    async def shutdown(self) -> None:
        """Optional shutdown hook (e.g. closing clients/tasks). No-op by default."""
