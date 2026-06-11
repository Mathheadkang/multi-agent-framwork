"""Mount all adapter webhook routes."""

from __future__ import annotations

from fastapi import FastAPI

from ..adapters.base import ChannelAdapter


def mount_adapters(app: FastAPI, adapters: list[ChannelAdapter]) -> None:
    for adapter in adapters:
        app.include_router(adapter.get_router())
