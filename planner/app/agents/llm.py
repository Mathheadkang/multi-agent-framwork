"""LLM factory for planner agents."""

from __future__ import annotations

import logging
from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from ..config import settings

logger = logging.getLogger(__name__)


class _FailoverChatModel:
    """Minimal wrapper that retries .ainvoke() across multiple providers."""

    def __init__(self, models: list[tuple[str, Any]]) -> None:
        self._models = models

    async def ainvoke(self, messages: Any) -> Any:
        last_exc: Exception | None = None
        for name, model in self._models:
            try:
                return await model.ainvoke(messages)
            except Exception as exc:  # pragma: no cover - external provider behavior
                last_exc = exc
                logger.warning("Planner LLM provider '%s' failed: %s", name, exc)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("No planner LLM providers available")


def build_planner_llm(*, fast: bool = False):
    """Build a LangChain chat model for planner use.

    Args:
        fast: If True, use a faster/cheaper model (for reviewer, teacher).
              If False, use the capable model (for PlannerAgent).
    """
    models: list[tuple[str, Any]] = []

    if settings.google_api_key:
        model = "gemini-2.0-flash" if fast else "gemini-2.5-pro"
        models.append(
            (
                "google",
                ChatGoogleGenerativeAI(model=model, google_api_key=settings.google_api_key),
            )
        )

    if settings.anthropic_api_key:
        model = "claude-haiku-4-5-20251001" if fast else "claude-sonnet-4-6"
        models.append(("anthropic", ChatAnthropic(model=model, api_key=settings.anthropic_api_key)))

    if settings.openai_api_key:
        model = "gpt-4o-mini" if fast else "gpt-4o"
        models.append(("openai", ChatOpenAI(model=model, api_key=settings.openai_api_key)))

    if models:
        return _FailoverChatModel(models)

    raise RuntimeError(
        "No LLM API key configured for planner service. "
        "Set ANTHROPIC_API_KEY, GOOGLE_API_KEY, or OPENAI_API_KEY."
    )
