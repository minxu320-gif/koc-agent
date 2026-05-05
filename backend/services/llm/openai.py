"""OpenAI Provider 预留实现（HTTP 兼容）。"""

from __future__ import annotations

import time

import requests

from services.llm.base import BaseLLMProvider, LLMResult


def _extract_text_from_content(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    chunks.append(text)
                continue
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                chunks.append(text.strip())
        return "\n".join(chunks).strip()
    return ""


class OpenAILLMProvider(BaseLLMProvider):
    provider_name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        endpoint: str = "https://api.openai.com/v1/chat/completions",
        timeout_seconds: int = 30,
    ):
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required when provider=openai")
        self.api_key = api_key
        self.model = model
        self.endpoint = endpoint
        self.timeout_seconds = timeout_seconds

    def generate(self, prompt: str, system: str | None = None) -> LLMResult:
        start = time.perf_counter()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": system or "You are a helpful growth strategy assistant.",
                },
                {"role": "user", "content": prompt},
            ],
        }

        response = requests.post(
            self.endpoint,
            headers=headers,
            json=payload,
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        data = response.json()

        choices = data.get("choices", [])
        first_choice = choices[0] if isinstance(choices, list) and choices else {}
        message = first_choice.get("message", {}) if isinstance(first_choice, dict) else {}
        text = _extract_text_from_content(message.get("content"))
        if not text and isinstance(first_choice, dict):
            text = _extract_text_from_content(first_choice.get("text"))
        if not text:
            text = _extract_text_from_content(data.get("output_text"))
        if not text:
            raise ValueError("Empty content from OpenAI response")

        usage = data.get("usage", {})
        latency_ms = int((time.perf_counter() - start) * 1000)

        return LLMResult(
            text=text,
            provider=self.provider_name,
            model=self.model,
            latency_ms=latency_ms,
            prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
            completion_tokens=int(usage.get("completion_tokens", 0) or 0),
        )
