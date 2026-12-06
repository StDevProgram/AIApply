"""Abstract base class and structured JSON parsing for interchangeable LLMs."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Raised when an LLM call or structured output validation fails."""


def strip_json_fences(raw: str) -> str:
    """Extract raw JSON from markdown code fences or surrounding prose."""
    text = (raw or "").strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fence_match:
        text = fence_match.group(1).strip()

    # If still wrapped in prose, extract outermost JSON object or array
    if not (text.startswith("{") or text.startswith("[")):
        obj_start = text.find("{")
        arr_start = text.find("[")
        starts = [i for i in (obj_start, arr_start) if i != -1]
        if starts:
            start = min(starts)
            end_char = "}" if text[start] == "{" else "]"
            end = text.rfind(end_char)
            if end > start:
                text = text[start : end + 1]
    return text


class LLMProvider(ABC):
    """Unified interface for Gemini, OpenAI, Anthropic, and Ollama providers."""

    provider_name: str = "base"

    @abstractmethod
    def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        """Generate a text response from the LLM."""

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        temperature: float = 0.15,
    ) -> T:
        """Generate and validate a Pydantic-structured JSON response with one retry."""
        schema_json = json.dumps(schema.model_json_schema(), indent=2)
        structured_system = (
            f"{system_prompt.strip()}\n\n"
            "CRITICAL OUTPUT FORMAT:\n"
            "Return ONLY valid JSON matching the exact JSON Schema below. "
            "Do not include markdown code fences, commentary, or extra keys.\n"
            f"JSON Schema:\n{schema_json}"
        )

        last_error: Exception | None = None
        current_prompt = user_prompt
        for attempt in range(2):
            raw = self.generate_text(
                structured_system,
                current_prompt,
                temperature=temperature,
                json_mode=True,
            )
            cleaned = strip_json_fences(raw)
            try:
                data = json.loads(cleaned)
                return schema.model_validate(data)
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = exc
                if attempt == 0:
                    current_prompt = (
                        f"{user_prompt}\n\n"
                        f"Your previous response failed JSON/schema validation with error:\n{exc}\n"
                        "Fix the output and return ONLY valid JSON matching the schema."
                    )

        raise LLMError(
            f"{self.provider_name} failed to return valid {schema.__name__}: {last_error}"
        )
