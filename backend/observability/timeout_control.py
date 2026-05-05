"""Unified async timeout decorator and helpers."""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from typing import Any, Awaitable, Callable

from observability.tracing import log_step_event, log_timeout_event


def with_timeout(
    *,
    timeout_s: float | Callable[..., float],
    step: str,
    backend: str,
) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """Decorator for async call timeout with structured tracing logs."""

    def _decorator(func: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(func)
        async def _wrapped(*args: Any, **kwargs: Any) -> Any:
            timeout_value = float(timeout_s(*args, **kwargs) if callable(timeout_s) else timeout_s)
            logger = logging.getLogger(func.__module__)
            t0 = time.perf_counter()
            try:
                result = await asyncio.wait_for(func(*args, **kwargs), timeout=timeout_value)
            except asyncio.TimeoutError as exc:
                duration_ms = (time.perf_counter() - t0) * 1000.0
                log_timeout_event(
                    logger,
                    step=step,
                    timeout_ms=timeout_value * 1000.0,
                    duration_ms=duration_ms,
                    backend=backend,
                    error=f"{step} timeout",
                )
                raise
            except Exception as exc:
                duration_ms = (time.perf_counter() - t0) * 1000.0
                log_step_event(
                    logger,
                    step=step,
                    status="error",
                    duration_ms=duration_ms,
                    error=str(exc),
                    extra={"backend": backend},
                )
                raise
            log_step_event(
                logger,
                step=step,
                status="end",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                extra={"backend": backend},
            )
            return result

        return _wrapped

    return _decorator
