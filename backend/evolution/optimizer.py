"""RL-lite optimizer that updates strategy values."""

from __future__ import annotations

from typing import Any

from evolution.evaluator import evaluate_feedback
from evolution.strategy_memory import get_strategy_memory


def optimize_strategy(
    user_id: str,
    policy_decision: dict[str, Any],
    feedback: dict[str, Any],
) -> dict[str, Any]:
    strategy_id = str(policy_decision.get("selected_strategy", "")).strip()
    if not strategy_id:
        return {"updated": False, "reason": "missing_strategy"}

    eval_result = evaluate_feedback(feedback)
    score = float(eval_result.get("score", eval_result.get("reward", 0.0)))
    success = bool(eval_result.get("success", False))
    policy = policy_decision.get("policy", {}) if isinstance(policy_decision.get("policy", {}), dict) else {}
    explore_rate = float(policy.get("explore_rate", policy_decision.get("epsilon", 0.2)))
    alpha = 0.25 if explore_rate > 0.2 else 0.15

    memory = get_strategy_memory()
    existing_rows = memory.list_by_user(user_id)
    existing_map = {str(row.get("strategy_id", "")): row for row in existing_rows}
    old_score = float((existing_map.get(strategy_id) or {}).get("value_estimate", 0.5))
    expected_new_score = old_score + alpha * (score - old_score)

    updated_record = memory.update_with_reward(
        user_id=user_id,
        strategy_id=strategy_id,
        reward=score,
        success=success,
        alpha=alpha,
        pattern=policy_decision.get("pattern", {}),
    )

    return {
        "updated": True,
        "strategy_id": strategy_id,
        "selection_mode": policy_decision.get("selection_mode", "unknown"),
        "policy": {
            "explore_rate": round(explore_rate, 6),
            "exploit_rate": round(max(0.0, 1.0 - explore_rate), 6),
        },
        "update_rule": {
            "formula": "new_score = old_score + alpha * (reward - old_score)",
            "old_score": round(old_score, 6),
            "alpha": round(alpha, 6),
            "reward": round(score, 6),
            "expected_new_score": round(max(0.0, min(1.0, expected_new_score)), 6),
            "new_score": round(float(updated_record.get("value_estimate", expected_new_score)), 6),
        },
        "score": round(score, 6),
        "evaluation": eval_result,
        "updated_record": updated_record,
    }
