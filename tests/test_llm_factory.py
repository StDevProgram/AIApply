"""Tests for interchangeable LLM factory and structured JSON retry logic."""

from __future__ import annotations

from pydantic import BaseModel
import pytest

from app.config import Settings
from app.llm import (
    AnthropicProvider,
    GeminiProvider,
    LLMError,
    LLMProvider,
    OpenAICompatibleProvider,
    get_llm_provider,
)


class _DummySchema(BaseModel):
    score: float
    label: str


class _FlakyStructuredLLM(LLMProvider):
    provider_name = "dummy"

    def __init__(self) -> None:
        self.calls = 0

    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        self.calls += 1
        if self.calls == 1:
            # First attempt returns malformed JSON
            return "```json\n{not valid json\n```"
        # Second attempt returns fenced valid JSON
        return '```json\n{"score": 4.5, "label": "great"}\n```'


def test_llm_factory_switches_providers(tmp_path) -> None:
    base = dict(
        base_dir=tmp_path,
        data_dir=tmp_path / "data",
        output_dir=tmp_path / "output",
        resumes_dir=tmp_path / "output" / "resumes",
        db_path=tmp_path / "data" / "test.db",
    )

    s_gem = Settings(**base, llm_provider="gemini", gemini_api_key="gem-key")
    assert isinstance(get_llm_provider(s_gem), GeminiProvider)

    s_oai = Settings(**base, llm_provider="openai", openai_api_key="oai-key")
    oai = get_llm_provider(s_oai)
    assert isinstance(oai, OpenAICompatibleProvider)
    assert oai.provider_name == "openai"

    s_oll = Settings(**base, llm_provider="ollama")
    oll = get_llm_provider(s_oll)
    assert isinstance(oll, OpenAICompatibleProvider)
    assert oll.provider_name == "ollama"

    s_ant = Settings(**base, llm_provider="anthropic", anthropic_api_key="ant-key")
    assert isinstance(get_llm_provider(s_ant), AnthropicProvider)

    s_agy = Settings(**base, llm_provider="antigravity")
    with pytest.raises(LLMError, match="Antigravity"):
        get_llm_provider(s_agy)


def test_generate_structured_strips_fences_and_retries_once() -> None:
    llm = _FlakyStructuredLLM()
    parsed = llm.generate_structured("sys", "usr", _DummySchema)
    assert llm.calls == 2
    assert parsed.score == 4.5
    assert parsed.label == "great"
