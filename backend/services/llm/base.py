"""LLM Provider 抽象层。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class LLMResult:
    """统一 LLM 返回结构。"""

    text: str
    provider: str
    model: str
    latency_ms: int
    prompt_tokens: int = 0
    completion_tokens: int = 0


class BaseLLMProvider(ABC):
    """Provider 抽象基类。"""

    provider_name: str

    @abstractmethod
    def generate(self, prompt: str, system: str | None = None) -> LLMResult:
        """执行一次 LLM 生成。"""
