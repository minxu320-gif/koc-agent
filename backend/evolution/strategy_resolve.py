"""Unified strategy resolution: only evolution + policy_decision (explainable, no ad-hoc dict walks)."""

from __future__ import annotations

from typing import Any, TypedDict


class StrategyExplainability(TypedDict, total=False):
    source: str
    path: str
    policy_field: str
    evolution_field: str
    note: str


class StrategyResolution(TypedDict):
    text: str
    explainability: StrategyExplainability


# policy_decision: only these keys may contribute to display text
_POLICY_TEXT_KEYS = ("summary", "planner_hint", "selected_strategy", "best_strategy")

# API / legacy wrapper: only these sub-keys are read from result["strategy"]
_WRAPPER_ALLOWED_KEYS = frozenset({"policy_decision", "evolution"})


def _text_from_policy_decision(policy_decision: dict[str, Any]) -> tuple[str, str]:
    """Return (text, field_name) using only whitelisted policy_decision fields."""
    for key in _POLICY_TEXT_KEYS:
        val = policy_decision.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip(), key
    return "", ""


def _unwrap_strategy_container(strategy: Any) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """If strategy is the API wrapper dict, return (evolution, policy_decision); ignore unknown keys."""
    if not isinstance(strategy, dict):
        return None, None
    unknown = [k for k in strategy if k not in _WRAPPER_ALLOWED_KEYS]
    evo = strategy.get("evolution") if isinstance(strategy.get("evolution"), dict) else None
    pd = strategy.get("policy_decision") if isinstance(strategy.get("policy_decision"), dict) else None
    return evo, pd


def _strategy_used_from_evolution(evolution: dict[str, Any]) -> tuple[str, str]:
    visualization = evolution.get("visualization")
    if not isinstance(visualization, dict):
        return "", ""
    used = visualization.get("strategy_used")
    if isinstance(used, str) and used.strip():
        return used.strip(), "evolution.visualization.strategy_used"
    return "", ""


def resolve_strategy_unified(
    *,
    evolution: dict[str, Any] | None = None,
    policy_decision: dict[str, Any] | None = None,
    strategy_wrapper: dict[str, Any] | None = None,
) -> StrategyResolution:
    """Resolve display strategy text from evolution and/or policy_decision only.

    If ``strategy_wrapper`` is provided, it may *only* supply nested ``evolution`` and
    ``policy_decision`` (same shape as API ``result['strategy']``). Other keys are ignored
    for resolution (backward compatible container).
    """
    explain: StrategyExplainability = {"source": "none", "path": "none"}

    evo_in: dict[str, Any] | None = evolution if isinstance(evolution, dict) else None
    pd_in: dict[str, Any] | None = policy_decision if isinstance(policy_decision, dict) else None

    if isinstance(strategy_wrapper, dict):
        wrap_evo, wrap_pd = _unwrap_strategy_container(strategy_wrapper)
        if evo_in is None:
            evo_in = wrap_evo
        if pd_in is None:
            pd_in = wrap_pd

    if evo_in:
        text, field_path = _strategy_used_from_evolution(evo_in)
        if text:
            explain = {
                "source": "evolution",
                "path": field_path,
                "evolution_field": field_path,
                "note": "strategy_used from evolution closed-loop visualization",
            }
            return {"text": text, "explainability": explain}

    if pd_in:
        text, field = _text_from_policy_decision(pd_in)
        if text:
            explain = {
                "source": "policy_decision",
                "path": f"policy_decision.{field}",
                "policy_field": field,
                "note": "display line built from whitelisted policy_decision fields only",
            }
            return {"text": text, "explainability": explain}

    explain["note"] = "no evolution.visualization.strategy_used and no whitelisted policy_decision text"
    return {"text": "", "explainability": explain}


def resolve_strategy_from_result(result: dict[str, Any]) -> StrategyResolution:
    """Resolve from a workflow result / execution_result dict (top-level keys)."""
    if not isinstance(result, dict):
        return {"text": "", "explainability": {"source": "none", "path": "invalid_result"}}

    evolution = result.get("evolution") if isinstance(result.get("evolution"), dict) else None
    policy_decision = result.get("policy_decision") if isinstance(result.get("policy_decision"), dict) else None
    strategy_wrapper = result.get("strategy") if isinstance(result.get("strategy"), dict) else None

    return resolve_strategy_unified(
        evolution=evolution,
        policy_decision=policy_decision,
        strategy_wrapper=strategy_wrapper,
    )
