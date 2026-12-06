"""OpenAI and Ollama-compatible Chat Completions provider using httpx."""

from __future__ import annotations

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from app.llm.base import LLMError, LLMProvider


class OpenAICompatibleProvider(LLMProvider):
    """Works with OpenAI, Ollama (/v1), OpenRouter, Groq, and LM Studio."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        provider_name: str = "openai",
        timeout: float = 90.0,
    ) -> None:
        self.provider_name = provider_name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

        if provider_name == "openai" and not api_key:
            raise LLMError(
                "OPENAI_API_KEY is missing. Set it in .env or switch LLM_PROVIDER."
            )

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
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload: dict = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = f"{self.base_url}/chat/completions"
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise LLMError(
                    f"{self.provider_name} API error {resp.status_code}: {resp.text[:300]}"
                )
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"{self.provider_name} returned no choices.")
        content = (choices[0].get("message") or {}).get("content") or ""
        if not content.strip():
            raise LLMError(f"{self.provider_name} returned empty content.")
        return content
