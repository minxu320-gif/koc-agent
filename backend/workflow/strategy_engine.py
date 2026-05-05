"""Strategy Engine：Task Understanding 之后、Planner 之前 — 增长策略「决策核心」编排入口。

串联 ``evolution.strategy_engine.decide_strategy`` 与 ``decide_policy``，写入 ``planner_input``。
多轮下的强制换范式等**控制流**由 ``workflow.loop_controller`` 触发（``force_canonical``），本模块执行决策、不替代 loop 编排。
与 ``evolution/strategy_engine.py``（内核）区分：本文件为 workflow 层编排。

数据流（与 SSE 四段对齐）::

    1. ``strategy_engine_load_decision_context`` — 一次拉齐闭环 stats、RL ``row_map``、
       成功/失败模式（原在 ``decide_strategy`` 内分散 I/O，易导致重复读与耗时不透明）。
    2. ``strategy_engine_run_growth`` — ``decide_strategy``（纯融合 + 随机探索，无额外记忆 I/O）。
    3. ``strategy_engine_run_policy`` — ``select_policy`` 细粒度臂。
    4. ``assemble_strategy_engine_output`` — 合并 planner_hint / reasoning。
"""

from __future__ import annotations

from typing import Any

# MODIFIED: 增长范式 + bandit 双源
from evolution.engine import decide_policy
from evolution.learning import get_strategy_stats
from evolution.learning_safety import learning_writes_allowed
from evolution.strategy_engine import decide_strategy
from evolution.strategy_memory import get_strategy_memory
from memory.service import retrieve_strategy_pattern_memory


def learning_updates_allowed_for_score_scope(score_scope: str | None) -> bool:
    """仅 execution 阶段的评估允许触发 learning / update_strategy_memory / closed_loop 副作用。"""
    # Exploration data is NOT training signal — delegated to evolution.learning_safety.
    return learning_writes_allowed(score_scope)


def _ensure_task_spec(task_understanding: dict[str, Any] | None) -> dict[str, Any]:
    tu = task_understanding if isinstance(task_understanding, dict) else {}
    if tu.get("task_type"):
        return tu
    return {
        "task_type": "unknown",
        "subtasks": tu.get("subtasks") if isinstance(tu.get("subtasks"), list) else [],
        "generation_mode": str(tu.get("generation_mode", "PREVIEW_ONLY")).strip().upper() or "PREVIEW_ONLY",
        "intent_confidence": float(tu.get("intent_confidence", 0.55) or 0.55),
        "reasoning": tu.get("reasoning") or "legacy_router：无结构化 task_spec",
    }


def strategy_engine_load_memory(user_id: str) -> Any:
    """仅读取范式级闭环统计（旧入口）。完整策略决策请用 ``strategy_engine_load_decision_context``。"""
    return get_strategy_stats(user_id)


def strategy_engine_load_decision_context(user_id: str, query: str) -> dict[str, Any]:
    """阶段 1：单次 I/O 拉齐 ``decide_strategy`` 所需输入，避免内核内重复 ``get_strategy_stats`` / 模式检索。

    返回的 dict 含 ``strategy_stats``、``row_map``、``successful_patterns``、``failed_patterns``，
    可直接作为 ``decide_strategy(..., memory=...)`` 的 memory 参数。
    """
    uid = (user_id or "anonymous").strip() or "anonymous"
    q = query or ""
    stats_blob = get_strategy_stats(uid)
    st = stats_blob.get("strategy_stats") if isinstance(stats_blob.get("strategy_stats"), dict) else {}
    mem = get_strategy_memory()
    user_rows = mem.list_by_user(uid)
    row_map = {
        str(r.get("strategy_id", "")): r
        for r in user_rows
        if isinstance(r, dict) and r.get("strategy_id")
    }
    bundle = retrieve_strategy_pattern_memory(uid, q)
    ok = list(bundle.get("successful_patterns") or [])
    bad = list(bundle.get("failed_patterns") or [])
    return {
        "strategy_stats": st,
        "row_map": row_map,
        "successful_patterns": ok,
        "failed_patterns": bad,
    }


def strategy_engine_run_growth(
    tu: dict[str, Any],
    *,
    route: str,
    query: str,
    user_id: str,
    memory: Any,
    force_canonical: str | None = None,
) -> dict[str, Any]:
    """阶段 2：增长范式 decide_strategy（可能触发 retrieve_strategy_pattern_memory 等，通常最慢）。"""
    return decide_strategy(
        tu,
        {"query": query, "route": route, "user_id": user_id},
        memory,
        force_canonical=force_canonical,
    )


