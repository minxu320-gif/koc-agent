"""Policy engine: explore vs exploit strategy selection."""

from __future__ import annotations

import math
import random
from typing import Any

from evolution.strategy_memory import get_strategy_memory

BASE_STRATEGIES = {
    "analysis": ["insight_first", "benchmark_focus", "persona_focus"],
    "topic": ["trend_hook", "painpoint_hook", "scenario_hook"],
    "content": ["benefit_first", "conflict_opening", "question_cta"],
    "full": ["benefit_first", "conflict_opening", "question_cta", "trend_hook"],
}

STRATEGY_HINTS = {
    "insight_first": "优先产出可量化洞察，再进入内容创作",
    "benchmark_focus": "加入竞品对比视角，强化差异化建议",
    "persona_focus": "强化目标人群画像，聚焦单一高价值受众",
    "trend_hook": "优先使用趋势钩子与时效语句提高打开率",
    "painpoint_hook": "前3秒直击痛点，快速建立共鸣",
    "scenario_hook": "通过真实场景切入降低理解成本",
    "benefit_first": "标题与开头先给收益结果，再解释方法",
    "conflict_opening": "用冲突反差开场，增强停留与互动意愿",
    "question_cta": "结尾加入二选一问题，放大评论触发率",
}

STRATEGY_PATTERNS = {
    "insight_first": {"hook_type": "data_hook", "emotion": "trust", "topic_category": "analysis"},
    "benchmark_focus": {"hook_type": "comparison_hook", "emotion": "confidence", "topic_category": "analysis"},
    "persona_focus": {"hook_type": "persona_hook", "emotion": "empathy", "topic_category": "analysis"},
    "trend_hook": {"hook_type": "trend_hook", "emotion": "curiosity", "topic_category": "trend"},
    "painpoint_hook": {"hook_type": "painpoint_hook", "emotion": "urgency", "topic_category": "problem_solving"},
    "scenario_hook": {"hook_type": "scenario_hook", "emotion": "identification", "topic_category": "lifestyle"},
    "benefit_first": {"hook_type": "benefit_hook", "emotion": "desire", "topic_category": "conversion"},
    "conflict_opening": {"hook_type": "conflict_hook", "emotion": "surprise", "topic_category": "story"},
    "question_cta": {"hook_type": "question_hook", "emotion": "interaction", "topic_category": "community"},
}

STRATEGY_ARMS = ["情绪型", "干货型", "反转型"]
ARM_TO_STRATEGIES = {
    "情绪型": ["painpoint_hook", "question_cta", "scenario_hook"],
    "干货型": ["benefit_first", "insight_first", "benchmark_focus"],
    "反转型": ["conflict_opening", "trend_hook", "persona_focus"],
}


def _explore_rate_from_experience(total_trials: int) -> float:
    if total_trials <= 0:
        return 0.2
    return max(0.05, 0.2 / (1.0 + (total_trials / 20.0)))


def _ucb_score(avg_score: float, arm_trials: int, total_trials: int) -> float:
    if arm_trials <= 0:
        return 10.0  # cold start priority
    bonus = math.sqrt((2.0 * math.log(max(2, total_trials + 1))) / arm_trials)
    return avg_score + bonus


