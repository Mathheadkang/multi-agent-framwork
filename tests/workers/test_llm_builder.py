"""Unit tests for LLM builder provider resolution."""
import pytest
from unittest.mock import patch, MagicMock
from app.agents.llm_builder import _resolve_order, build_llm, PROVIDERS


def test_resolve_order_no_override():
    order = _resolve_order(None)
    assert order == PROVIDERS


def test_resolve_order_with_valid_override():
    order = _resolve_order("anthropic")
    assert order[0] == "anthropic"
    assert set(order) == set(PROVIDERS)


def test_resolve_order_puts_override_first():
    order = _resolve_order("openai")
    assert order[0] == "openai"


def test_resolve_order_ignores_invalid_override():
    order = _resolve_order("invalid_provider")
    assert order == PROVIDERS


def test_build_llm_raises_when_no_keys():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = ""
        mock_settings.google_api_key = ""
        mock_settings.openai_api_key = ""

        with pytest.raises(RuntimeError, match="No LLM API key"):
            build_llm(None)


def test_build_llm_returns_none_for_nerve_with_no_keys():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = ""
        mock_settings.google_api_key = ""
        mock_settings.openai_api_key = ""

        result = build_llm(None, nerve=True)
        assert result is None


def test_build_llm_anthropic_nerve():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.google_api_key = ""
        mock_settings.openai_api_key = ""

        with patch("langchain_anthropic.ChatAnthropic") as mock_cls:
            mock_cls.return_value = MagicMock()
            build_llm("anthropic", nerve=True)

        call_kwargs = mock_cls.call_args.kwargs
        assert call_kwargs["model"] == "claude-haiku-4-5-20251001"
        assert call_kwargs["max_tokens"] == 20


def test_build_llm_anthropic_agent():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = "test-key"
        mock_settings.google_api_key = ""
        mock_settings.openai_api_key = ""

        with patch("langchain_anthropic.ChatAnthropic") as mock_cls:
            mock_cls.return_value = MagicMock()
            build_llm("anthropic", nerve=False)

        call_kwargs = mock_cls.call_args.kwargs
        assert call_kwargs["model"] == "claude-sonnet-4-6"


def test_build_llm_google_default_agent_uses_flash():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = ""
        mock_settings.google_api_key = "test-google-key"
        mock_settings.openai_api_key = ""

        with patch("langchain_google_genai.ChatGoogleGenerativeAI") as mock_cls:
            mock_cls.return_value = MagicMock()
            build_llm("google", nerve=False, agent_name="default")

        call_kwargs = mock_cls.call_args.kwargs
        assert call_kwargs["model"] == "gemini-2.5-flash"


def test_build_llm_google_non_default_agent_uses_pro():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = ""
        mock_settings.google_api_key = "test-google-key"
        mock_settings.openai_api_key = ""

        with patch("langchain_google_genai.ChatGoogleGenerativeAI") as mock_cls:
            mock_cls.return_value = MagicMock()
            build_llm("google", nerve=False, agent_name="coder")

        call_kwargs = mock_cls.call_args.kwargs
        assert call_kwargs["model"] == "gemini-2.5-pro"


def test_build_llm_falls_back_to_next_provider():
    with patch("app.agents.llm_builder.settings") as mock_settings:
        mock_settings.anthropic_api_key = ""
        mock_settings.google_api_key = "google-key"
        mock_settings.openai_api_key = ""

        with patch("langchain_google_genai.ChatGoogleGenerativeAI") as mock_cls:
            mock_cls.return_value = MagicMock()
            llm = build_llm("anthropic", nerve=False)

        assert llm is not None
        mock_cls.assert_called_once()
