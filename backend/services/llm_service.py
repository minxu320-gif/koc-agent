"""统一 LLM 调用入口：Agent 层仅依赖该模块。"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout

from config import settings
from services.llm.base import LLMResult
from services.llm.factory import get_fallback_mock_provider, get_llm_provider

logger = logging.getLogger(__name__)


def call_llm(prompt: str, system: str | None = None, *, timeout_seconds: float | None = None) -> str:
    """统一调用 LLM。

    说明：
    - 自动选择当前 provider（由 env 控制）
    - LLM_FALLBACK_TO_MOCK=true 时失败会回退 mock；默认 false 直接抛错便于排查
    - 打印 provider / 耗时 / token usage 日志
    - ``timeout_seconds``：可选的单次线程等待上限（秒），用于短请求；不传则与 ``LLM_TIMEOUT_SECONDS`` 对齐且不低于 5s。
    """
    provider = get_llm_provider()
    # FIX：与 config.llm_timeout_seconds 对齐，避免底层 HTTP 未设超时导致线程永久阻塞
    if timeout_seconds is not None:
        timeout_s = float(max(3.0, min(float(timeout_seconds), 300.0)))
    else:
        timeout_s = float(max(5, int(settings.llm_timeout_seconds)))

    def _do_generate() -> LLMResult:
        try:
            return provider.generate(prompt=prompt, system=system)
        except Exception as exc:
            logger.exception("LLM provider call failed: %s", exc)
            if not settings.llm_fallback_to_mock:
                raise
            return get_fallback_mock_provider().generate(prompt=prompt, system=system)

    print("[AGENT] calling LLM...")
    result: LLMResult
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(_do_generate)
        try:
            result = fut.result(timeout=timeout_s)
        except FuturesTimeout:
            # BUG：provider.generate 阻塞时整条工作流无返回
            # FIX：线程池 result 超时后 mock 或占位文本，保证调用栈退出
            logger.warning("LLM call timed out after %ss", timeout_s)
            if settings.llm_fallback_to_mock:
                result = get_fallback_mock_provider().generate(prompt=prompt, system=system)
            else:
                result = LLMResult(
                    text=f"[LLM timeout after {int(timeout_s)}s] 请检查网络或调大 LLM_TIMEOUT_SECONDS。",
                    provider="timeout",
                    model="n/a",
                    latency_ms=0,
                )

    logger.info(
        "LLM call provider=%s model=%s latency_ms=%s prompt_tokens=%s completion_tokens=%s",
        result.provider,
        result.model,
        result.latency_ms,
        result.prompt_tokens,
        result.completion_tokens,
    )
    print("[AGENT] LLM response received")
    return result.text