def _select_arm_by_bandit(
    candidates: list[str],
    row_map: dict[str, dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    total_trials = 0
    arm_stats: dict[str, dict[str, float | int]] = {}
    candidate_set = set(candidates)

    for arm in STRATEGY_ARMS:
        arm_sids = [sid for sid in ARM_TO_STRATEGIES.get(arm, []) if sid in candidate_set]
        arm_rows = [row_map.get(sid, {}) for sid in arm_sids]
        arm_trials = sum(int((row or {}).get("trials", 0)) for row in arm_rows)
        arm_avg_score = 0.0
        if arm_sids:
            arm_avg_score = sum(
                float(((row_map.get(sid) or {}).get("performance", {}) or {}).get("avg_score", 0.0))
                for sid in arm_sids
            ) / max(1, len(arm_sids))
        total_trials += arm_trials
        arm_stats[arm] = {
            "arm": arm,
            "arm_trials": arm_trials,
            "avg_score": round(arm_avg_score, 6),
            "ucb_score": 0.0,
        }

    for arm in STRATEGY_ARMS:
        arm_trials = int(arm_stats[arm]["arm_trials"])
        avg_score = float(arm_stats[arm]["avg_score"])
        arm_stats[arm]["ucb_score"] = round(_ucb_score(avg_score, arm_trials, total_trials), 6)

    selected_arm = max(STRATEGY_ARMS, key=lambda arm: float(arm_stats[arm]["ucb_score"]))
    arm_candidates = [sid for sid in ARM_TO_STRATEGIES.get(selected_arm, []) if sid in candidate_set]
    if not arm_candidates:
        arm_candidates = candidates
    arm_best_strategy = max(
        arm_candidates,
        key=lambda sid: float((row_map.get(sid) or {}).get("value_estimate", 0.5)),
    )
    return selected_arm, {
        "arms": STRATEGY_ARMS,
        "selected_arm": selected_arm,
        "arm_stats": arm_stats,
        "arm_best_strategy": arm_best_strategy,
    }


def mutate_strategy(strategy_id: str, route_key: str) -> dict[str, Any]:
    """Strategy mutation for innovation simulation."""
    base_pattern = STRATEGY_PATTERNS.get(
        strategy_id,
        {"hook_type": "generic_hook", "emotion": "neutral", "topic_category": route_key},
    )
    hook_pool = ["trend_hook", "painpoint_hook", "conflict_hook", "question_hook", "benefit_hook", "scenario_hook"]
    emotion_pool = ["curiosity", "urgency", "trust", "surprise", "desire", "interaction", "empathy"]
    category_pool = ["trend", "problem_solving", "story", "conversion", "community", route_key]

    new_pattern = {
        "hook_type": random.choice(hook_pool),
        "emotion": random.choice(emotion_pool),
        "topic_category": random.choice(category_pool),
    }
    mutant_id = f"mutant_{strategy_id}_{abs(hash((strategy_id, new_pattern['hook_type'], new_pattern['emotion']))) % 100000}"
    planner_hint = (
        "执行创新变异策略："
        f"hook={new_pattern['hook_type']}，emotion={new_pattern['emotion']}，category={new_pattern['topic_category']}，"
        f"并保留原策略优势（base={base_pattern.get('hook_type', 'generic_hook')}）"
    )
    return {
        "strategy_id": mutant_id,
        "base_strategy_id": strategy_id,
        "pattern": new_pattern,
        "planner_hint": planner_hint,
    }


def select_policy(user_id: str, route: str, query: str) -> dict[str, Any]:
    memory = get_strategy_memory()
    route_key = route if route in BASE_STRATEGIES else "full"
    candidates = BASE_STRATEGIES[route_key]

    user_rows = memory.list_by_user(user_id)
    row_map = {str(row.get("strategy_id", "")): row for row in user_rows}

    total_trials = sum(int(row.get("trials", 0)) for row in user_rows)
    explore_rate = _explore_rate_from_experience(total_trials)
    exploit_rate = round(max(0.0, 1.0 - explore_rate), 6)

    for strategy_id in candidates:
        memory.ensure(
            user_id,
            strategy_id,
            metadata={"route": route_key},
            pattern=STRATEGY_PATTERNS.get(strategy_id, {}),
        )

    selected_arm, bandit_info = _select_arm_by_bandit(candidates=candidates, row_map=row_map)
    bandit_best_strategy = str(bandit_info.get("arm_best_strategy", "")).strip()
    best_strategy = bandit_best_strategy or max(
        candidates,
        key=lambda sid: float((row_map.get(sid) or {}).get("value_estimate", 0.5)),
    )
    # RL core: if random() < explore_rate -> use new strategy; else use best strategy.
    mutated: dict[str, Any] | None = None
    if random.random() < explore_rate:
        if random.random() < 0.35:
            mutated = mutate_strategy(best_strategy, route_key=route_key)
            selected = str(mutated.get("strategy_id", "")).strip() or best_strategy
            memory.ensure(
                user_id,
                selected,
                metadata={"route": route_key, "mutation_of": best_strategy},
                pattern=mutated.get("pattern", {}),
            )
        else:
            new_candidates = [sid for sid in candidates if sid != best_strategy]
            selected = random.choice(new_candidates if new_candidates else candidates)
        mode = "explore"
    else:
        selected = best_strategy
        mode = "exploit"

    if mutated and selected == str(mutated.get("strategy_id", "")).strip():
        planner_hint = str(mutated.get("planner_hint", "")).strip()
        pattern = mutated.get("pattern", {}) if isinstance(mutated.get("pattern", {}), dict) else {}
    else:
        planner_hint = STRATEGY_HINTS.get(selected, "优先提升开头吸引力与结尾互动触发")
        pattern = STRATEGY_PATTERNS.get(
            selected,
            {"hook_type": "generic_hook", "emotion": "neutral", "topic_category": route_key},
        )

    return {
        "policy": {
            "explore_rate": round(explore_rate, 6),
            "exploit_rate": exploit_rate,
        },
        "bandit": {
            "algorithm": "ucb1",
            "selected_arm": selected_arm,
            "arms": bandit_info.get("arms", STRATEGY_ARMS),
            "arm_stats": bandit_info.get("arm_stats", {}),
        },
        "selected_strategy": selected,
        "pattern": pattern,
        "selection_mode": mode,
        "epsilon": round(explore_rate, 6),  # backward compatibility
        "candidates": candidates,
        "best_strategy": best_strategy,
        "mutation": mutated or {},
        "planner_hint": planner_hint,
        "query_digest": query.strip()[:80],
    }


def select_strategy(user_id: str, route: str, query: str) -> dict[str, Any]:
    """Alias for compatibility with agent-level strategy selection."""
    return select_policy(user_id=user_id, route=route, query=query)
