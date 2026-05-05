"""根据路由与规划图推断本轮「预期 score_scope」，用于 ContextVar 阻断 exploration 阶段的记忆写入。"""

from __future__ import annotations

from typing import Any


def expected_score_scope_for_plan(route: str, plan_graph: dict[str, Any] | None) -> str:
    """与 evaluate_result 的 execution 语义对齐：含非 preview 的 content 节点 → execution，否则 exploration。"""
    r = str(route or "full").strip().lower()
    if r == "topic":
        return "exploration"
    if r == "analysis":
        return "exploration"
    if r == "content":
        return "execution"
    pg = plan_graph if isinstance(plan_graph, dict) else {}
    nodes = pg.get("nodes")
    if not isinstance(nodes, list):
        return "exploration"
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nt = str(n.get("type", "")).strip().lower()
        mode = str(n.get("mode", "full")).strip().lower()
        if bool(n.get("skip")):
            continue
        if nt == "content" and mode != "preview":
            return "execution"
    return "exploration"


__all__ = ["expected_score_scope_for_plan"]
