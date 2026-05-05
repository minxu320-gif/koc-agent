"""策略进化：按评估结果更新范式级 success/fail 统计（自进化记忆）。

公开入口：``update_strategy_memory(strategy, evaluation)``。

设计约束：单 JSON 文件、按 user_id 分桶的简单 dict；不耦合 executor；优先可运行。
控制权：仅统计与持久化（success/fail），**不参与**闭环 if/while；何时再跑一轮由 ``workflow.loop_controller`` 决定。

# NEW: 本文件为 evolution 层全文 · 范式级 strategy_stats 持久化（strategy_stats_store.json）。

持久化结构（按 user_id）::

    {
      "strategy_stats": {
        "emotion": {"success": 10, "fail": 3},
        "information": {"success": 5, "fail": 8}
      }
    }
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from threading import RLock
from typing import Any

# MODIFIED: 依赖 strategy_engine 的范式集合与 arm→范式映射
from evolution.evaluator import STAGE_FULL, normalize_execution_stage
from evolution.learning_safety import safe_learning_write
from evolution.strategy_engine import CANONICAL, _SID_TO_CANONICAL
from memory.job_queue import enqueue_memory_job

logger = logging.getLogger(__name__)

_STORE_FILE = Path(__file__).resolve().parent / "strategy_stats_store.json"
_LOCK = RLock()
_DATA: dict[str, Any] = {}


def _load() -> None:
    global _DATA
    with _LOCK:
        if not _STORE_FILE.exists():
            _DATA = {}
            return
        try:
            raw = json.loads(_STORE_FILE.read_text(encoding="utf-8"))
            _DATA = raw if isinstance(raw, dict) else {}
        except Exception:
            _DATA = {}


def _persist() -> None:
    with _LOCK:
        _STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STORE_FILE.write_text(json.dumps(_DATA, ensure_ascii=False, indent=2), encoding="utf-8")


def update_strategy_stats(user_id: str, strategy_key: str, is_success: bool) -> None:
    """更新 ``strategy_stats_store.json``（按 user_id 分桶，与 ``get_strategy_stats`` 一致）。

    由 memory worker 在处理 ``strategy_update`` 任务且长期记忆写入成功后调用。
    """
    _load()
    uid = (user_id or "anonymous").strip() or "anonymous"
    key = str(strategy_key or "").strip()
    if not key or key == "unknown":
        return
    with _LOCK:
        blob = _DATA.get(uid)
        if not isinstance(blob, dict):
            blob = {}
            _DATA[uid] = blob
        stats = blob.get("strategy_stats")
        if not isinstance(stats, dict):
            stats = {}
            blob["strategy_stats"] = stats
        row = stats.get(key)
        if not isinstance(row, dict):
            row = {"success": 0, "fail": 0}
            stats[key] = row
        if is_success:
            row["success"] = int(row.get("success", 0) or 0) + 1
        else:
            row["fail"] = int(row.get("fail", 0) or 0) + 1
    _persist()


def _resolve_canonical(strategy: Any) -> str | None:
    """从 growth 范式、字符串或 bandit arm id 解析为 CANONICAL。"""
    if isinstance(strategy, str):
        s = strategy.strip().lower()
        if s in CANONICAL:
            return s
        return _SID_TO_CANONICAL.get(s)
    if not isinstance(strategy, dict):
        return None
    gs = strategy.get("growth_strategy")
    if isinstance(gs, dict):
        x = gs.get("selected_strategy")
        if isinstance(x, str) and x.strip().lower() in CANONICAL:
            return x.strip().lower()
    gd = strategy.get("growth_decision")
    if isinstance(gd, dict):
        x = gd.get("selected_strategy")
        if isinstance(x, str) and x.strip().lower() in CANONICAL:
            return x.strip().lower()
    x = strategy.get("strategy")
    if isinstance(x, str) and x.strip().lower() in CANONICAL:
        return x.strip().lower()
    arm = strategy.get("selected_strategy")
    if isinstance(arm, str) and arm.strip():
        return _SID_TO_CANONICAL.get(arm.strip())
    return None


def get_strategy_stats(user_id: str) -> dict[str, Any]:
    """返回某用户的 ``strategy_stats`` 快照（只读拷贝）。"""
    _load()
    uid = (user_id or "anonymous").strip() or "anonymous"
    with _LOCK:
        blob = _DATA.get(uid)
        if not isinstance(blob, dict):
            return {"strategy_stats": {}}
        stats = blob.get("strategy_stats")
        if not isinstance(stats, dict):
            return {"strategy_stats": {}}
        return {"strategy_stats": json.loads(json.dumps(stats, ensure_ascii=False))}


# NEW: strategy_update 阶段不再做真实 memory 写入，改为 enqueue 异步任务
async def update_strategy_memory(strategy: Any, evaluation: Any) -> dict[str, Any]:
    """Enqueue strategy memory update job (non-blocking, worker handles writes)."""
    ev = evaluation if isinstance(evaluation, dict) else {}
    # Exploration data is NOT training signal — unified gate (see evolution.learning_safety).
    if not safe_learning_write(ev.get("score"), ev, strict_missing_scope=True):
        return {
            "updated": False,
            "reason": "score_scope_not_execution",
            "strategy_key": _resolve_canonical(strategy),
            "strategy_stats_updated": False,
            "queued": False,
        }
    uid = str(ev.get("user_id", "anonymous")).strip() or "anonymous"
    is_success = bool(ev.get("is_success", False))

    key = _resolve_canonical(strategy)
    if not key:
        logger.debug("update_strategy_memory: skip unknown strategy from %s", type(strategy).__name__)
        return {
            "updated": False,
            "reason": "unknown_strategy",
            "strategy_key": None,
            "strategy_stats_updated": False,
            "queued": False,
        }
    workflow_id = str(ev.get("workflow_id", "")).strip()
    enqueue_result = await enqueue_memory_job(
        {
            "type": "strategy_update",
            "workflow_id": workflow_id,
            "idempotency_key": f"{workflow_id}:strategy_update" if workflow_id else "",
            "payload": {
                "user_id": uid,
                "strategy_key": key,
                "is_success": is_success,
                "score": ev.get("score"),
                "tags": ["strategy_update", key, "success" if is_success else "fail"],
                "context": {
                    "stage": normalize_execution_stage(ev.get("stage") or STAGE_FULL),
                    "score_scope": str(ev.get("score_scope") or "execution"),
                    **(
                        {"training_scope": str(ev["training_scope"])}
                        if isinstance(ev.get("training_scope"), str)
                        else {}
                    ),
                    **(
                        {"execution_scope": ev["execution_scope"]}
                        if isinstance(ev.get("execution_scope"), bool)
                        else {}
                    ),
                },
            },
        }
    )

    return {
        "updated": bool(enqueue_result.get("queued")),
        "strategy_key": key,
        "is_success": is_success,
        "strategy_stats_updated": True,
        "queued": bool(enqueue_result.get("queued")),
        "job_id": str(enqueue_result.get("job_id", "")),
        "idempotency_key": str(enqueue_result.get("idempotency_key", "")),
    }


async def update(strategy: Any, evaluation: Any) -> dict[str, Any]:
    """与 ``update_strategy_memory`` 同义的学习写入入口（命名对齐外部 ``evolution.learning.update`` 约定）。"""
    return await update_strategy_memory(strategy, evaluation)


__all__ = ["update", "update_strategy_memory", "get_strategy_stats", "update_strategy_stats"]

# 模块导入时加载一次
_load()
