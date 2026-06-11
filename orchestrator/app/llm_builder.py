"""LLM factory for the orchestrator service.

Uses the same provider-priority logic as the workers and planner services.
Provider order: google → anthropic → openai (first key found wins).
"""

from __future__ import annotations

from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from .config import settings

PROVIDERS: tuple[str, ...] = ("google", "anthropic", "openai")


def build_orchestrator_llm(*, fast: bool = False):
    """Return a LangChain chat model.

    Args:
        fast: If True, use a cheap/fast model (Flash, Haiku, gpt-4o-mini)
              for quick decomposition calls. If False, use full capability models.

    Raises:
        RuntimeError: If no LLM API key is configured.
    """
    for provider in PROVIDERS:
        llm = _try_build(provider, fast=fast)
        if llm is not None:
            return llm
    raise RuntimeError(
        "No LLM API key configured. Set ANTHROPIC_API_KEY, GOOGLE_API_KEY, or OPENAI_API_KEY."
    )


def _try_build(provider: str, *, fast: bool):
    if provider == "anthropic" and settings.anthropic_api_key:
        model = "claude-haiku-4-5-20251001" if fast else "claude-sonnet-4-6"
        return ChatAnthropic(model=model, api_key=settings.anthropic_api_key)

    if provider == "google" and settings.google_api_key:
        model = "gemini-2.0-flash" if fast else "gemini-2.5-pro"
        return ChatGoogleGenerativeAI(model=model, google_api_key=settings.google_api_key)

    if provider == "openai" and settings.openai_api_key:
        model = "gpt-4o-mini" if fast else "gpt-4o"
        return ChatOpenAI(model=model, api_key=settings.openai_api_key)

    return None
