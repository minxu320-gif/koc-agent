"""Planner：**生成 DAG** — 依赖图、节点与 ``executor_input``.

全局链路::

    Router → LoopController → Planner（本模块）→ Executor → Evaluator → Frontend

架构约束：不承担路由与闭环控制决策；增长范式与 ``execution_plan`` 由 **LoopController** 侧注入
``planner_input``；本模块只做结构化规划。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from memory.service import build_importance_score, retrieve_memory, write_memory
# MODIFIED: semantic_contract 驱动 full 两阶段首轮 DAG（仅选题，不增删路由/执行主流程）
from utils.product_intent_resolver import resolve_product_intent
from utils.semantic_contract import OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT
from utils.workflow_context import get_semantic_contract
from workflow.stage_model import infer_pipeline_stage

VALID_INTENTS = {"topic", "content", "analysis", "full"}
VALID_NODE_TYPES = {"topic", "content", "analysis", "optimization", "preview"}
VALID_NODE_MODES = frozenset({"full", "preview"})
DEBUG_PLANNER = True


def _make_node(
    node_id: str,
    node_type: str,
    description: str,
    priority: int,
    depends_on: list[str],
    parallel_group: str,
    mode: str = "full",
) -> dict:
    normalized_mode = str(mode or "full").strip().lower()
    if normalized_mode not in VALID_NODE_MODES:
        normalized_mode = "full"
    node = {
        "id": node_id,
        "type": node_type,
        "description": description,
        "priority": priority,
        "depends_on": depends_on,
        "parallel_group": parallel_group,
        "mode": normalized_mode,
    }
    # NEW: topic 节点 meta，供 executor 抑制正文 fallback（不改 DAG 拓扑）
    if str(node_type).strip().lower() == "topic":
        node["meta"] = {"output_policy": "topic_only"}
    return node


def _sanitize_multi_intent_dag(multi_intent: object) -> list[dict]:
    if not isinstance(multi_intent, list):
        return []
    sanitized: list[dict] = []
    for item in multi_intent:
        if not isinstance(item, dict):
            continue
        node_type = str(item.get("type", "")).strip().lower()
        priority = int(item.get("priority", 999))
        depends_on_raw = item.get("depends_on", [])
        if node_type not in VALID_NODE_TYPES:
            continue
        if not isinstance(depends_on_raw, list):
            depends_on_raw = []
        depends_on = [
            str(dep).strip().lower()
            for dep in depends_on_raw
            if str(dep).strip().lower() in VALID_NODE_TYPES
        ]
        sanitized.append(
            {
                "type": node_type,
                "priority": priority,
                "depends_on": list(dict.fromkeys(depends_on)),
            }
        )
    return sorted(sanitized, key=lambda x: x["priority"])


def _build_nodes_from_multi_intent(multi_intent: list[dict]) -> list[dict]:
    if not multi_intent:
        return []

    type_to_node_id: dict[str, str] = {}
    type_counter: dict[str, int] = {}
    for idx, item in enumerate(multi_intent, start=1):
        node_type = str(item["type"])
        type_counter[node_type] = type_counter.get(node_type, 0) + 1
        type_to_node_id[node_type] = f"{node_type}_{type_counter[node_type]}"

    nodes: list[dict] = []
    for idx, item in enumerate(multi_intent, start=1):
        node_type = item["type"]
        depends_on_types = item["depends_on"]
        depends_on_ids = [
            type_to_node_id[t] for t in depends_on_types if t in type_to_node_id
        ]
        desc_map = {
            "analysis": "执行数据/表现分析，提取优化方向",
            "topic": "基于输入与分析结果生成选题方向",
            "content": "基于上游结果生成内容草稿与表达结构",
            "optimization": "基于内容结果执行优化与改写建议",
        }
        nodes.append(
            _make_node(
                node_id=type_to_node_id[node_type],
                node_type=node_type,
                description=desc_map.get(node_type, "执行任务节点"),
                priority=idx,
                depends_on=depends_on_ids,
                parallel_group="",
                mode="full",
            )
        )
    return nodes


# NEW（六、九）：由任务理解 subtasks 建图
def build_nodes_from_subtasks(subtasks: object) -> list[dict]:
    """由任务理解 subtasks（与 multi_intent 同结构）生成可执行节点列表。"""
    sanitized = _sanitize_multi_intent_dag(subtasks)
    return _build_nodes_from_multi_intent(sanitized)


def _apply_semantic_modes(
    nodes: list[dict],
    intent: str,
    generation_mode: str = "PREVIEW_ONLY",
) -> list[dict]:
    """Downgrade/mark nodes by generation_mode without deleting DAG nodes."""
    route = str(intent or "full").strip().lower()
    if route not in VALID_INTENTS:
        route = "full"
    gm = str(generation_mode or "PREVIEW_ONLY").strip().upper()
    if gm not in {"FORBIDDEN", "PREVIEW_ONLY", "ALLOW_GENERATION"}:
        gm = "PREVIEW_ONLY"
    for node in nodes:
        nt = str(node.get("type", "")).strip().lower()
        node["skip"] = False
        if nt in {"content", "preview"}:
            if gm == "PREVIEW_ONLY":
                # 不删除 node，仅 downgrade 为 preview
                node["type"] = "preview"
                node["mode"] = "preview"
                continue
            if gm == "ALLOW_GENERATION":
                # 保持完整 DAG，生成节点统一为 content
                node["type"] = "content"
                node["mode"] = "full"
                continue
            if gm == "FORBIDDEN":
                # 允许 skip（不删图）
                node["type"] = "preview"
                node["mode"] = "preview"
                node["skip"] = True
                continue
        if route == "full":
            node["mode"] = "full"
        elif route == "analysis":
            node["mode"] = "preview" if nt == "content" else "full"
        elif route == "content":
            node["mode"] = "full" if nt == "content" else "full"
        elif route == "topic":
            node["mode"] = "full"
        else:
            node["mode"] = "full"
    return nodes


def _analysis_only_fallback() -> list[dict]:
    return [
        _make_node(
            "analysis_1",
            "analysis",
            "仅诊断与策略输出（任务理解：禁止生成可发布正文）",
            1,
            [],
            "",
            mode="full",
        ),
    ]


def _normalize_intent_for_output(task_understanding: dict | None, planner_input: dict, fallback_intent: str) -> tuple[str, bool]:
    """Normalize to output-oriented intent + need_output flag."""
    intent = str(fallback_intent or "full").strip().lower()
    need_output = False
    output_semantics = (
        task_understanding.get("output_semantics")
        if isinstance(task_understanding, dict) and isinstance(task_understanding.get("output_semantics"), dict)
        else {}
    )
    execution_plan = planner_input.get("execution_plan")
    if not isinstance(execution_plan, dict):
        execution_plan = {}

    semantic_intent = str(output_semantics.get("intent", "")).strip().lower()
    if semantic_intent == "get_topics":
        intent = "topic"
    elif semantic_intent in {"generate_content", "get_content", "get_script", "get_post"}:
        intent = "content"

    if bool(output_semantics.get("need_output", False)) or bool(execution_plan.get("must_produce_output", False)):
        need_output = True

    return intent, need_output


def _enforce_output_dag(nodes: list[dict], intent: str) -> list[dict]:
    """Hard constraints: never end with analysis-only for output tasks."""
    if intent == "topic":
        return [
            _make_node("trend_analysis_1", "analysis", "分析趋势与受众信号（trend analysis）", 1, [], "", mode="full"),
            _make_node("topic_generation_1", "topic", "生成选题候选与切入点（topic generation）", 2, ["trend_analysis_1"], "", mode="full"),
            _make_node("result_aggregation_1", "optimization", "聚合选题结果并输出可直接使用清单（result aggregation）", 3, ["topic_generation_1"], "", mode="full"),
        ]

    if intent == "content":
        return [
            _make_node("trend_analysis_1", "analysis", "分析趋势与受众信号（trend analysis）", 1, [], "", mode="full"),
            _make_node("content_drafting_1", "content", "生成内容初稿（content drafting）", 2, ["trend_analysis_1"], "", mode="full"),
            _make_node("content_refinement_1", "optimization", "优化与润色内容（content refinement）", 3, ["content_drafting_1"], "", mode="full"),
            _make_node("result_aggregation_1", "optimization", "聚合最终内容并输出可发布版本（result aggregation）", 4, ["content_refinement_1"], "", mode="full"),
        ]

    # full: ensure it has generation + result node
    has_generation = any(str(n.get("id", "")).startswith(("topic_generation", "content_drafting", "script_generation")) for n in nodes)
    has_result = any(str(n.get("id", "")).startswith("result_") for n in nodes)
    out = list(nodes)
    if not has_generation:
        out.append(
            _make_node("content_generation_1", "content", "补充生成节点（content generation）", 99, [], "", mode="full")
        )
    if not has_result:
        deps = [str(out[-1]["id"])] if out else []
        out.append(
            _make_node("result_node_1", "optimization", "聚合输出结果（result node）", 100, deps, "", mode="full")
        )
    return out


def _default_nodes_by_intent(intent: str) -> list[dict]:
    if intent == "analysis":
        return [
            _make_node(
                "analysis_1",
                "analysis",
                "执行用户与趋势分析，生成复盘建议",
                1,
                [],
                "",
                mode="full",
            ),
            _make_node(
                "content_preview",
                "content",
                "基于分析生成3-5句可发布内容草稿（轻量 preview）",
                2,
                ["analysis_1"],
                "",
                mode="preview",
            ),
        ]
    if intent == "topic":
        return [_make_node("topic_1", "topic", "生成选题方向与切入点建议", 1, [], "", mode="full")]
    if intent == "content":
        return [_make_node("content_1", "content", "生成内容脚本与表达结构", 1, [], "", mode="full")]

    # full default: topic + trend analysis 并行 -> content variants 并行 -> optimization
    return [
        _make_node("analysis_1", "analysis", "用户画像分析（人群/痛点/动机）", 1, [], "", mode="full"),
        _make_node("analysis_2", "analysis", "趋势分析（热点/赛道/竞品信号）", 1, [], "", mode="full"),
        _make_node("topic_1", "topic", "生成候选选题与内容方向", 1, [], "", mode="full"),
        _make_node(
            "content_1",
            "content",
            "生成内容变体A（主叙事版本）",
            2,
            ["analysis_1", "analysis_2", "topic_1"],
            "",
            mode="full",
        ),
        _make_node(
            "content_2",
            "content",
            "生成内容变体B（冲突钩子版本）",
            2,
            ["analysis_1", "analysis_2", "topic_1"],
            "",
            mode="full",
        ),
        _make_node(
            "optimization_1",
            "optimization",
            "基于内容变体进行结构优化与发布建议整合",
            3,
            ["content_1", "content_2"],
            "",
            mode="full",
        ),
    ]


def _complexity_nodes_for_intent(intent: str, complexity_score: float) -> list[dict]:
    """complexity-driven planning:
    low <0.3: linear plan
    medium <0.7: partial DAG
    high >=0.7: full DAG + parallel
    """
    if intent in {"analysis", "topic", "content"}:
        return _default_nodes_by_intent(intent)

    # full route
    if complexity_score < 0.3:
        # linear chain
        return [
            _make_node("analysis_1", "analysis", "执行基础分析（用户/趋势）", 1, [], "", mode="full"),
            _make_node("topic_1", "topic", "基于分析结果生成选题方向", 2, ["analysis_1"], "", mode="full"),
            _make_node("content_1", "content", "基于选题输出内容脚本", 3, ["topic_1"], "", mode="full"),
            _make_node("optimization_1", "optimization", "对内容进行优化与润色", 4, ["content_1"], "", mode="full"),
        ]

    if complexity_score < 0.7:
        # partial DAG: topic + trend analysis 并行，content 依赖分析，最后 optimization
        return [
            _make_node("analysis_1", "analysis", "用户分析（目标人群/需求）", 1, [], "", mode="full"),
            _make_node("analysis_2", "analysis", "趋势分析（热点/分发时机）", 1, [], "", mode="full"),
            _make_node("topic_1", "topic", "并行生成候选选题方向", 1, [], "", mode="full"),
            _make_node("content_1", "content", "基于分析结果生成主内容", 2, ["analysis_1", "analysis_2"], "", mode="full"),
            _make_node("optimization_1", "optimization", "基于内容产出优化建议", 3, ["content_1"], "", mode="full"),
        ]

    # high complexity: full DAG + parallel merge
    return _default_nodes_by_intent("full")


def _build_parallel_groups(execution_order: list[list[str]]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for idx, level_nodes in enumerate(execution_order, start=1):
        groups[f"g{idx}"] = [str(node_id) for node_id in level_nodes]
    return groups


def _build_dependency_graph(nodes: list[dict]) -> dict[str, list[str]]:
    graph: dict[str, list[str]] = {}
    for node in nodes:
        node_id = str(node.get("id", ""))
        deps = [str(dep) for dep in node.get("depends_on", [])]
        graph[node_id] = deps
    return graph


def _build_execution_order(nodes: list[dict]) -> list[list[str]]:
    """Build level-based execution graph from DAG dependencies."""
    if not nodes:
        return []

    id_to_node = {str(node["id"]): node for node in nodes}
    pending_deps: dict[str, set[str]] = {}
    for node in nodes:
        node_id = str(node["id"])
        deps = {
            str(dep_id)
            for dep_id in node.get("depends_on", [])
            if str(dep_id) in id_to_node
        }
        pending_deps[node_id] = deps

    levels: list[list[str]] = []
    emitted: set[str] = set()

    while len(emitted) < len(nodes):
        ready = [
            node_id
            for node_id, deps in pending_deps.items()
            if node_id not in emitted and deps.issubset(emitted)
        ]
        if not ready:
            # Safety fallback for malformed graph: emit remaining nodes by priority
            remaining = [
                n for n in nodes if str(n["id"]) not in emitted
            ]
            remaining_sorted = sorted(
                remaining,
                key=lambda n: (int(n.get("priority", 999)), str(n["id"])),
            )
            levels.append([str(n["id"]) for n in remaining_sorted])
            break

        ready_sorted = sorted(
            ready,
            key=lambda node_id: (
                int(id_to_node[node_id].get("priority", 999)),
                node_id,
            ),
        )
        levels.append(ready_sorted)
        emitted.update(ready_sorted)

    return levels


def _infer_dependencies(nodes: list[dict]) -> list[dict]:
    """Dependency inference:
    - content depends on analysis
    - optimization depends on content
    """
    id_to_node = {str(node["id"]): node for node in nodes}
    analysis_ids = [str(node["id"]) for node in nodes if str(node.get("type")) == "analysis"]
    content_ids = [str(node["id"]) for node in nodes if str(node.get("type")) == "content"]

    for node in nodes:
        node_type = str(node.get("type", ""))
        current_deps = [str(dep) for dep in node.get("depends_on", []) if str(dep) in id_to_node]
        dep_set = set(current_deps)

        if node_type == "content" and analysis_ids:
            dep_set.update(analysis_ids)
        if node_type == "optimization" and content_ids:
            dep_set.update(content_ids)

        node["depends_on"] = sorted(dep_set)
    return nodes


def _empty_route_plan_graph(
    *,
    user_id: str,
    message: str,
    intent: str = "full",
    execution_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """无可用 query/context 时返回可执行最小 DAG + 元数据，避免 executor/API 500。"""
    route = str(intent or "full").strip().lower()
    if route not in VALID_INTENTS:
        route = "full"
    ep = execution_plan if isinstance(execution_plan, dict) else {}
    nodes = _analysis_only_fallback()
    nodes = _infer_dependencies(nodes)
    nodes = _apply_semantic_modes(nodes, route, "PREVIEW_ONLY")
    execution_order = _build_execution_order(nodes)
    parallel_groups = _build_parallel_groups(execution_order)
    for group_name, node_ids in parallel_groups.items():
        for node in nodes:
            if str(node.get("id")) in node_ids:
                node["parallel_group"] = group_name
    executor_input = {
        "execution_order": execution_order,
        "parallel_groups": parallel_groups,
        "nodes": nodes,
    }
    return {
        "task_id": f"task_{uuid4().hex[:12]}",
        "user_id": user_id,
        "intent": route,
        "pipeline_stage": "topic",
        "strategy": "",
        "selected_strategy": "",
        "best_strategy": "",
        "policy_hint": "",
        "generation_mode": "PREVIEW_ONLY",
        "execution_plan": ep,
        "memory_context": {},
        "nodes": nodes,
        "execution_order": execution_order,
        "parallel_groups": parallel_groups,
        "executor_input": executor_input,
        "routing_error": {
            "status": "error",
            "error": "empty_route",
            "message": message,
        },
    }


# MODIFIED（六）: subtasks 优先；仅标记 generation_mode，不删节点
def plan_tasks(planner_input: dict) -> dict:
    if not isinstance(planner_input, dict):
        return _empty_route_plan_graph(
            user_id="anonymous",
            message="invalid planner_input (not a dict)",
        )

    _q = str(planner_input.get("query") or "").strip()
    _ctx0 = str(planner_input.get("context") or "").strip()
    _sel0 = str(planner_input.get("selected_topic") or "").strip()
    user_id0 = str(planner_input.get("user_id", "anonymous")).strip() or "anonymous"
    if not _q and not _ctx0 and not _sel0:
        intent0 = str(planner_input.get("intent") or planner_input.get("route") or "full").strip().lower()
        if intent0 not in VALID_INTENTS:
            intent0 = "full"
        ep0 = planner_input.get("execution_plan") if isinstance(planner_input.get("execution_plan"), dict) else {}
        return _empty_route_plan_graph(
            user_id=user_id0,
            message="planner returned empty route (missing query/context/selected_topic)",
            intent=intent0,
            execution_plan=ep0,
        )

    intent = str(planner_input.get("intent") or planner_input.get("route") or "full").strip().lower()
    if intent not in VALID_INTENTS:
        intent = "full"
    user_id = str(planner_input.get("user_id", "anonymous")).strip() or "anonymous"
    _context = str(planner_input.get("context", "")).strip()
    complexity_score = float(planner_input.get("complexity_score", 0.0) or 0.0)
    memory_context = retrieve_memory(user_id=user_id, query_context=_context)
    success_patterns = memory_context.get("success_strategy_patterns", [])
    similar_history = memory_context.get("similar_history_content", [])
    failure_patterns = [
        item
        for item in similar_history
        if isinstance(item, dict) and ("failure" in item.get("tags", []) or "failed" in str(item.get("content", "")).lower())
    ]

    tu = planner_input.get("task_understanding")
    tu = tu if isinstance(tu, dict) else None
    intent, need_output = _normalize_intent_for_output(tu, planner_input, intent)
    # MODIFIED: full + two_phase 且无 selected_topic → 本轮仅按 topic 建图（第二轮由 contract_content 走 content）
    sc_live = get_semantic_contract()
    if sc_live is None and _context:
        sc_live = resolve_product_intent(_context)
    pipeline_stage = str(planner_input.get("pipeline_stage") or "").strip().lower()
    if pipeline_stage not in ("topic", "decision", "execution"):
        pipeline_stage = infer_pipeline_stage(route=intent, planner_input=planner_input, semantic_contract=sc_live)
        planner_input["pipeline_stage"] = pipeline_stage
    two_phase_round1 = (
        sc_live is not None
        and sc_live.mode == "full"
        and sc_live.output_policy == OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT
        and not (sc_live.selected_topic or "").strip()
    )
    dag_intent = "topic" if two_phase_round1 else intent
    generation_mode = str(
        planner_input.get("generation_mode")
        or (tu or {}).get("generation_mode")
        or "PREVIEW_ONLY"
    ).strip().upper()
    if generation_mode not in {"FORBIDDEN", "PREVIEW_ONLY", "ALLOW_GENERATION"}:
        generation_mode = "PREVIEW_ONLY"

    nodes: list[dict] = []
    # NEW: 优先 subtasks，否则 multi_intent + 原 fallback
    subtasks = planner_input.get("subtasks")
    if isinstance(subtasks, list) and subtasks:
        nodes = build_nodes_from_subtasks(subtasks)

    if not nodes:
        multi_intent = _sanitize_multi_intent_dag(planner_input.get("multi_intent", []))
        nodes = _build_nodes_from_multi_intent(multi_intent)

    if not nodes:
        nodes = _complexity_nodes_for_intent(dag_intent, complexity_score)

    # MODIFIED: TU/subtasks 已含 content 时，full 首轮收缩为仅 analysis/topic 节点
    if two_phase_round1 and nodes:
        _types = {str(n.get("type", "")).lower() for n in nodes if isinstance(n, dict)}
        if "content" in _types or "optimization" in _types:
            nodes = _complexity_nodes_for_intent("topic", complexity_score)

    if need_output:
        nodes = _enforce_output_dag(nodes, dag_intent)
    if not nodes:
        nodes = _analysis_only_fallback() if dag_intent != "topic" else [
            _make_node("topic_1", "topic", "生成选题方向与切入点建议", 1, [], "", mode="full"),
        ]
    # Memory-assisted planning: user preference 影响选题节点描述
    if memory_context.get("user_preferences"):
        for node in nodes:
            if str(node.get("type", "")) == "topic":
                node["description"] = f"{node.get('description', '')}（结合历史用户偏好）"
    # Reuse 成功策略 + avoid 失败模式
    if success_patterns:
        success_hint = "复用历史成功策略模式"
        for node in nodes:
            if str(node.get("type", "")) in {"topic", "content", "optimization"}:
                node["description"] = f"{node.get('description', '')}（{success_hint}）"
    if failure_patterns:
        avoid_hint = "规避历史失败路径"
        for node in nodes:
            if str(node.get("type", "")) in {"content", "optimization"}:
                node["description"] = f"{node.get('description', '')}（{avoid_hint}）"
    nodes = _infer_dependencies(nodes)
    if not nodes:
        print("[ERROR] planner returned empty nodes")
        nodes = _analysis_only_fallback() if dag_intent != "topic" else [
            _make_node("topic_1", "topic", "生成选题方向与切入点建议", 1, [], "", mode="full"),
        ]
    nodes = _apply_semantic_modes(nodes, dag_intent, generation_mode)
    # pipeline_stage == topic：仅选题生成 DAG，禁止 content / analysis / optimization 执行图污染
    if pipeline_stage == "topic":
        nodes = [
            _make_node(
                "topic_generation_1",
                "topic",
                "生成选题候选与切入点（topic generation）",
                1,
                [],
                "",
                mode="full",
            ),
        ]
        nodes = _infer_dependencies(nodes)
    policy_hint = str(planner_input.get("policy_hint", "")).strip()
    selected_strategy = str(planner_input.get("selected_strategy", "")).strip()
    best_strategy = str(planner_input.get("best_strategy", "")).strip()
    # MODIFIED（四）：统一策略后缀（增长范式 strategy + policy_hint）
    strategy_label = str(planner_input.get("strategy", "")).strip()
    if not strategy_label:
        strategy_label = selected_strategy
    if strategy_label:
        hint_part = policy_hint if policy_hint else "—"
        suffix = f"（策略：{strategy_label}，要求：{hint_part}）"
        for node in nodes:
            node["description"] = f"{node.get('description', '')}{suffix}"
    execution_order = _build_execution_order(nodes)
    print("[PLANNER] nodes:", [n.get("id") for n in nodes if isinstance(n, dict)])
    print("[PLANNER] execution_order:", execution_order)
    parallel_groups = _build_parallel_groups(execution_order)
    for group_name, node_ids in parallel_groups.items():
        for node in nodes:
            if str(node.get("id")) in node_ids:
                node["parallel_group"] = group_name
    executor_input = {
        "execution_order": execution_order,
        "parallel_groups": parallel_groups,
        "nodes": nodes,
    }

    # NEW: debug 辅助字段
    sanitized_multi_intent = _sanitize_multi_intent_dag(planner_input.get("multi_intent", []))
    subtasks_dbg = subtasks if isinstance(subtasks, list) else []

    graph = {
        "task_id": f"task_{uuid4().hex[:12]}",
        "user_id": user_id,
        "intent": intent,
        "pipeline_stage": pipeline_stage,
        "strategy": strategy_label,
        "selected_strategy": selected_strategy,
        "best_strategy": best_strategy,
        "policy_hint": policy_hint,
        "generation_mode": generation_mode,
        "execution_plan": planner_input.get("execution_plan", {}),
        "memory_context": memory_context,
        "nodes": nodes,
        "execution_order": execution_order,
        "parallel_groups": parallel_groups,
        "executor_input": executor_input,
    }
    if DEBUG_PLANNER:
        graph["debug_trace"] = {
            "dag_structure": nodes,
            "dependency_graph": _build_dependency_graph(nodes),
            "execution_levels": execution_order,
            "parallel_groups": parallel_groups,
            "reasoning_trace": {
                "intent": intent,
                "dag_intent": dag_intent,
                "complexity_score": complexity_score,
                "multi_intent_input": sanitized_multi_intent,
                "subtasks_input": subtasks_dbg,
                "generation_mode": generation_mode,
                "need_output": need_output,
                "two_phase_round1": two_phase_round1,
                "pipeline_stage": pipeline_stage,
                # MODIFIED: 与下方 strategy_label 区分，避免 dict 键重复覆盖
                "planning_mode": (
                    "subtasks-first"
                    if subtasks_dbg
                    else ("multi-intent dag" if sanitized_multi_intent else "complexity-driven planning")
                ),
                "strategy": strategy_label,
                "selected_strategy": selected_strategy,
                "best_strategy": best_strategy,
                "success_pattern_count": len(success_patterns),
                "failure_pattern_count": len(failure_patterns),
            },
        }
    write_memory(
        user_id=user_id,
        memory_type="short_term",
        content=f"planner_graph intent={intent} nodes={len(nodes)} context={_context[:120]}",
        tags=["planner", "success"],
        importance_score=build_importance_score(engagement=0.3, recency=1.0, success_rate=0.8),
        context={"stage": "full"},
    )
    return graph
