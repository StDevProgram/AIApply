"""Anthropic Claude Messages API provider using httpx."""

from __future__ import annotations

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from app.llm.base import LLMError, LLMProvider


class AnthropicProvider(LLMProvider):
    provider_name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str = "claude-3-5-sonnet-latest",
        timeout: float = 90.0,
    ) -> None:
        if not api_key:
            raise LLMError(
                "ANTHROPIC_API_KEY is missing. Set it in .env or switch LLM_PROVIDER."
            )
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                "https://api.anthropic.com/v1/messages", headers=headers, json=payload
            )
            if resp.status_code >= 400:
                raise LLMError(
                    f"Anthropic API error {resp.status_code}: {resp.text[:300]}"
                )
            data = resp.json()

        blocks = data.get("content") or []
        text_parts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
        combined = "\n".join(text_parts).strip()
        if not combined:
            raise LLMError("Anthropic returned empty content.")
        return combined
