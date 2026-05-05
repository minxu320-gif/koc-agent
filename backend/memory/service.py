"""Memory service for write/retrieve/scoring operations."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import time
from typing import Any, Callable

from memory.memory_store import MemoryStore
from config import settings
from evolution.evaluator import normalize_execution_stage
from observability.system_observability import log_memory_hit
from observability.timeout_control import with_timeout
from observability.tracing import log_step_event, log_timeout_event
from services.redis_client import get_redis
from evolution.learning_safety import safe_learning_write
from utils.workflow_context import get_expected_score_scope

logger = logging.getLogger(__name__)

_STORE = MemoryStore()
MEMORY_STEP_TIMEOUT_SECONDS = float(settings.timeout_substep_memory_seconds)

def normalize_memory_stage_token(stage_raw: Any) -> str:
    """与 ``evaluate_result`` 的 stage 一致（ExecutionStage 大写）。"""
    return normalize_execution_stage(stage_raw)


def merge_tags_with_memory_stage(
    tags: list[str] | None,
    context: dict[str, Any] | None,
) -> list[str]:
    """强制注入唯一 ``stage:<token>`` tag，与写入生命周期对齐。"""
    tag_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
    ctx = context if isinstance(context, dict) else {}
    stage_val = normalize_memory_stage_token(ctx.get("stage"))
    stage_tag = f"stage:{stage_val}"
    tag_list = [t for t in tag_list if not str(t).startswith("stage:")]
    tag_list.append(stage_tag)
    return tag_list


class MemoryErrorBase(Exception):
    """Base class for memory pipeline errors."""


class MemoryTimeoutError(MemoryErrorBase):
    """Raised when a memory sub-step times out."""


class MemoryDBError(MemoryErrorBase):
    """Raised when persistent storage write fails."""


class MemoryNetworkError(MemoryErrorBase):
    """Raised when network backend write fails."""


def _payload_size(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    if isinstance(value, (bytes, bytearray)):
        return len(value)
    if isinstance(value, (list, tuple, dict, set)):
        return len(str(value).encode("utf-8"))
    return len(str(value).encode("utf-8"))


def _log_memory_sub_step(
    sub_step: str,
    latency_ms: float,
    payload_size: int,
    *,
    backend: str | None = None,
    skipped: bool = False,
) -> None:
    log_step_event(
        logger,
        step="memory_write",
        status="end",
        duration_ms=latency_ms,
        extra={
            "sub_step": sub_step,
            "latency_ms": round(latency_ms, 3),
            "payload_size": int(payload_size),
            "backend": backend or "",
            "skipped": skipped,
        },
    )


def _log_memory_sub_step_error(
    sub_step: str,
    error: str,
    *,
    backend: str,
    duration_ms: float,
    timeout_ms: float | None = None,
) -> None:
    extra = {"sub_step": sub_step, "backend": backend}
    if timeout_ms is not None:
        log_timeout_event(
            logger,
            step="memory_write",
            timeout_ms=timeout_ms,
            duration_ms=duration_ms,
            backend=backend,
            error=error,
            extra=extra,
        )
        return
    log_step_event(
        logger,
        step="memory_write",
        status="error",
        duration_ms=duration_ms,
        error=error,
        extra=extra,
    )


async def _run_with_timeout(
    *,
    sub_step: str,
    backend: str,
    payload_size: int,
    timeout_s: float,
    task_factory: Callable[[], Awaitable[Any]],
) -> Any:
    t0 = time.perf_counter()
    try:
        result = await asyncio.wait_for(task_factory(), timeout=timeout_s)
    except asyncio.TimeoutError as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        _log_memory_sub_step_error(
            sub_step,
            "timeout",
            backend=backend,
            duration_ms=duration_ms,
            timeout_ms=timeout_s * 1000.0,
        )
        raise MemoryTimeoutError(f"{sub_step} timed out after {timeout_s}s") from exc
    except MemoryErrorBase:
        raise
    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000.0
        _log_memory_sub_step_error(
            sub_step,
            str(exc),
            backend=backend,
            duration_ms=duration_ms,
        )
        if sub_step == "write_postgres":
            raise MemoryDBError(str(exc)) from exc
        raise MemoryNetworkError(str(exc)) from exc

    latency_ms = (time.perf_counter() - t0) * 1000.0
    _log_memory_sub_step(sub_step, latency_ms, payload_size, backend=backend)
    return result


def build_importance_score(
    engagement: float = 0.0,
    recency: float = 0.5,
    success_rate: float = 0.5,
) -> dict[str, float]:
    return {
        "engagement": float(max(0.0, min(1.0, engagement))),
        "recency": float(max(0.0, min(1.0, recency))),
        "success_rate": float(max(0.0, min(1.0, success_rate))),
    }


async def prepare_payload(
    *,
    user_id: str,
    memory_type: str,
    content: str,
    tags: list[str] | None,
    importance_score: dict[str, float] | None,
) -> dict[str, Any]:
    return {
        "user_id": user_id or "anonymous",
        "memory_type": memory_type,
        "content": content,
        "tags": tags or [],
        "importance_score": importance_score or build_importance_score(),
    }


def _text_to_embedding(content: str, dim: int = 16) -> list[float]:
    digest = hashlib.sha256((content or "").encode("utf-8")).digest()
    return [round(digest[idx % len(digest)] / 255.0, 6) for idx in range(dim)]


@with_timeout(
    timeout_s=lambda *_args, **_kwargs: float(settings.timeout_substep_memory_seconds),
    step="memory.sub_step.embedding",
    backend="embedding",
)
async def generate_embedding(payload: dict[str, Any], embedding: list[float] | None) -> list[float]:
    if embedding:
        return [float(x) for x in embedding]
    return _text_to_embedding(str(payload.get("content", "")))


@with_timeout(
    timeout_s=lambda *_args, **_kwargs: float(settings.timeout_substep_memory_seconds),
    step="memory.sub_step.db_write",
    backend="memory_store_json",
)
async def write_postgres(payload: dict[str, Any], embedding: list[float]) -> dict[str, Any]:
    def _sync_write() -> dict[str, Any]:
        return _STORE.add_memory(
            user_id=str(payload.get("user_id", "anonymous")),
            memory_type=str(payload.get("memory_type", "short_term")),
            content=str(payload.get("content", "")),
            embedding=embedding,
            tags=[str(t) for t in payload.get("tags", []) if str(t).strip()],
            importance_score=payload.get("importance_score") or build_importance_score(),
        )

    try:
        return await asyncio.to_thread(_sync_write)
    except Exception as exc:  # pragma: no cover
        raise MemoryDBError(str(exc)) from exc


@with_timeout(
    timeout_s=lambda *_args, **_kwargs: float(settings.timeout_substep_memory_seconds),
    step="memory.sub_step.redis_write",
    backend="redis",
)
async def write_redis(payload: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    client = get_redis()
    if client is None:
        return {"status": "skipped", "reason": "redis_not_initialized"}
    key = f"memory:{payload.get('user_id', 'anonymous')}:{record.get('memory_id', '')}"
    body = json.dumps(
        {
            "memory_type": payload.get("memory_type", ""),
            "content": payload.get("content", ""),
            "tags": payload.get("tags", []),
        },
        ensure_ascii=False,
    )
    try:
        await client.setex(key, 7 * 24 * 3600, body)
    except Exception as exc:  # pragma: no cover
        raise MemoryNetworkError(str(exc)) from exc
    return {"status": "ok", "key": key}


@with_timeout(
    timeout_s=lambda *_args, **_kwargs: float(settings.timeout_substep_memory_seconds),
    step="memory.sub_step.vector_write",
    backend="vector_store",
)
async def write_vector_store(payload: dict[str, Any], embedding: list[float], record: dict[str, Any]) -> dict[str, Any]:
    client = get_redis()
    if client is None:
        return {"status": "skipped", "reason": "vector_backend_not_configured"}
    key = f"vector:{payload.get('user_id', 'anonymous')}:{record.get('memory_id', '')}"
    body = json.dumps({"embedding": embedding[:64], "content": str(payload.get("content", ""))[:200]}, ensure_ascii=False)
    try:
        await client.setex(key, 7 * 24 * 3600, body)
    except Exception as exc:  # pragma: no cover
        raise MemoryNetworkError(str(exc)) from exc
    return {"status": "ok", "key": key}


async def write_memory_async(
    *,
    user_id: str,
    memory_type: str,
    content: str,
    tags: list[str] | None = None,
    embedding: list[float] | None = None,
    importance_score: dict[str, float] | None = None,
    context: dict[str, Any] | None = None,
    timeout_s: float = MEMORY_STEP_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    # store_result / write_memory_async：持久化入口；exploration·decision 预期阶段或非训练 score_scope 均不落库。
    # Exploration data is NOT training signal.
    _exp = (get_expected_score_scope() or "").strip().lower()
    if _exp in {"exploration", "decision"}:
        logger.info("SKIP_LEARNING: expected_score_scope=%s — memory persist skipped", _exp)
        _log_memory_sub_step(
            "write_skipped_expected_scope",
            0.0,
            _payload_size(content),
            skipped=True,
        )
        return {"status": "skipped", "reason": "non_execution_expected_score_scope"}
    ctx_chk = context if isinstance(context, dict) else {}
    if not safe_learning_write(None, ctx_chk, strict_missing_scope=False):
        logger.info("SKIP_LEARNING: context score_scope blocks memory persist")
        _log_memory_sub_step(
            "write_skipped_learning_safety",
            0.0,
            _payload_size(content),
            skipped=True,
        )
        return {"status": "skipped", "reason": "learning_safety_score_scope"}
    merged_tags = merge_tags_with_memory_stage(tags, context)
    payload = await _run_with_timeout(
        sub_step="prepare_payload",
        backend="memory_pipeline",
        payload_size=_payload_size(content),
        timeout_s=timeout_s,
        task_factory=lambda: prepare_payload(
            user_id=user_id,
            memory_type=memory_type,
            content=content,
            tags=merged_tags,
            importance_score=importance_score,
        ),
    )
    emb = await _run_with_timeout(
        sub_step="generate_embedding",
        backend="embedding",
        payload_size=_payload_size(payload),
        timeout_s=timeout_s,
        task_factory=lambda: generate_embedding(payload, embedding),
    )
    record = await _run_with_timeout(
        sub_step="write_postgres",
        backend="memory_store_json",
        payload_size=_payload_size(payload),
        timeout_s=timeout_s,
        task_factory=lambda: write_postgres(payload, emb),
    )
    await _run_with_timeout(
        sub_step="write_redis",
        backend="redis",
        payload_size=_payload_size(record),
        timeout_s=timeout_s,
        task_factory=lambda: write_redis(payload, record),
    )
    await _run_with_timeout(
        sub_step="write_vector_store",
        backend="vector_store",
        payload_size=_payload_size(emb),
        timeout_s=timeout_s,
        task_factory=lambda: write_vector_store(payload, emb, record),
    )
    return record


def write_memory(
    user_id: str,
    memory_type: str,
    content: str,
    tags: list[str] | None = None,
    embedding: list[float] | None = None,
    importance_score: dict[str, float] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synchronous compatibility路径（等同持久化 store_result 语义入口之一）。

    Important: keep this path loop-agnostic (no asyncio.run/no async Redis calls).
    Async full pipeline is handled by `write_memory_async()` in worker or async routes.

    Exploration data is NOT training signal.
    """
    _exp = (get_expected_score_scope() or "").strip().lower()
    if _exp in {"exploration", "decision"}:
        logger.info("SKIP_LEARNING: expected_score_scope=%s — memory persist skipped", _exp)
        _log_memory_sub_step(
            "write_skipped_expected_scope",
            0.0,
            _payload_size(content),
            skipped=True,
        )
        return {"status": "skipped", "reason": "non_execution_expected_score_scope", "memory_id": ""}
    ctx_chk = context if isinstance(context, dict) else {}
    if not safe_learning_write(None, ctx_chk, strict_missing_scope=False):
        logger.info("SKIP_LEARNING: context score_scope blocks memory persist")
        _log_memory_sub_step(
            "write_skipped_learning_safety",
            0.0,
            _payload_size(content),
            skipped=True,
        )
        return {"status": "skipped", "reason": "learning_safety_score_scope", "memory_id": ""}
    uid = user_id or "anonymous"
    merged_tags = merge_tags_with_memory_stage(tags, context)
    payload = {
        "user_id": uid,
        "memory_type": memory_type,
        "content": content,
        "tags": merged_tags,
        "importance_score": importance_score or build_importance_score(),
    }
    _log_memory_sub_step("prepare_payload", 0.0, _payload_size(payload), backend="memory_pipeline")

    final_embedding = [float(x) for x in (embedding or _text_to_embedding(content))]
    _log_memory_sub_step("generate_embedding", 0.0, _payload_size(final_embedding), backend="embedding")

    t0 = time.perf_counter()
    record = _STORE.add_memory(
        user_id=uid,
        memory_type=memory_type,
        content=content,
        embedding=final_embedding,
        tags=[str(t) for t in merged_tags if str(t).strip()],
        importance_score=importance_score or build_importance_score(),
    )
    _log_memory_sub_step(
        "write_postgres",
        (time.perf_counter() - t0) * 1000.0,
        _payload_size(record),
        backend="memory_store_json",
    )
    _log_memory_sub_step("write_redis", 0.0, _payload_size(record), backend="redis", skipped=True)
    _log_memory_sub_step("write_vector_store", 0.0, _payload_size(final_embedding), backend="vector_store", skipped=True)
    return record


