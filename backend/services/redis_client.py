"""Redis 异步客户端。"""
import logging

from redis.asyncio import Redis

from config import settings

_LOG = logging.getLogger(__name__)

_redis: Redis | None = None


async def init_redis() -> None:
    global _redis
    try:
        _redis = Redis.from_url(settings.redis_url, decode_responses=True)
        await _redis.ping()
        _LOG.info("[BOOT] Redis client initialized")
    except Exception as exc:
        _redis = None
        _LOG.warning("[BOOT] init_redis failed — degraded mode: %s", exc, exc_info=True)


async def close_redis():
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def get_redis() -> Redis | None:
    return _redis


async def ping_redis() -> bool:
    client = get_redis()
    if client is None:
        return False
    try:
        return await client.ping()
    except Exception:
        return False
