"""Shared LLM factory — respects per-user provider preference.

All agents and the nerve dispatcher use ``build_llm()`` so that
a user's ``/settings`` choice is applied consistently everywhere.

Provider resolution order:
    1. User's explicit preference (if key is present)
    2. Remaining providers in the default priority order (google → anthropic → openai)

This means a user can pick their preferred provider, but the system still
falls back to an available provider if the preferred key isn't configured.
"""

from __future__ import annotations

from langchain_anthropic import ChatAnthropic
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from ..config import settings

# Canonical priority order — also used as the list of valid provider names.
PROVIDERS: tuple[str, ...] = ("google", "anthropic", "openai")


def build_llm(
    provider_override: str | None = None,
    *,
    nerve: bool = False,
    agent_name: str = "default",
):
    """Return a configured LangChain chat model.

    Args:
        provider_override: One of PROVIDERS or None for automatic selection.
        nerve: If True, use the cheap/fast dispatch model instead of the
               full-capability agent model.
        agent_name: Used to select the appropriate model tier for Google/OpenAI
                    (default agent uses smaller models).

    Returns:
        A LangChain chat model, or None if nerve=True and no key is configured.

    Raises:
        RuntimeError: If nerve=False and no configured key is found.
    """
    for provider in _resolve_order(provider_override):
        llm = _try_build(provider, nerve=nerve, agent_name=agent_name)
        if llm is not None:
            return llm

    if nerve:
        return None
    raise RuntimeError(
        "No LLM API key configured. Set ANTHROPIC_API_KEY, GOOGLE_API_KEY, or OPENAI_API_KEY."
    )


def _resolve_order(provider_override: str | None) -> tuple[str, ...]:
    """Return provider names in the order to try."""
    if provider_override and provider_override in PROVIDERS:
        rest = [p for p in PROVIDERS if p != provider_override]
        return (provider_override, *rest)
    return PROVIDERS


def _try_build(provider: str, *, nerve: bool, agent_name: str):
    """Try to build a model for one provider. Returns None if key is missing."""
    if provider == "anthropic" and settings.anthropic_api_key:
        if nerve:
            return ChatAnthropic(
                model="claude-haiku-4-5-20251001",
                api_key=settings.anthropic_api_key,
                max_tokens=20,
            )
        return ChatAnthropic(
            model="claude-sonnet-4-6",
            api_key=settings.anthropic_api_key,
        )

    if provider == "google" and settings.google_api_key:
        if nerve:
            return ChatGoogleGenerativeAI(
                model="gemini-2.0-flash",
                google_api_key=settings.google_api_key,
                max_output_tokens=20,
            )
        model = "gemini-2.5-flash" if agent_name == "default" else "gemini-2.5-pro"
        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=settings.google_api_key,
        )

    if provider == "openai" and settings.openai_api_key:
        if nerve:
            return ChatOpenAI(
                model="gpt-4o-mini",
                api_key=settings.openai_api_key,
                max_tokens=20,
            )
        model = "gpt-4o-mini" if agent_name == "default" else "gpt-4o"
        return ChatOpenAI(model=model, api_key=settings.openai_api_key)

    return None
