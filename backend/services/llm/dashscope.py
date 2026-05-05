"""阿里云 DashScope Provider。"""

from __future__ import annotations

import time

from dashscope import Generation

from services.llm.base import BaseLLMProvider, LLMResult


class DashScopeLLMProvider(BaseLLMProvider):
    provider_name = "dashscope"

    def __init__(
        self,
        api_key: str,
        model: str = "qwen-turbo",
        timeout_seconds: int = 30,
    ):
        if not api_key:
            raise ValueError("DASHSCOPE_API_KEY is required when provider=dashscope")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds

    def generate(self, prompt: str, system: str | None = None) -> LLMResult:
        start = time.perf_counter()
        response = Generation.call(
            model=self.model,
            prompt=prompt,
            api_key=self.api_key,
        )

        if response.status_code != 200:
            raise RuntimeError(f"DashScope call failed: {response.message}")

        text = str(getattr(response.output, "text", "") or "").strip()
        if not text:
            raise ValueError("Empty content from DashScope response")

        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "input_tokens", 0) or 0) if usage else 0
        completion_tokens = (
            int(getattr(usage, "output_tokens", 0) or 0) if usage else 0
        )
        latency_ms = int((time.perf_counter() - start) * 1000)

        return LLMResult(
            text=text,
            provider=self.provider_name,
            model=self.model,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
