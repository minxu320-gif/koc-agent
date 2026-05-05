"""Execution 之后的轻量自评，为闭环提供显式 run_score 与 reasoning。

# NEW（增长闭环）：启发式 run_score，并写入 feedback 的 metrics 供策略更新使用。
"""

from __future__ import annotations

from typing import Any

from evolution.evaluator import (
    evaluate_result,
    infer_evaluation_stage,
    normalize_execution_stage,
    route_to_stage,
)
from utils.evaluation_contract import normalize_evaluation


def evaluate_workflow_run(
    *,
    query: str,
    route: str,
    result: dict[str, Any],
    task_spec: dict[str, Any] | None = None,
    strategy_engine: dict[str, Any] | None = None,
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """基于 evolution.evaluator 的多维评分，并保留 workflow 侧审计字段。

    若已在 Executor 后调用过 ``evaluate_result``，可传入 ``evaluation`` 避免重复计算。
    """
    ev = evaluation if isinstance(evaluation, dict) and "score" in evaluation else evaluate_result(result, route)
    if isinstance(ev, dict) and not ev.get("stage"):
        r = str(route or "full").strip().lower()
        ev = {
            **ev,
            "stage": infer_evaluation_stage(result, route) if r == "full" else route_to_stage(route),
        }
    if isinstance(ev, dict):
        ev = {**ev, "stage": normalize_execution_stage(ev.get("stage"))}

    out = result.get("output") if isinstance(result.get("output"), dict) else {}
    content_text = str(out.get("content_text", "") if isinstance(out, dict) else "")
    analysis_text = str(out.get("analysis_text", "") if isinstance(out, dict) else "")
    content_len = len(content_text.strip())
    analysis_len = len(analysis_text.strip())
    failed = result.get("execution_meta", {})
    failed_nodes = failed.get("failed_nodes", []) if isinstance(failed, dict) else []

    tu = task_spec if isinstance(task_spec, dict) else {}
    ic = float(tu.get("intent_confidence", 0.7) or 0.7)
    ic = max(0.0, min(1.0, ic))

    se = strategy_engine if isinstance(strategy_engine, dict) else {}
    sid = ""
    pd = se.get("policy_decision")
    if isinstance(pd, dict):
        sid = str(pd.get("selected_strategy", ""))

    exec_stage = normalize_execution_stage(ev.get("stage"))
    ec = normalize_evaluation(ev, workflow_evaluation=None)

    reasoning = (
        f"score={ev['score']:.2f}；success={ev.get('is_success')}；intent_conf={ic:.2f}；"
        f"dim={ev.get('dimensions')}；route={route}；execution_stage={exec_stage}；"
        f"content_len={content_len}；analysis_len={analysis_len}；"
        f"failed_nodes={len(failed_nodes)}；strategy={sid or 'n/a'}"
    )
    return {
        "score": ev["score"],
        "score_scope": ec.training_scope,
        "training_scope": ec.training_scope,
        "execution_scope": ec.execution_scope,
        "ui_scope": ec.ui_scope,
        "dimensions": ev["dimensions"],
        "feedback": ev["feedback"],
        "is_success": ev["is_success"],
        "run_score": ev["score"],
        "execution_stage": exec_stage,
        "signals": {
            "content_len": content_len,
            "analysis_len": analysis_len,
            "failed_node_count": len(failed_nodes),
        },
        "task_type": tu.get("task_type"),
        "intent_confidence": round(ic, 4),
        "reasoning": reasoning,
        "loop_stage": "evaluation",
    }
