"""腾讯混元 Provider（HTTP 方式）。"""

from __future__ import annotations

import time

import requests

from services.llm.base import BaseLLMProvider, LLMResult


class HunyuanLLMProvider(BaseLLMProvider):
    provider_name = "hunyuan"

    def __init__(
        self,
        api_key: str,
        model: str = "hunyuan-pro",
        endpoint: str = "https://api.hunyuan.tencent.com/v1/chat/completions",
        timeout_seconds: int = 30,
    ):
        if not api_key:
            raise ValueError("HUNYUAN_API_KEY is required when provider=hunyuan")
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
                    "content": system or "你是一个专业的内容增长策略助手。",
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

        text = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            .strip()
        )
        if not text:
            raise ValueError("Empty content from Hunyuan response")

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
