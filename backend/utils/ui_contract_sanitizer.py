"""UI 安全契约层：对外 payload 统一递归脱敏。

是否剥离数值分由 ``normalize_evaluation`` + ``should_redact_evaluation_scores_for_public_ui`` 决定
（``execution_scope`` / ``ui_scope``），**禁止**用 ``score_scope`` / ``training_scope`` 手写 UI 分支。

业务逻辑仍可使用完整 ``evaluation``；凡进入 HTTP/SSE 的 dict 应在出口调用 ``sanitize_for_ui``。
"""

from __future__ import annotations

import copy
from typing import Any

from utils.evaluation_contract import normalize_evaluation, should_redact_evaluation_scores_for_public_ui
_SCORE_SIGNAL_KEYS = frozenset(
    {
        "score",
        "run_score",
        "dimensions",
        "details",
        "breakdown",
        # 与 executor output 对齐：非 execution 语义下不向 UI 暴露聚合分
        "final_score",
    }
)


_EVAL_SHAPE_MARKERS = frozenset(
    {
        "execution_scope",
        "ui_scope",
        "training_scope",
        "score_scope",
        "stage",
        "dimensions",
        "feedback",
        "is_valid_execution",
    }
)


def _looks_like_evaluation_dict(d: dict[str, Any]) -> bool:
    if not d.keys() & _EVAL_SHAPE_MARKERS:
        return False
    return ("score" in d) or ("run_score" in d)


def _strip_non_execution_scores(d: dict[str, Any]) -> None:
    if not _looks_like_evaluation_dict(d):
        return
    ec = normalize_evaluation(d, workflow_evaluation=None)
    if not should_redact_evaluation_scores_for_public_ui(ec):
        return
    for k in _SCORE_SIGNAL_KEYS:
        d.pop(k, None)


def _walk(obj: Any) -> None:
    if isinstance(obj, dict):
        _strip_non_execution_scores(obj)
        for v in obj.values():
            _walk(v)
    elif isinstance(obj, list):
        for item in obj:
            _walk(item)


def sanitize_for_ui(payload: dict) -> dict[str, Any]:
    """
    递归遍历 evaluation 形节点：当 ``should_redact_evaluation_scores_for_public_ui`` 为真时，
    删除 ``score`` / ``run_score`` / ``dimensions`` / ``details`` / ``breakdown`` / ``final_score``。

    闸门来自 ``execution_scope`` + ``ui_scope``（经 ``normalize_evaluation``），不用 ``score_scope``。
    返回 **深拷贝**，不修改传入对象（避免污染 learning 侧引用）。
    """
    if not isinstance(payload, dict):
        return {}
    out: dict[str, Any] = copy.deepcopy(payload)
    _walk(out)
    return out


__all__ = ["sanitize_for_ui"]
