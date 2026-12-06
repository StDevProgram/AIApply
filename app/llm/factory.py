"""Factory for selecting the configured LLM provider."""

from __future__ import annotations

from app.config import Settings
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.base import LLMError, LLMProvider
from app.llm.gemini_provider import GeminiProvider
from app.llm.openai_compat import OpenAICompatibleProvider


def get_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured interchangeable LLM provider."""
    provider = (settings.llm_provider or "antigravity").strip().lower()
    if provider == "antigravity":
        raise LLMError(
            "LLM_PROVIDER is set to 'antigravity' (Chat Mode). "
            "Use the Antigravity skill / `cli.py agent-fetch` workflow, "
            "or set LLM_PROVIDER to gemini/openai/anthropic/ollama for standalone API calls."
        )
    if provider == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
        )
    if provider == "openai":
        return OpenAICompatibleProvider(
            base_url=settings.openai_base_url,
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            provider_name="openai",
        )
    if provider == "ollama":
        return OpenAICompatibleProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            api_key="ollama",
            provider_name="ollama",
        )
    if provider == "anthropic":
        return AnthropicProvider(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
        )
    raise LLMError(f"Unsupported LLM_PROVIDER: {provider}")