def retrieve_memory(user_id: str, query_context: str) -> dict[str, Any]:
    uid = (user_id or "anonymous").strip()
    memories = _STORE.list_by_user(uid, limit=100)
    q = (query_context or "").strip().lower()

    similar_history = [
        item
        for item in memories
        if q and q[:10] in str(item.get("content", "")).lower()
    ][:10]
    if not similar_history:
        similar_history = memories[-10:]

    success_patterns = [
        item for item in memories if "success" in item.get("tags", []) or "viral_content" in item.get("tags", [])
    ][:10]
    preference_memories = [
        item for item in memories if "user_preference" in item.get("tags", []) or "feedback" in item.get("tags", [])
    ][:10]

    result = {
        "user_id": uid,
        "query_context": query_context,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "similar_history_content": similar_history,
        "success_strategy_patterns": success_patterns,
        "user_preferences": preference_memories,
    }
    log_memory_hit(
        {
            "user_id": uid,
            "query_context": query_context,
            "similar_count": len(similar_history),
            "success_pattern_count": len(success_patterns),
            "preference_count": len(preference_memories),
        }
    )
    return result


def retrieve_strategy_pattern_memory(user_id: str, query_context: str) -> dict[str, Any]:
    """供策略引擎使用：成功模式 + 带 failure 标签的记忆（避免重复失败策略）。"""
    ctx = retrieve_memory(user_id, query_context)
    uid = (user_id or "anonymous").strip() or "anonymous"
    failed = _STORE.search_by_tags(uid, ["failure"], limit=15)
    return {
        "successful_patterns": ctx.get("success_strategy_patterns") or [],
        "failed_patterns": failed,
    }

