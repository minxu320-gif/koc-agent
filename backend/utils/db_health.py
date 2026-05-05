"""PostgreSQL / Redis 就绪探测与带退避的重试（启动链路专用，不涉及业务 workflow）。"""
from __future__ import annotations

import asyncio
import logging
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

_LOG = logging.getLogger(__name__)

_DEFAULT_PG_ATTEMPTS: Final[int] = 10
_DEFAULT_PG_BASE_DELAY: Final[float] = 2.0
_DEFAULT_PG_MAX_DELAY: Final[float] = 32.0
_DEFAULT_PG_OVERALL_TIMEOUT: Final[float] = 180.0

_DEFAULT_REDIS_ATTEMPTS: Final[int] = 10
_DEFAULT_REDIS_BASE_DELAY: Final[float] = 1.0
_DEFAULT_REDIS_MAX_DELAY: Final[float] = 16.0
_DEFAULT_REDIS_OVERALL_TIMEOUT: Final[float] = 120.0


async def check_postgres_ready(database_url: str, *, timeout_sec: float = 5.0) -> bool:
    """单次探测：能否执行 ``SELECT 1``。"""
    eng = create_async_engine(database_url, pool_pre_ping=True)
    try:
        async def _ping() -> None:
            async with eng.connect() as conn:
                await conn.execute(text("SELECT 1"))

        await asyncio.wait_for(_ping(), timeout=timeout_sec)
        return True
    except Exception as exc:
        _LOG.debug("check_postgres_ready: %s", exc)
        return False
    finally:
        await eng.dispose()


async def retry_connect(
    database_url: str,
    *,
    max_attempts: int = _DEFAULT_PG_ATTEMPTS,
    base_delay_sec: float = _DEFAULT_PG_BASE_DELAY,
    max_delay_cap: float = _DEFAULT_PG_MAX_DELAY,
    overall_timeout_sec: float | None = _DEFAULT_PG_OVERALL_TIMEOUT,
) -> bool:
    """与 :func:`wait_for_postgres_ready` 相同语义，别名供启动代码调用。"""
    return await wait_for_postgres_ready(
        database_url,
        max_attempts=max_attempts,
        base_delay_sec=base_delay_sec,
        max_delay_cap=max_delay_cap,
        overall_timeout_sec=overall_timeout_sec,
    )


async def wait_for_postgres_ready(
    database_url: str,
    *,
    max_attempts: int = _DEFAULT_PG_ATTEMPTS,
    base_delay_sec: float = _DEFAULT_PG_BASE_DELAY,
    max_delay_cap: float = _DEFAULT_PG_MAX_DELAY,
    overall_timeout_sec: float | None = _DEFAULT_PG_OVERALL_TIMEOUT,
) -> bool:
    """
    在启动前轮询 PostgreSQL，失败间隔为指数退避（以 ``base_delay_sec * 2**attempt`` 为上限 ``max_delay_cap``）。

    - 最多 ``max_attempts`` 次尝试；
    - 可选 ``overall_timeout_sec`` 总超时（默认 180s），防止无限等待。
    """
    _LOG.info(
        "[BOOT] waiting for PostgreSQL (attempts<=%s, backoff base=%ss, cap=%ss, overall_timeout=%s)",
        max_attempts,
        base_delay_sec,
        max_delay_cap,
        overall_timeout_sec,
    )

    async def _inner() -> bool:
        last_exc: BaseException | None = None
        for attempt in range(max_attempts):
            eng = create_async_engine(database_url, pool_pre_ping=True)
            try:
                async with eng.connect() as conn:
                    await conn.execute(text("SELECT 1"))
                _LOG.info("[BOOT] DB READY (attempt %s/%s)", attempt + 1, max_attempts)
                return True
            except Exception as exc:
                last_exc = exc
                _LOG.warning(
                    "PostgreSQL not ready (attempt %s/%s): %s",
                    attempt + 1,
                    max_attempts,
                    exc,
                )
            finally:
                await eng.dispose()
            if attempt < max_attempts - 1:
                delay = min(base_delay_sec * (2**attempt), max_delay_cap)
                _LOG.info("[BOOT] DB retry in %.1fs (exponential backoff)", delay)
                await asyncio.sleep(delay)
        _LOG.error("[BOOT] DB NOT READY after %s attempts: %s", max_attempts, last_exc)
        return False

    if overall_timeout_sec is None or overall_timeout_sec <= 0:
        return await _inner()
    try:
        async with asyncio.timeout(overall_timeout_sec):
            return await _inner()
    except TimeoutError:
        _LOG.error("[BOOT] DB wait exceeded overall_timeout=%ss", overall_timeout_sec)
        return False


async def wait_for_redis_ready(
    redis_url: str,
    *,
    max_attempts: int = _DEFAULT_REDIS_ATTEMPTS,
    base_delay_sec: float = _DEFAULT_REDIS_BASE_DELAY,
    max_delay_cap: float = _DEFAULT_REDIS_MAX_DELAY,
    overall_timeout_sec: float | None = _DEFAULT_REDIS_OVERALL_TIMEOUT,
) -> bool:
    from redis.asyncio import Redis

    _LOG.info(
        "[BOOT] waiting for Redis (attempts<=%s, overall_timeout=%s)",
        max_attempts,
        overall_timeout_sec,
    )

    async def _inner() -> bool:
        last_exc: BaseException | None = None
        for attempt in range(max_attempts):
            client: Redis | None = None
            try:
                client = Redis.from_url(redis_url, decode_responses=True)
                await asyncio.wait_for(client.ping(), timeout=5.0)
                _LOG.info("[BOOT] REDIS READY (attempt %s/%s)", attempt + 1, max_attempts)
                return True
            except Exception as exc:
                last_exc = exc
                _LOG.warning(
                    "Redis not ready (attempt %s/%s): %s",
                    attempt + 1,
                    max_attempts,
                    exc,
                )
            finally:
                if client is not None:
                    await client.aclose()
            if attempt < max_attempts - 1:
                delay = min(base_delay_sec * (2**attempt), max_delay_cap)
                _LOG.info("[BOOT] REDIS retry in %.1fs (exponential backoff)", delay)
                await asyncio.sleep(delay)
        _LOG.error("[BOOT] REDIS NOT READY after %s attempts: %s", max_attempts, last_exc)
        return False

    if overall_timeout_sec is None or overall_timeout_sec <= 0:
        return await _inner()
    try:
        async with asyncio.timeout(overall_timeout_sec):
            return await _inner()
    except TimeoutError:
        _LOG.error("[BOOT] Redis wait exceeded overall_timeout=%ss", overall_timeout_sec)
        return False
