"""Lightweight Redis-backed async memory job queue."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
from typing import Any
from uuid import uuid4

from memory.service import MemoryErrorBase, MemoryTimeoutError, write_memory_async
from config import settings
from evolution.evaluator import STAGE_FULL, STAGE_UNKNOWN, normalize_execution_stage
from evolution.learning_safety import safe_learning_write
from observability.tracing import get_trace_context, log_step_event, log_timeout_event, set_request_trace_context
from services.redis_client import get_redis

logger = logging.getLogger(__name__)

MEMORY_JOB_QUEUE_KEY = "koc:memory:jobs"
MEMORY_JOB_DLQ_KEY = "koc:memory:jobs:dlq"
MEMORY_JOB_IDEMPOTENCY_PREFIX = "koc:memory:idempotency"
MEMORY_JOB_POLL_TIMEOUT_S = 2
MEMORY_JOB_MAX_RETRIES = 3
MEMORY_JOB_BACKOFF_BASE_S = 0.5
MEMORY_JOB_IDEMPOTENCY_TTL_S = 7 * 24 * 3600


def _build_idempotency_key(payload: dict[str, Any]) -> str:
    base = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
    raw = "|".join(
        [
            str(payload.get("workflow_id", "")),
            str(base.get("user_id", "")),
            str(base.get("memory_type", "")),
            str(base.get("content", "")),
        ]
    )
    return f"idem_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


def _idempotency_redis_key(idempotency_key: str) -> str:
    return f"{MEMORY_JOB_IDEMPOTENCY_PREFIX}:{idempotency_key}"


async def enqueue_memory_job(payload: dict[str, Any]) -> dict[str, Any]:
    redis = get_redis()
    if redis is None:
        raise RuntimeError("redis client not initialized")
    trace = get_trace_context()
    idempotency_key = str(payload.get("idempotency_key") or _build_idempotency_key(payload))
    # Exploration data is NOT training signal — block strategy jobs before Redis push.
    env_type = str(payload.get("type", "")).strip().lower()
    if env_type == "strategy_update":
        inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
        job_ctx = inner.get("context") if isinstance(inner.get("context"), dict) else {}
        _ssc = str(inner.get("score_scope") or job_ctx.get("score_scope") or "").strip().lower()
        merged_ctx = {**job_ctx, **({"score_scope": _ssc} if _ssc else {})}
        if _ssc and not safe_learning_write(inner.get("score"), merged_ctx, strict_missing_scope=True):
            return {
                "queued": False,
                "reason": "skip_learning_safety",
                "idempotency_key": idempotency_key,
                "job_id": "",
            }
    idem_key = _idempotency_redis_key(idempotency_key)
    already_done = await redis.get(idem_key)
    if already_done == "done":
        return {"queued": False, "duplicate": True, "idempotency_key": idempotency_key}
    job = {
        "job_id": f"memjob_{uuid4().hex}",
        "trace_id": trace.get("trace_id", ""),
        "request_id": trace.get("request_id", ""),
        "workflow_id": payload.get("workflow_id") or trace.get("workflow_id", ""),
        "idempotency_key": idempotency_key,
        "attempt": 0,
        "memory_payload": payload,
    }
    await redis.lpush(MEMORY_JOB_QUEUE_KEY, json.dumps(job, ensure_ascii=False))
    log_step_event(
        logger,
        step="memory_job_enqueue",
        status="end",
        duration_ms=0.0,
        extra={
            "backend": "redis",
            "queue": MEMORY_JOB_QUEUE_KEY,
            "job_id": job["job_id"],
            "idempotency_key": idempotency_key,
        },
    )
    return {
        "queued": True,
        "job_id": job["job_id"],
        "queue": MEMORY_JOB_QUEUE_KEY,
        "idempotency_key": idempotency_key,
    }


async def _move_to_dlq(
    redis: Any,
    *,
    job: dict[str, Any],
    error: str,
) -> None:
    payload = {
        **job,
        "failed_at": datetime.now(timezone.utc).isoformat(),
        "error": error,
    }
    await redis.lpush(MEMORY_JOB_DLQ_KEY, json.dumps(payload, ensure_ascii=False))
    log_step_event(
        logger,
        step="memory_job_dlq",
        status="error",
        duration_ms=0.0,
        error=error,
        extra={
            "backend": "redis",
            "queue": MEMORY_JOB_DLQ_KEY,
            "job_id": str(job.get("job_id", "")),
            "idempotency_key": str(job.get("idempotency_key", "")),
        },
    )


async def _process_one_job(job: dict[str, Any]) -> None:
    redis = get_redis()
    if redis is None:
        raise RuntimeError("redis client not initialized")
    tokens = set_request_trace_context(
        trace_id=str(job.get("trace_id", "") or None),
        request_id=str(job.get("request_id", "") or None),
        workflow_id=str(job.get("workflow_id", "") or None),
    )
    try:
        idempotency_key = str(job.get("idempotency_key", "")).strip()
        if not idempotency_key:
            idempotency_key = _build_idempotency_key(
                job.get("memory_payload") if isinstance(job.get("memory_payload"), dict) else {}
            )
            job["idempotency_key"] = idempotency_key
        idem_key = _idempotency_redis_key(idempotency_key)
        if await redis.get(idem_key) == "done":
            log_step_event(
                logger,
                step="memory_job_worker",
                status="end",
                duration_ms=0.0,
                extra={"job_id": str(job.get("job_id", "")), "duplicate": True, "idempotency_key": idempotency_key},
            )
            return
        claimed = await redis.set(idem_key, "processing", ex=MEMORY_JOB_IDEMPOTENCY_TTL_S, nx=True)
        if not claimed:
            if await redis.get(idem_key) == "done":
                return
            # processing but stale/parallel; skip this dequeue round
            return

        envelope = job.get("memory_payload") if isinstance(job.get("memory_payload"), dict) else {}
        job_type = str(envelope.get("type", "")).strip().lower()
        payload = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else envelope

        if job_type == "strategy_update":
            strategy_key = str(payload.get("strategy_key", "")).strip() or "unknown"
            is_success = bool(payload.get("is_success", False))
            score = payload.get("score")
            content = f"strategy_update key={strategy_key} success={is_success} score={score}"
            job_ctx = payload.get("context") if isinstance(payload.get("context"), dict) else {}
            job_ctx = {
                **job_ctx,
                "stage": normalize_execution_stage(
                    job_ctx.get("stage") or payload.get("stage") or STAGE_FULL
                ),
            }
            _jssc = str(job_ctx.get("score_scope") or "").strip().lower()
            if _jssc and not safe_learning_write(score, job_ctx, strict_missing_scope=True):
                log_step_event(
                    logger,
                    step="memory_job_worker",
                    status="end",
                    duration_ms=0.0,
                    extra={
                        "job_id": str(job.get("job_id", "")),
                        "skipped": True,
                        "reason": "skip_learning_safety",
                        "score_scope": job_ctx.get("score_scope"),
                    },
                )
                await redis.set(idem_key, "done", ex=MEMORY_JOB_IDEMPOTENCY_TTL_S)
                return
            uid = str(payload.get("user_id", "anonymous")).strip() or "anonymous"
            await write_memory_async(
                user_id=uid,
                memory_type="long_term",
                content=content,
                tags=payload.get("tags") if isinstance(payload.get("tags"), list) else [],
                embedding=None,
                importance_score={"engagement": 0.3, "recency": 1.0, "success_rate": 1.0 if is_success else 0.0},
                context=job_ctx,
                timeout_s=float(settings.timeout_substep_memory_seconds),
            )
            # 与 get_strategy_stats 对齐：按 user 桶写入 strategy_stats_store.json（避免仅 enqueue 不落盘）
            if strategy_key != "unknown":
                from evolution.learning import update_strategy_stats

                update_strategy_stats(uid, strategy_key, is_success)
        else:
            job_ctx = payload.get("context") if isinstance(payload.get("context"), dict) else {}
            job_ctx = {
                **job_ctx,
                "stage": normalize_execution_stage(
                    job_ctx.get("stage") or payload.get("stage") or STAGE_UNKNOWN
                ),
            }
            await write_memory_async(
                user_id=str(payload.get("user_id", "anonymous")),
                memory_type=str(payload.get("memory_type", "long_term")),
                content=str(payload.get("content", "")),
                tags=payload.get("tags") if isinstance(payload.get("tags"), list) else [],
                embedding=payload.get("embedding") if isinstance(payload.get("embedding"), list) else None,
                importance_score=(
                    payload.get("importance_score") if isinstance(payload.get("importance_score"), dict) else None
                ),
                context=job_ctx,
                timeout_s=float(settings.timeout_substep_memory_seconds),
            )
        await redis.set(idem_key, "done", ex=MEMORY_JOB_IDEMPOTENCY_TTL_S)
        log_step_event(
            logger,
            step="memory_job_worker",
            status="end",
            duration_ms=0.0,
            extra={
                "job_id": str(job.get("job_id", "")),
                "backend": "redis",
                "idempotency_key": idempotency_key,
                "attempt": int(job.get("attempt", 0)),
                "type": job_type or "generic",
            },
        )
    except Exception:
        # Reset to pending for retries if not done
        try:
            idempotency_key = str(job.get("idempotency_key", "")).strip()
            if idempotency_key:
                redis = get_redis()
                if redis is not None:
                    current = await redis.get(_idempotency_redis_key(idempotency_key))
                    if current == "processing":
                        await redis.delete(_idempotency_redis_key(idempotency_key))
        except Exception:  # pragma: no cover
            pass
        raise
    finally:
        from observability.tracing import reset_context

        reset_context(tokens)


async def memory_worker_loop(stop_event: asyncio.Event) -> None:
    redis = get_redis()
    if redis is None:
        logger.warning("memory worker not started: redis unavailable")
        return
    logger.info("memory worker started queue=%s", MEMORY_JOB_QUEUE_KEY)
    while not stop_event.is_set():
        try:
            item = await redis.brpop(MEMORY_JOB_QUEUE_KEY, timeout=MEMORY_JOB_POLL_TIMEOUT_S)
            if not item:
                continue
            _, raw = item
            job = json.loads(raw)
            if not isinstance(job, dict):
                continue
            try:
                await _process_one_job(job)
            except MemoryTimeoutError as exc:
                attempt = int(job.get("attempt", 0))
                if attempt < MEMORY_JOB_MAX_RETRIES:
                    next_attempt = attempt + 1
                    backoff_s = MEMORY_JOB_BACKOFF_BASE_S * (2 ** attempt)
                    job["attempt"] = next_attempt
                    await asyncio.sleep(backoff_s)
                    await redis.lpush(MEMORY_JOB_QUEUE_KEY, json.dumps(job, ensure_ascii=False))
                    log_timeout_event(
                        logger,
                        step="memory_job_worker_retry",
                        timeout_ms=8000.0,
                        duration_ms=8000.0,
                        backend="memory_async_pipeline",
                        error="memory job timeout, requeued",
                        extra={"attempt": next_attempt, "backoff_s": backoff_s, "job_id": str(job.get("job_id", ""))},
                    )
                else:
                    await _move_to_dlq(redis, job=job, error=str(exc))
            except MemoryErrorBase as exc:
                attempt = int(job.get("attempt", 0))
                if attempt < MEMORY_JOB_MAX_RETRIES:
                    next_attempt = attempt + 1
                    backoff_s = MEMORY_JOB_BACKOFF_BASE_S * (2 ** attempt)
                    job["attempt"] = next_attempt
                    await asyncio.sleep(backoff_s)
                    await redis.lpush(MEMORY_JOB_QUEUE_KEY, json.dumps(job, ensure_ascii=False))
                    log_step_event(
                        logger,
                        step="memory_job_worker_retry",
                        status="error",
                        duration_ms=0.0,
                        error=str(exc),
                        extra={"attempt": next_attempt, "backoff_s": backoff_s, "job_id": str(job.get("job_id", ""))},
                    )
                else:
                    await _move_to_dlq(redis, job=job, error=str(exc))
        except MemoryTimeoutError:
            log_timeout_event(
                logger,
                step="memory_job_worker",
                timeout_ms=8000.0,
                duration_ms=8000.0,
                backend="memory_async_pipeline",
                error="memory job timeout",
            )
        except Exception as exc:  # pragma: no cover
            log_step_event(
                logger,
                step="memory_job_worker",
                status="error",
                duration_ms=0.0,
                error=str(exc),
                extra={"backend": "redis"},
            )
            await asyncio.sleep(0.5)
    logger.info("memory worker stopped")
