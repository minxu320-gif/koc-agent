"""统一学习写入安全层：禁止用 exploration / decision 信号训练策略或写入训练向记忆。

闸门仅依据 ``normalize_evaluation(...).execution_scope``（与 API 契约对齐），
**禁止**用 ``score_scope`` / ``training_scope`` 字符串与 UI 逻辑耦合。
"""

from __future__ import annotations

import logging
from typing import Any

from utils.evaluation_contract import normalize_evaluation

logger = logging.getLogger(__name__)


def _dict_has_scope_hints(d: dict[str, Any]) -> bool:
    if "execution_scope" in d:
        return True
    return any(str(d.get(k) or "").strip() for k in ("training_scope", "score_scope", "stage"))


def safe_learning_write(
    score: Any,
    context: Any,
    *,
    strict_missing_scope: bool = True,
) -> bool:
    """若允许执行学习相关写入则返回 True；否则返回 False（调用方应 no-op）。"""
    _ = score
    if not isinstance(context, dict):
        if strict_missing_scope:
            logger.info("SKIP_LEARNING: non-dict context — not treated as training signal")
            return False
        return True
    if strict_missing_scope and not _dict_has_scope_hints(context):
        logger.info("SKIP_LEARNING: missing evaluation scope hints — not treated as training signal")
        return False
    ec = normalize_evaluation(context, workflow_evaluation=None)
    if not ec.execution_scope:
        logger.info(
            "SKIP_LEARNING: execution_scope=False (training_scope=%s)",
            ec.training_scope,
        )
        return False
    return True


def learning_writes_allowed(training_label: str | None) -> bool:
    """字符串级快捷判断：将标签并入最小 dict 后走 ``normalize_evaluation``。"""
    ec = normalize_evaluation(
        {"training_scope": (training_label or "").strip().lower(), "score": 0.0},
        workflow_evaluation=None,
    )
    return ec.execution_scope


__all__ = ["safe_learning_write", "learning_writes_allowed"]
