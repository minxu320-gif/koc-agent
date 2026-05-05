"""Trending Radar：Redis 缓存 LLM  enrichment 结果（异步 HTTP 友好）。"""

from __future__ import annotations

import json
import logging
from typing import Any

from services.redis_client import get_redis

logger = logging.getLogger(__name__)

RADAR_CACHE_KEY = "koc:radar:payload:v1"
RADAR_ENRICH_LOCK_KEY = "koc:radar:enrich_lock:v1"
# 过期后下次刷新将重新跑后台 LLM 并写入新一批选题缓存
RADAR_CACHE_TTL_SEC = 300
RADAR_LOCK_TTL_SEC = 300


def radar_payload_is_valid_llm_cache(payload: dict[str, Any]) -> bool:
    """仅 ``source=llm`` 且 ``status`` 非 error 时才算「模型选题缓存」；禁止缓存占位 fallback。"""
    if not isinstance(payload, dict):
        return False
    src = str(payload.get("source") or "").strip().lower()
    st = str(payload.get("status") or "").strip().lower()
    if src != "llm":
        return False
    if st == "error":
        return False
    topics = payload.get("topics")
    if not isinstance(topics, list) or len(topics) == 0:
        return False
    return True


async def radar_cache_get() -> dict[str, Any] | None:
    """读取最近一次后台 LLM 刷新写入的 payload；无 Redis 或无效则 None。"""
    r = get_redis()
    if r is None:
        return None
    try:
        raw = await r.get(RADAR_CACHE_KEY)
        if not raw:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        topics = data.get("topics")
        if not isinstance(topics, list) or len(topics) == 0:
            return None
        if not radar_payload_is_valid_llm_cache(data):
            logger.warning("radar_cache_get: evicting invalid cache (source/status not llm-ok)")
            await r.delete(RADAR_CACHE_KEY)
            return None
        return data
    except Exception as exc:
        logger.warning("radar_cache_get failed: %s", exc)
        return None


async def radar_cache_set(payload: dict[str, Any]) -> None:
    """写入 LLM 完整管道输出；剥离瞬时字段。"""
    r = get_redis()
    if r is None:
        return
    try:
        skip = frozenset({"latency_ms", "cache_hit", "enrichment_pending"})
        to_store = {k: v for k, v in payload.items() if k not in skip}
        await r.set(
            RADAR_CACHE_KEY,
            json.dumps(to_store, ensure_ascii=False),
            ex=RADAR_CACHE_TTL_SEC,
        )
    except Exception as exc:
        logger.warning("radar_cache_set failed: %s", exc)


async def radar_try_acquire_enrich_lock() -> bool:
    """防止多 worker 同时跑两次完整 LLM。"""
    r = get_redis()
    if r is None:
        return True
    try:
        ok = await r.set(RADAR_ENRICH_LOCK_KEY, "1", nx=True, ex=RADAR_LOCK_TTL_SEC)
        return bool(ok)
    except Exception as exc:
        logger.warning("radar_try_acquire_enrich_lock failed: %s", exc)
        return True
