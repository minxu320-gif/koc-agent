"""Evaluation 统一契约：**唯一归一化入口** 为 ``normalize_evaluation``。

字段分工（禁止混用）：

- ``score_scope``（API 中与 ``training_scope`` 同值的别名）：**仅**训练分层标签
  （exploration / decision / execution）；**不得**用于 UI 可见性或折线图闸门。
- ``execution_scope``：**仅**表示「是否为可比的完整执行向评分」，供 learning / strategy /
  策略记忆 / 折线图等使用。
- ``ui_scope``（visible / hidden）：**仅**前端展示是否允许露出文案与布局；**不得**反向推导训练标签。

编排层、executor 出口、HTTP/SSE 组装路径应调用 ``normalize_evaluation`` 再写入 dict；
公共视图是否隐藏数值分使用 ``should_redact_evaluation_scores_for_public_ui``（基于
``execution_scope`` + ``ui_scope``），禁止手写 ``score_scope == …`` 判断 UI。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

from evolution.evaluator import (
    STAGE_FULL,
    derive_execution_scope_from_training_scope,
    infer_score_scope_for_normalized_stage,
    normalize_execution_stage,
    ui_scope_for_execution_stage,
)


@dataclass(frozen=True)
class EvaluationContract:
    """语义快照：核心标量与闸门字段均由 ``normalize_evaluation`` 唯一产出。

    ``training_scope`` 为训练标签真源；``to_api_core_fields`` 仍将同名值写入 ``score_scope`` 键以兼容旧客户端，
    但该键语义上等价于训练标签而非 UI 开关。
    """

    score: float
    training_scope: str
    execution_scope: bool
    ui_scope: str
    is_valid_execution: bool

    def to_api_core_fields(self) -> dict[str, Any]:
        """写入 ``payload[\"evaluation\"]`` 的核心契约字段（不含 feedback/stage 等编排扩展）。"""
        return {
            "score": self.score if math.isfinite(self.score) else 0.0,
            "score_scope": self.training_scope,
            "training_scope": self.training_scope,
            "execution_scope": self.execution_scope,
            "ui_scope": self.ui_scope,
            "is_valid_execution": self.is_valid_execution,
        }


def should_redact_evaluation_scores_for_public_ui(contract: EvaluationContract) -> bool:
    """公共 HTTP/SSE 视图是否应抹去数值分（score / run_score 等）。

    基于 ``execution_scope`` 与 ``ui_scope``，**不**读取 ``score_scope`` / ``training_scope`` 做 UI 分支。
    """
    return (not contract.execution_scope) or contract.ui_scope == "hidden"


def _clamp_unit_score(score_like: Any) -> float:
    if score_like is None:
        return float("nan")
    try:
        x = float(score_like)
    except (TypeError, ValueError):
        return float("nan")
    if not math.isfinite(x):
        return float("nan")
    return round(max(0.0, min(1.0, x)), 4)


def resolve_evaluation_stage_for_api(
    evaluation: Mapping[str, Any],
    workflow_evaluation: Mapping[str, Any] | None,
) -> str:
    """规范化 ``evaluation.stage`` / ``workflow_evaluation.execution_stage``。"""
    ev_stage = evaluation.get("stage")
    if ev_stage is not None and str(ev_stage).strip():
        return normalize_execution_stage(ev_stage)
    if workflow_evaluation:
        ex = workflow_evaluation.get("execution_stage")
        if ex is not None and str(ex).strip():
            return normalize_execution_stage(ex)
    return normalize_execution_stage(STAGE_FULL)


def normalize_evaluation(
    evaluation: Any,
    *,
    workflow_evaluation: Mapping[str, Any] | None = None,
) -> EvaluationContract:
    """将 executor / workflow_evaluation 视图合并并归一为唯一契约。

    - ``training_scope``：优先 ``training_scope`` → ``score_scope`` → 由 stage 推断。
    - ``execution_scope``：显式 bool 优先，否则 **仅** 由 ``derive_execution_scope_from_training_scope(training_scope)`` 推导。
    - ``ui_scope``：显式 ``visible``/``hidden`` 优先，否则 ``ui_scope_for_execution_stage(stage)``。
    - ``is_valid_execution``：``execution_scope`` 且 ``score`` 为有限数值。
    """
    ev: Mapping[str, Any] = evaluation if isinstance(evaluation, dict) else {}
    we = workflow_evaluation if isinstance(workflow_evaluation, dict) else None

    stage_exec = resolve_evaluation_stage_for_api(ev, we)

    ts = ev.get("training_scope")
    if not isinstance(ts, str) or not ts.strip():
        ts = we.get("training_scope") if we else None
    if not isinstance(ts, str) or not ts.strip():
        ts = ev.get("score_scope")
    if not isinstance(ts, str) or not ts.strip():
        ts = we.get("score_scope") if we else None
    if not isinstance(ts, str) or not ts.strip():
        ts = infer_score_scope_for_normalized_stage(stage_exec)
    training_scope = str(ts).strip().lower()

    es = ev.get("execution_scope")
    if not isinstance(es, bool):
        es = we.get("execution_scope") if we else None
    execution_scope = es if isinstance(es, bool) else derive_execution_scope_from_training_scope(training_scope)

    us = ev.get("ui_scope")
    if us is None and we is not None:
        us = we.get("ui_scope")
    ui_scope = us if us in ("visible", "hidden") else ui_scope_for_execution_stage(stage_exec)

    raw_score = ev.get("score")
    if raw_score is None and we is not None:
        raw_score = we.get("score")
    if raw_score is None and we is not None:
        raw_score = we.get("run_score")
    score = _clamp_unit_score(raw_score)

    is_valid_execution = bool(execution_scope and math.isfinite(score))

    return EvaluationContract(
        score=score,
        training_scope=training_scope,
        execution_scope=execution_scope,
        ui_scope=ui_scope,
        is_valid_execution=is_valid_execution,
    )


__all__ = [
    "EvaluationContract",
    "normalize_evaluation",
    "resolve_evaluation_stage_for_api",
    "should_redact_evaluation_scores_for_public_ui",
]
