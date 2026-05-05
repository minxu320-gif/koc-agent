"""Mock LLM Provider。"""

from __future__ import annotations

import time

from services.llm.base import BaseLLMProvider, LLMResult


class MockLLMProvider(BaseLLMProvider):
    provider_name = "mock"

    def __init__(self, model: str = "mock-default"):
        self.model = model

    def generate(self, prompt: str, system: str | None = None) -> LLMResult:
        start = time.perf_counter()
        user_prompt = prompt.strip() or "(empty prompt)"
        sys_text = (system or "你是一个通用助手").strip()

        text = (
            "[MOCK LLM RESPONSE]\n"
            f"system={sys_text}\n"
            f"prompt={user_prompt}\n"
            "这是一条模拟回复，用于本地开发与联调。"
        )

        latency_ms = int((time.perf_counter() - start) * 1000)
        # mock token 估算：平均 1 token ~= 4 chars
        prompt_tokens = max(1, (len(user_prompt) + len(sys_text)) // 4)
        completion_tokens = max(1, len(text) // 4)

        return LLMResult(
            text=text,
            provider=self.provider_name,
            model=self.model,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
