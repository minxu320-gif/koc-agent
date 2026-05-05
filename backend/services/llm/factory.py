"""LLM Provider 工厂（单例 + fallback）。"""

from __future__ import annotations

import logging
from threading import Lock

from config import settings

logger = logging.getLogger(__name__)
from services.llm.base import BaseLLMProvider
from services.llm.dashscope import DashScopeLLMProvider
from services.llm.hunyuan import HunyuanLLMProvider
from services.llm.mock import MockLLMProvider
from services.llm.openai import OpenAILLMProvider

_PROVIDER_SINGLETON: BaseLLMProvider | None = None
_PROVIDER_LOCK = Lock()


def _build_provider() -> BaseLLMProvider:
    provider = settings.llm_provider.lower().strip()

    if provider == "hunyuan":
        return HunyuanLLMProvider(
            api_key=settings.hunyuan_api_key,
            model=settings.hunyuan_model,
            endpoint=settings.hunyuan_base_url,
            timeout_seconds=settings.llm_timeout_seconds,
        )

    if provider == "openai":
        return OpenAILLMProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            endpoint=settings.openai_base_url,
            timeout_seconds=settings.llm_timeout_seconds,
        )

    if provider == "dashscope":
        return DashScopeLLMProvider(
            api_key=settings.dashscope_api_key,
            model=settings.dashscope_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )

    return MockLLMProvider(model=settings.llm_model)


def get_llm_provider() -> BaseLLMProvider:
    """获取 Provider 单例；构建失败自动降级 mock。"""
    global _PROVIDER_SINGLETON
    if _PROVIDER_SINGLETON is not None:
        return _PROVIDER_SINGLETON

    with _PROVIDER_LOCK:
        if _PROVIDER_SINGLETON is not None:
            return _PROVIDER_SINGLETON

        try:
            _PROVIDER_SINGLETON = _build_provider()
        except Exception:
            logger.exception("LLM provider initialization failed")
            if not settings.llm_fallback_to_mock:
                raise
            _PROVIDER_SINGLETON = MockLLMProvider(model="mock-fallback")

        return _PROVIDER_SINGLETON


def get_fallback_mock_provider() -> MockLLMProvider:
    return MockLLMProvider(model="mock-fallback")