def strategy_engine_run_policy(*, user_id: str, route: str, query: str) -> dict[str, Any]:
    """阶段 3：细粒度臂 decide_policy。"""
    return decide_policy(user_id=user_id, route=route, query=query)


def assemble_strategy_engine_output(
    tu: dict[str, Any],
    growth: dict[str, Any],
    policy_decision: dict[str, Any],
) -> dict[str, Any]:
    """阶段 4：合并 hints、growth_strategy 块与 reasoning（纯 CPU，通常很快）。"""
    bandit_hint = str(policy_decision.get("planner_hint", "") or "").strip()
    policy_decision["planner_hint"] = str(growth.get("policy_hint", "") or bandit_hint).strip() or bandit_hint
    policy_decision["growth_strategy"] = {
        "selected_strategy": growth.get("selected_strategy"),
        "strategy_score": growth.get("strategy_score"),
        "reasoning": growth.get("reasoning"),
    }
    ic = float(tu.get("intent_confidence", 0.72) or 0.72)
    ic = max(0.0, min(1.0, ic))
    explore = float(
        (policy_decision.get("policy") or {}).get("explore_rate", policy_decision.get("epsilon", 0.2))
    )
    exploration_effective = round(explore * (0.45 + 0.55 * ic), 6)
    task_type = str(tu.get("task_type", "unknown"))
    fc = growth.get("forced_canonical") if isinstance(growth, dict) else None
    reasoning = (
        f"task_type={task_type}；intent_confidence={ic:.2f}；"
        f"growth={growth.get('selected_strategy')}({growth.get('strategy_score')})；"
        f"bandit_explore={explore:.3f}→effective={exploration_effective:.3f}；"
        f"arm_strategy_id={policy_decision.get('selected_strategy', '')}"
        + (f"；低分重塑强制={fc}" if fc else "")
    )
    return {
        "policy_decision": policy_decision,
        "growth_decision": growth,
        "task_type": task_type,
        "intent_confidence": ic,
        "exploration_effective": exploration_effective,
        "reasoning": reasoning,
        "loop_stage": "strategy_engine",
    }


# MODIFIED: 先范式后 arm，planner_hint 以 growth 为准
def run_strategy_engine(
    task_understanding: dict[str, Any] | None,
    *,
    route: str,
    query: str,
    user_id: str,
    force_canonical: str | None = None,
) -> dict[str, Any]:
    """结合任务理解与 UCB bandit 策略记忆，输出 policy_decision + 可解释 reasoning。

    intent_confidence 越低，对 explore_rate 做保守缩放（减少在不确定意图下的随机探索）。

    每轮调用前读取 ``get_strategy_stats(user_id)`` 并传入 ``decide_strategy``：
    上一轮 ``update_strategy_memory`` 写入的成功/失败计数会抬高或压低对应范式先验。

    ``force_canonical``：上一轮评分过低时由控制闭环传入，强制切换增长范式（如 emotion→information）。
    """
    tu = _ensure_task_spec(task_understanding)
    memory = strategy_engine_load_decision_context(user_id, query)
    growth = strategy_engine_run_growth(
        tu, route=route, query=query, user_id=user_id, memory=memory, force_canonical=force_canonical
    )
    policy_decision = strategy_engine_run_policy(user_id=user_id, route=route, query=query)
    return assemble_strategy_engine_output(tu, growth, policy_decision)


def merge_strategy_into_planner_input(planner_input: dict[str, Any], engine_output: dict[str, Any]) -> None:
    """将策略引擎结果写入 planner_input（Planner / Executor 沿用原字段名）。"""
    p = engine_output.get("policy_decision")
    if not isinstance(p, dict):
        return
    growth = engine_output.get("growth_decision")
    canon = ""
    if isinstance(growth, dict):
        canon = str(growth.get("selected_strategy", "") or "").strip()
    planner_input["selected_strategy"] = p.get("selected_strategy", "")
    planner_input["best_strategy"] = p.get("best_strategy", "")
    hint = str(p.get("planner_hint", "") or "").strip()
    planner_input["policy_hint"] = hint
    # MODIFIED（四）：Planner 显式接入增长范式 + 一句话策略
    planner_input["strategy"] = canon or str(planner_input.get("selected_strategy", "") or "").strip()
    planner_input["strategy_engine"] = engine_output
