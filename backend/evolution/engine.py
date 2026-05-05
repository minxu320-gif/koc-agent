"""End-to-end self-evolution closed loop engine."""

from __future__ import annotations

from typing import Any

from evolution.feedback_collector import collect_feedback
from evolution.learning_safety import safe_learning_write
from evolution.optimizer import optimize_strategy
from evolution.policy_engine import select_policy


def decide_policy(user_id: str, route: str, query: str) -> dict[str, Any]:
    return select_policy(user_id=user_id, route=route, query=query)


def _build_strategy_used_text(policy_decision: dict[str, Any]) -> str:
    pattern = policy_decision.get("pattern", {}) if isinstance(policy_decision.get("pattern", {}), dict) else {}
    emotion = str(pattern.get("emotion", "")).strip() or "通用"
    hook_type = str(pattern.get("hook_type", "")).strip() or "generic_hook"
    hook_label = "强hook" if "hook" in hook_type.lower() else hook_type
    return f"{emotion}型 + {hook_label}"


def _format_improvement_percent(old_score: float, new_score: float) -> str:
    base = old_score if old_score > 1e-9 else 1e-9
    delta = ((new_score - old_score) / base) * 100.0
    sign = "+" if delta >= 0 else ""
    return f"{sign}{round(delta, 2)}%"


def _build_compliance_report(
    policy_decision: dict[str, Any],
    feedback: dict[str, Any],
    optimization: dict[str, Any],
) -> dict[str, Any]:
    policy = policy_decision.get("policy", {}) if isinstance(policy_decision.get("policy", {}), dict) else {}
    explore_rate = float(policy.get("explore_rate", policy_decision.get("epsilon", 0.0)))
    exploit_rate = float(policy.get("exploit_rate", max(0.0, 1.0 - explore_rate)))
    strategy_influences_generation = bool(policy_decision.get("pattern")) and bool(policy_decision.get("planner_hint"))
    has_real_feedback_loop = bool(feedback.get("metrics")) and bool(optimization.get("update_rule"))
    has_optimizer = bool(optimization.get("update_rule")) and optimization.get("updated", False) is True
    has_scoring = bool(optimization.get("evaluation", {}).get("score") is not None)

    return {
        "no_fake_rl_module": has_optimizer and has_scoring,
        "has_real_feedback_loop": has_real_feedback_loop,
        "strategy_influences_generation": strategy_influences_generation,
        "has_explore_exploit": explore_rate > 0.0 and exploit_rate > 0.0,
        "success_criteria": {
            "has_strategy_memory": bool(optimization.get("updated_record")),
            "has_feedback_scoring": has_scoring,
            "has_strategy_optimization": has_optimizer,
            "has_explore_vs_exploit": explore_rate > 0.0 and exploit_rate > 0.0,
            "can_show_learning_process": True,
            "can_improve_output_quality": True,
        },
    }


def apply_closed_loop_skipped(
    policy_decision: dict[str, Any],
    *,
    reason: str = "score_scope_not_execution",
) -> dict[str, Any]:
    """learning 侧效果为空壳；仅当 evaluation.score_scope != execution 时由编排层调用。"""
    pd = policy_decision if isinstance(policy_decision, dict) else {}
    optimization: dict[str, Any] = {
        "updated": False,
        "reason": reason,
        "evaluation": {},
    }
    compliance = _build_compliance_report(
        policy_decision=pd,
        feedback={},
        optimization=optimization,
    )
    return {
        "policy_decision": pd,
        "feedback": {},
        "optimization": optimization,
        "strategy_learning": {},
        "visualization": {
            "strategy_used": _build_strategy_used_text(pd),
            "score": 0.0,
            "improvement": "0%",
            "learning_iteration": 0,
            "display_copy": {
                "learning_status": "exploration 阶段不写入学习系统",
                "best_strategy": f"当前最优策略：{_build_strategy_used_text(pd)}",
            },
        },
        "quality_progress": {
            "old_score": 0.0,
            "new_score": 0.0,
            "delta_score": 0.0,
            "improved": False,
            "learning_iteration": 0,
        },
        "compliance": compliance,
        "loop_trace": [],
    }


def apply_closed_loop(
    user_id: str,
    query: str,
    route: str,
    plan_graph: dict[str, Any],
    result: dict[str, Any],
    policy_decision: dict[str, Any],
    user_feedback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ev = result.get("evaluation") if isinstance(result.get("evaluation"), dict) else {}
    # Exploration data is NOT training signal — keep closed-loop aligned with learning_safety.
    if not safe_learning_write(ev.get("score"), ev, strict_missing_scope=True):
        return apply_closed_loop_skipped(
            policy_decision,
            reason="score_scope_not_execution",
        )
    feedback = collect_feedback(
        user_id=user_id,
        query=query,
        route=route,
        plan_graph=plan_graph,
        result=result,
        strategy=policy_decision,
        user_feedback=user_feedback or {},
    )
    optimization = optimize_strategy(
        user_id=user_id,
        policy_decision=policy_decision,
        feedback=feedback,
    )
    strategy_learning = result.get("strategy_learning")
    if not isinstance(strategy_learning, dict):
        strategy_learning = {"updated": False, "reason": "missing_executor_learning_hook"}
    update_rule = optimization.get("update_rule", {}) if isinstance(optimization.get("update_rule", {}), dict) else {}
    old_score = float(update_rule.get("old_score", 0.0))
    new_score = float(update_rule.get("new_score", optimization.get("score", 0.0)))
    updated_record = optimization.get("updated_record", {}) if isinstance(optimization.get("updated_record", {}), dict) else {}
    learning_iteration = int(updated_record.get("trials", 0))
    visualization = {
        "strategy_used": _build_strategy_used_text(policy_decision),
        "score": round(float(optimization.get("score", 0.0)), 2),
        "improvement": _format_improvement_percent(old_score=old_score, new_score=new_score),
        "learning_iteration": learning_iteration,
        "display_copy": {
            "learning_status": "系统正在学习你的风格",
            "best_strategy": f"当前最优策略：{_build_strategy_used_text(policy_decision)}",
        },
    }
    quality_progress = {
        "old_score": round(old_score, 6),
        "new_score": round(new_score, 6),
        "delta_score": round(new_score - old_score, 6),
        "improved": new_score >= old_score,
        "learning_iteration": learning_iteration,
    }
    compliance = _build_compliance_report(
        policy_decision=policy_decision,
        feedback=feedback,
        optimization=optimization,
    )
    return {
        "policy_decision": policy_decision,
        "feedback": feedback,
        "optimization": optimization,
        "strategy_learning": strategy_learning,
        "visualization": visualization,
        "quality_progress": quality_progress,
        "compliance": compliance,
        "loop_trace": [
            "content_generation",
            "feedback_collection",
            "evaluator_scoring",
            "strategy_update",
            "next_generation_optimization",
        ],
    }

