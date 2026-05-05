"""Trending Radar API — HTTP 快路径 + 后台 LLM enrichment（不经 Next 长代理链阻塞）。"""

from __future__ import annotations

import asyncio
import logging
import time
from uuid import uuid4

from fastapi import APIRouter
from fastapi import BackgroundTasks

from services.redis_client import get_redis

from trending.radar_cache import (
    radar_cache_get,
    radar_cache_set,
    radar_payload_is_valid_llm_cache,
    radar_try_acquire_enrich_lock,
)
from trending.radar_service import fallback_radar_topics, run_trending_radar_fast_payload, run_trending_radar_llm_pipeline

logger = logging.getLogger(__name__)

router = APIRouter(tags=["trending"])

# 无 Redis 时防止单机内并发多次 enrichment（Redis 路径用 NX 锁）
_fallback_enrich_lock = asyncio.Lock()


def _finalize_radar_response(
    payload: dict,
    *,
    latency_ms: int,
    cache_hit: bool,
    enrichment_pending: bool,
) -> dict:
    topics = payload.get("topics")
    if not isinstance(topics, list):
        topics = fallback_radar_topics()
    signals = payload.get("signals")
    if not isinstance(signals, list):
        signals = []
    trends = payload.get("trends")
    if not isinstance(trends, list):
        trends = []
    status = str(payload.get("status") or "ok")
    detail = payload.get("detail")
    radar_trace_id = str(payload.get("radar_trace_id") or "")
    error_trace_id = payload.get("error_trace_id")
    source = str(payload.get("source") or "llm")
    return {
        "topics": topics,
        "signals": signals,
        "trends": trends,
        "status": status,
        "source": source,
        "radar_trace_id": radar_trace_id,
        "error_trace_id": error_trace_id,
        "detail": detail,
        "latency_ms": latency_ms,
        "cache_hit": cache_hit,
        "enrichment_pending": enrichment_pending,
    }


async def _radar_llm_enrichment_job() -> None:
    """后台：完整 LLM 管道 → Redis；带锁避免重复跑。"""
    if get_redis() is None:
        if _fallback_enrich_lock.locked():
            logger.info("radar enrichment skipped: fallback lock held (no Redis)")
            return
        await _fallback_enrich_lock.acquire()
        try:
            payload = await asyncio.to_thread(run_trending_radar_llm_pipeline)
            if isinstance(payload, dict):
                logger.info(
                    "radar enrichment done (no cache): topics=%s status=%s",
                    len(payload.get("topics") or []),
                    payload.get("status"),
                )
        except Exception:
            logger.exception("radar_llm_enrichment_job failed")
        finally:
            _fallback_enrich_lock.release()
        return

    if not await radar_try_acquire_enrich_lock():
        logger.info("radar enrichment skipped: Redis lock held")
        return
    try:
        payload = await asyncio.to_thread(run_trending_radar_llm_pipeline)
        if isinstance(payload, dict):
            if radar_payload_is_valid_llm_cache(payload):
                await radar_cache_set(payload)
                logger.info(
                    "radar enrichment cached: topics=%s status=%s",
                    len(payload.get("topics") or []),
                    payload.get("status"),
                )
            else:
                logger.warning(
                    "radar enrichment skip cache: source=%s status=%s",
                    payload.get("source"),
                    payload.get("status"),
                )
    except Exception:
        logger.exception("radar_llm_enrichment_job failed")


@router.get("/trending/radar")
async def get_trending_radar(background_tasks: BackgroundTasks):
    """快响应：缓存命中或启发式选题（无 LLM）；LLM 仅在 BackgroundTasks 中执行。

    始终 HTTP 200 + 非空 ``topics``（极端失败仍 fallback）；不阻塞等待 LLM。
    """
    t0 = time.perf_counter()

    def _latency() -> int:
        return int((time.perf_counter() - t0) * 1000)

    try:
        cached = await radar_cache_get()
        if cached is not None:
            return _finalize_radar_response(
                cached,
                latency_ms=_latency(),
                cache_hit=True,
                enrichment_pending=False,
            )

        fast = await asyncio.to_thread(run_trending_radar_fast_payload)
        if not isinstance(fast, dict):
            raise TypeError("run_trending_radar_fast_payload returned non-dict")

        background_tasks.add_task(_radar_llm_enrichment_job)

        return _finalize_radar_response(
            fast,
            latency_ms=_latency(),
            cache_hit=False,
            enrichment_pending=True,
        )
    except Exception as exc:
        api_tid = str(uuid4())
        logger.exception("get_trending_radar: catastrophic failure trace=%s", api_tid)
        etid = str(uuid4())
        return {
            "topics": fallback_radar_topics(),
            "signals": [],
            "trends": [],
            "status": "error",
            "source": "fallback",
            "radar_trace_id": api_tid,
            "error_trace_id": etid,
            "detail": str(exc),
            "latency_ms": _latency(),
            "cache_hit": False,
            "enrichment_pending": False,
        }
