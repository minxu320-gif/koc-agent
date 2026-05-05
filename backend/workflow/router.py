"""Workflow Router：**理解问题** — 仅产出路由观测（route / intent / planner_input 骨架）。

全局链路中的一环::

    Router → LoopController → Planner → Executor → Evaluator → Frontend

``execution_plan`` / ``must_produce_output`` 等执行策略由 **LoopController** 注入；
本模块不读取 ``semantic_contract`` 改变路由分数或短路 route。"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from memory.service import build_importance_score, retrieve_memory, write_memory
from utils.product_intent_resolver import resolve_product_intent
from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm
# MODIFIED: 任务理解入口（九、输出要求）
from workflow.stage_model import attach_pipeline_stage
from workflow.task_understanding import is_valid_task_understanding
from workflow.task_understanding import task_understanding

logger = logging.getLogger(__name__)
DEBUG_ROUTER = True

VALID_ROUTES = {"topic", "content", "analysis", "full"}

ANALYSIS_KEYWORDS = ["分析", "复盘", "为什么", "优化", "数据", "播放", "点赞"]
CONTENT_KEYWORDS = ["写", "脚本", "文案", "生成", "帮我写"]
TOPIC_KEYWORDS = ["选题", "方向", "做什么", "思路"]

CONNECTOR_HINTS = ["并且", "然后", "再帮我", "顺便", "同时"]
COMPLEX_TASK_HINTS = ["从0到1", "完整", "全流程", "帮我做一个"]
VERB_HINTS = ["分析", "写", "给", "做", "优化", "生成", "复盘", "整理", "输出"]

# Layer 0: explicit intent guards
FULL_WHITELIST = [
    "写",
    "生成",
    "文案",
    "脚本",
    "改写",
    "润色成文案",
    "输出内容",
]
ANALYSIS_BLACKLIST = [
    "只分析",
    "仅分析",
    "不要生成",
    "无需生成",
    "不需要生成",
    "只要分析",
    "仅需分析",
]
ANALYSIS_STRONG_SIGNALS = [
    "复盘",
    "解释为什么爆",
    "为什么爆",
    "为什么不火",
    "原因分析",
    "数据分析",
]


def _contains_any(text: str, keywords: list[str]) -> bool:
    return any(k in text for k in keywords)


def should_force_full(query: str) -> bool:
    """Return True when query has strong generation intent.

    Rules:
    1) blacklist first: explicit analysis-only constraints should NOT force full
    2) whitelist second: strong content-generation hints force full
    """
    text = query.strip()
    if not text:
        return False
    if _contains_any(text, ANALYSIS_BLACKLIST):
        return False
    return _contains_any(text, FULL_WHITELIST)


def _should_force_analysis(query: str) -> bool:
    """Explicit analysis-only signal detector."""
    text = query.strip()
    if not text:
        return False
    if _contains_any(text, ANALYSIS_BLACKLIST):
        return True
    has_analysis_signal = _contains_any(text, ANALYSIS_STRONG_SIGNALS) or _contains_any(text, ANALYSIS_KEYWORDS)
    has_generation_signal = _contains_any(text, FULL_WHITELIST)
    # "分析但带建议" should still be analysis when no explicit generation ask.
    return has_analysis_signal and not has_generation_signal


def _hit_count(text: str, keywords: list[str]) -> int:
    return sum(text.count(k) for k in keywords)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _keyword_scores(text: str) -> dict[str, int]:
    return {
        "analysis": _hit_count(text, ANALYSIS_KEYWORDS),
        "content": _hit_count(text, CONTENT_KEYWORDS),
        "topic": _hit_count(text, TOPIC_KEYWORDS),
    }


def _normalize_intent_scores(raw_scores: dict[str, int]) -> dict[str, float]:
    total = sum(raw_scores.values())
    if total <= 0:
        return {"analysis": 0.0, "content": 0.0, "topic": 0.0, "full": 0.0}
    normalized = {
        "analysis": raw_scores["analysis"] / total,
        "content": raw_scores["content"] / total,
        "topic": raw_scores["topic"] / total,
        "full": 0.0,
    }
    return {k: round(_clamp(v), 3) for k, v in normalized.items()}


def _rank_candidates(intent_scores: dict[str, float], complexity_score: float) -> list[dict[str, Any]]:
    boosted = dict(intent_scores)
    boosted["full"] = round(_clamp(max(boosted.get("full", 0.0), complexity_score * 0.92)), 3)
    ranking = sorted(boosted.items(), key=lambda x: x[1], reverse=True)
    return [{"route": route, "score": score} for route, score in ranking]


def _highest_priority_intent(
    multi_intent_dag: list[dict[str, Any]],
    candidate_ranking: list[dict[str, Any]],
) -> str:
    if multi_intent_dag:
        ordered = sorted(
            multi_intent_dag,
            key=lambda item: int(item.get("priority", 999)),
        )
        top_type = str(ordered[0].get("type", "")).strip().lower()
        if top_type in VALID_ROUTES:
            return top_type

    for item in candidate_ranking:
        route = str(item.get("route", "")).strip().lower()
        if route in {"analysis", "content", "topic"}:
            return route
    return "full"


def _extract_base_intents(text: str) -> list[str]:
    scores = _keyword_scores(text)
    return [intent for intent, score in scores.items() if score > 0]


def detect_multi_intent(query: str) -> list[str]:
    text = query.strip()
    if not text:
        return []

    intents = _extract_base_intents(text)
    intent_set = set(intents)
    has_combo = (
        {"analysis", "content"}.issubset(intent_set)
        or {"analysis", "topic"}.issubset(intent_set)
        or {"topic", "content"}.issubset(intent_set)
    )
    has_connector = _contains_any(text, CONNECTOR_HINTS)

    if has_combo:
        return intents

    if has_connector and intents:
        return intents

    return []


def detect_complex_task(query: str) -> bool:
    text = query.strip()
    if not text:
        return False
    return (
        len(text) > 20
        or _contains_any(text, COMPLEX_TASK_HINTS)
        or _hit_count(text, VERB_HINTS) >= 2
    )


def _complexity_score(query: str) -> tuple[float, dict[str, float]]:
    text = query.strip()
    if not text:
        return 0.0, {"length": 0.0, "hint": 0.0, "verbs": 0.0, "multi": 0.0}

    length_component = _clamp(len(text) / 50.0)
    hint_component = 1.0 if _contains_any(text, COMPLEX_TASK_HINTS) else 0.0
    verb_component = _clamp(_hit_count(text, VERB_HINTS) / 4.0)
    multi_component = 1.0 if len(detect_multi_intent(text)) > 1 else 0.0

    score = _clamp(
        0.30 * length_component
        + 0.25 * hint_component
        + 0.25 * verb_component
        + 0.20 * multi_component
    )
    return score, {
        "length": round(length_component, 3),
        "hint": round(hint_component, 3),
        "verbs": round(verb_component, 3),
        "multi": round(multi_component, 3),
    }


def _build_multi_intent_plan(intents: list[str]) -> list[dict[str, Any]]:
    if not intents:
        return []

    # 规则：analysis 优先；content 依赖 analysis；topic 可独立/并行
    order_map = {"analysis": 1, "topic": 2, "content": 3}
    ordered = sorted(intents, key=lambda item: order_map.get(item, 99))

    plan: list[dict[str, Any]] = []
    for idx, intent in enumerate(ordered, start=1):
        depends_on: list[str] = []
        if intent == "content":
            if "analysis" in ordered:
                depends_on.append("analysis")
            if "topic" in ordered:
                depends_on.append("topic")

        plan.append({"type": intent, "priority": idx, "depends_on": depends_on})
    return plan


def _normalize_multi_intent_dag(raw_multi_intent: Any) -> list[dict[str, Any]]:
    """Normalize multi_intent to DAG node list: {type, priority, depends_on}."""
    if not isinstance(raw_multi_intent, list):
        return []

    # Case 1: list[str] -> build DAG from intent types
    if raw_multi_intent and all(isinstance(item, str) for item in raw_multi_intent):
        valid_intents = [str(item).strip().lower() for item in raw_multi_intent]
        valid_intents = [item for item in valid_intents if item in {"analysis", "content", "topic"}]
        deduped = list(dict.fromkeys(valid_intents))
        return _build_multi_intent_plan(deduped)

    # Case 2: list[dict] -> sanitize to strict DAG schema
    if raw_multi_intent and all(isinstance(item, dict) for item in raw_multi_intent):
        nodes: list[dict[str, Any]] = []
        for item in raw_multi_intent:
            node_type = str(item.get("type", "")).strip().lower()
            if node_type not in {"analysis", "content", "topic"}:
                continue
            depends_on_raw = item.get("depends_on", [])
            depends_on: list[str] = []
            if isinstance(depends_on_raw, list):
                depends_on = [
                    str(dep).strip().lower()
                    for dep in depends_on_raw
                    if str(dep).strip().lower() in {"analysis", "content", "topic"}
                ]
            nodes.append({"type": node_type, "depends_on": list(dict.fromkeys(depends_on))})

        if not nodes:
            return []

        # Rebuild priority deterministically and enforce canonical deps
        node_types = list(dict.fromkeys(node["type"] for node in nodes))
        return _build_multi_intent_plan(node_types)

    return []


def _rule_based_fast_path(text: str, keyword_scores: dict[str, int]) -> tuple[str | None, float]:
    """Layer 1: Fast path with high-confidence direct routing."""
    if _contains_any(text, COMPLEX_TASK_HINTS):
        return "full", 0.98
    if len(detect_multi_intent(text)) > 1:
        return "full", 0.97

    sorted_scores = sorted(keyword_scores.items(), key=lambda x: x[1], reverse=True)
    top_intent, top_score = sorted_scores[0]
    second_score = sorted_scores[1][1]
    # 高频且明显领先，直接路由（低延迟）
    if top_score >= 2 and (top_score - second_score) >= 2:
        return top_intent, _clamp(0.88 + 0.04 * min(top_score, 3))
    return None, 0.0


def _llm_classify_intent(query: str) -> dict[str, Any] | None:
    prompt = f"""
你是一个AI路由分类器。

请判断用户请求属于以下哪一类：

* topic：选题/方向
* content：写内容/脚本
* analysis：分析/复盘
* full：多步骤完整任务

规则：
1. 多任务 -> full
2. 问“为什么/怎么优化” -> analysis
3. 要写内容 -> content
4. 要方向/做什么 -> topic
5. 不确定但复杂 -> full

只返回严格 JSON，格式：
{{
  "intent":"topic|content|analysis|full",
  "confidence":0-1,
  "multi_intent":[{{"type":"analysis","priority":1,"depends_on":[]}}],
  "complexity_score":0-1,
  "reasoning":"..."
}}
用户请求：{query.strip()}
""".strip()

    raw = call_llm(prompt, system="你是意图路由器，只返回 topic/content/analysis/full 之一。")
    data = parse_llm_json(raw)
    if not isinstance(data, dict):
        return None

    intent = str(data.get("intent", "")).strip().lower()
    confidence = data.get("confidence", 0.0)
    multi_intent = data.get("multi_intent", [])
    complexity_score = data.get("complexity_score", 0.0)
    reasoning = str(data.get("reasoning", "")).strip()

    try:
        conf_value = float(confidence)
    except (TypeError, ValueError):
        return None
    try:
        complexity_value = float(complexity_score)
    except (TypeError, ValueError):
        return None

    if intent not in VALID_ROUTES:
        return None
    normalized_multi_intent = _normalize_multi_intent_dag(multi_intent)

    return {
        "intent": intent,
        "confidence": _clamp(conf_value),
        "multi_intent": normalized_multi_intent,
        "complexity_score": _clamp(complexity_value),
        "reasoning": reasoning,
    }


def classify_intent(
    query: str,
    keyword_scores: dict[str, int],
    force_llm: bool = False,
) -> tuple[str, float, bool, str, str]:
    text = query.strip()
    sorted_scores = sorted(keyword_scores.items(), key=lambda x: x[1], reverse=True)
    top_intent, top_score = sorted_scores[0]
    second_score = sorted_scores[1][1]

    if not force_llm and top_score > 0 and (top_score - second_score) >= 2:
        confidence = _clamp(0.65 + 0.10 * min(top_score, 3))
        return top_intent, confidence, False, "heuristic", "keyword-dominant"

    llm_payload = _llm_classify_intent(text)
    if llm_payload is None:
        # 严格 JSON 失败 -> 必须回退 heuristic
        fallback_intent = top_intent if top_score > 0 else "full"
        fallback_confidence = _clamp(0.55 + min(top_score, 3) * 0.08)
        return fallback_intent, fallback_confidence, False, "heuristic", "llm-parse-failed-fallback"

    llm_intent = str(llm_payload["intent"])
    confidence = _clamp(float(llm_payload["confidence"]))
    return llm_intent, confidence, True, "llm", "llm-json"


# NEW: task_type → legacy route 映射（任务理解成功路径）
def _route_from_task_type(task_type: str) -> str:
    tt = str(task_type or "").strip().lower()
    if tt == "diagnosis":
        return "analysis"
    if tt == "strategy":
        return "analysis"
    if tt == "creation":
        return "content"
    if tt == "planning":
        return "full"
    return "full"


def _route_from_output_semantics(output_semantics: Any) -> str | None:
    if not isinstance(output_semantics, dict):
        return None
    if not bool(output_semantics.get("need_output", False)):
        return None
    output_types = output_semantics.get("output_type", [])
    if not isinstance(output_types, list):
        output_types = []
    normalized = [str(item).strip().lower() for item in output_types]
    if "topics" in normalized:
        return "topic"
    if any(t in normalized for t in {"script", "post", "content"}):
        return "content"
    if "plan" in normalized:
        return "full"
    return "full"


# NEW: 任务理解是否可用（否则走 legacy）
def _task_understanding_usable(task: Any) -> bool:
    """任务理解成功且可驱动 DAG 时返回 True；否则应回退 legacy router。"""
    if not isinstance(task, dict):
        return False
    if not is_valid_task_understanding(task):
        return False
    subtasks = task.get("subtasks")
    return isinstance(subtasks, list) and len(subtasks) > 0


# NEW: 原 router 逻辑（兼容性回退，七）
def _route_legacy(
    query: str,
    user_id: str = "anonymous",
) -> dict[str, Any]:
    """原关键词 + 启发式 + LLM 冲突路由（task_understanding 失败时的兼容回退）。"""
    print("[ROUTER] start (legacy)")
    text = query.strip()
    if not text:
        empty_result: dict[str, Any] = {
            "context": text,
            "user_id": user_id,
            "memory_context": {},
            "intent": "topic",
            "confidence": 1.0,
            "route": "topic",
            "multi_intent": [],
            "complexity_score": 0.0,
            "planner_input": {
                "intent": "topic",
                "route": "topic",
                "multi_intent": [],
                "complexity_score": 0.0,
                "context": text,
                "user_id": user_id,
            },
            "reasoning": "Empty input defaults to topic.",
            "task_understanding": None,
            "debug_trace": {
                "keyword_score": {"analysis": 0, "content": 0, "topic": 0},
                "heuristic_score": {"length": 0.0, "hint": 0.0, "verbs": 0.0, "multi": 0.0},
                "llm_used": False,
                "decision_path": "rule",
                "task_understanding_applied": False,
                "fallback": "legacy_keyword_router",
            },
        }
        logger.info("router._route_legacy empty input")
        print("[ROUTER] task_understanding:", None)
        print("[ROUTER] final route:", empty_result.get("route"))
        attach_pipeline_stage(empty_result, semantic_contract=None)
        return empty_result

    memory_context = retrieve_memory(user_id=user_id, query_context=text)
    multi_intents = detect_multi_intent(text)
    complexity_score, heuristic_score = _complexity_score(text)
    keyword_score = _keyword_scores(text)
    preference_blob = " ".join(
        str(item.get("content", ""))
        for item in memory_context.get("user_preferences", [])
        if isinstance(item, dict)
    ).lower()
    if "文案" in preference_blob or "脚本" in preference_blob:
        keyword_score["content"] += 1
    if "选题" in preference_blob or "方向" in preference_blob:
        keyword_score["topic"] += 1
    if "复盘" in preference_blob or "分析" in preference_blob:
        keyword_score["analysis"] += 1
    intent_scores = _normalize_intent_scores(keyword_score)
    candidate_ranking = _rank_candidates(intent_scores, complexity_score)
    multi_intent_dag = _normalize_multi_intent_dag(_build_multi_intent_plan(multi_intents))

    decision_path = "heuristic"
    llm_used = False
    reasoning = ""
    final_intent = "full"
    confidence = 0.7
    fallback_reason = ""

    force_analysis = _should_force_analysis(text)
    force_full = should_force_full(text)
    has_strong_analysis_and_generation = (
        (_contains_any(text, ANALYSIS_STRONG_SIGNALS) or _contains_any(text, ANALYSIS_KEYWORDS))
        and _contains_any(text, FULL_WHITELIST)
    )

    fast_intent, fast_conf = _rule_based_fast_path(text, keyword_score)
    heuristic_route = "full"
    heuristic_confidence = 0.6
    heuristic_source = "heuristic"

    if fast_intent is not None:
        heuristic_route = fast_intent
        heuristic_confidence = fast_conf
        heuristic_source = "rule"
    else:
        top_score = candidate_ranking[0]["score"] if candidate_ranking else 0.0
        heuristic_pick = candidate_ranking[0]["route"] if candidate_ranking else "full"
        if heuristic_pick in {"analysis", "content", "topic"}:
            heuristic_route = heuristic_pick
            heuristic_confidence = _clamp(0.55 + top_score * 0.35)
        else:
            heuristic_route = "full"
            heuristic_confidence = _clamp(max(0.7, complexity_score))

    top_score = candidate_ranking[0]["score"] if candidate_ranking else 0.0
    second_score = candidate_ranking[1]["score"] if len(candidate_ranking) > 1 else 0.0
    score_gap = top_score - second_score
    heuristic_conflict_high = score_gap < 0.15 or (
        len(multi_intent_dag) == 1 and _contains_any(text, CONNECTOR_HINTS)
    )
    highest_priority_intent = _highest_priority_intent(multi_intent_dag, candidate_ranking)

    if force_analysis and not has_strong_analysis_and_generation:
        final_intent = "analysis"
        confidence = 0.95
        decision_path = "rule"
        reasoning = "blacklist matched: explicit analysis-only intent."
    elif force_full or has_strong_analysis_and_generation:
        final_intent = "full"
        confidence = _clamp(max(0.9, heuristic_confidence))
        decision_path = "rule"
        reasoning = "whitelist matched or analysis+generation mixed intent."
    elif heuristic_confidence > 0.85:
        final_intent = heuristic_route
        confidence = heuristic_confidence
        decision_path = heuristic_source
        reasoning = "confidence > 0.85, using rule/heuristic result."
    elif complexity_score > 0.7 and len(multi_intent_dag) > 1:
        final_intent = "full"
        confidence = _clamp(max(0.86, complexity_score))
        decision_path = "heuristic"
        reasoning = "complexity_score > 0.7 and multi_intent > 1, routing to full."
    elif heuristic_conflict_high:
        llm_intent, llm_conf, used_llm, llm_path, llm_reason = classify_intent(
            text,
            keyword_scores=keyword_score,
            force_llm=True,
        )
        if llm_intent in VALID_ROUTES:
            final_intent = llm_intent
        else:
            final_intent = "full" if force_full else "analysis"
        confidence = _clamp(max(llm_conf, heuristic_confidence))
        llm_used = used_llm
        decision_path = llm_path
        reasoning = f"heuristic_conflict_high, call LLM router ({llm_reason})."
        fallback_reason = llm_reason
    else:
        final_intent = highest_priority_intent
        confidence = _clamp(max(heuristic_confidence, 0.72))
        decision_path = "heuristic"
        reasoning = "fallback to highest_priority_intent."
        fallback_reason = "used highest_priority_intent fallback"

    planner_input = {
        "intent": final_intent,
        "route": final_intent,
        "multi_intent": multi_intent_dag,
        "complexity_score": round(complexity_score, 3),
        "context": text,
        "user_id": user_id,
        "generation_mode": "ALLOW_GENERATION" if final_intent in {"content", "full", "topic"} else "PREVIEW_ONLY",
    }

    route_result: dict[str, Any] = {
        "context": text,
        "user_id": user_id,
        "memory_context": memory_context,
        "intent": final_intent,
        "confidence": round(confidence, 3),
        "route": final_intent,
        "multi_intent": multi_intent_dag,
        "complexity_score": round(complexity_score, 3),
        "planner_input": planner_input,
        "reasoning": reasoning,
        "task_understanding": None,
        "debug_trace": {
            "keyword_score": keyword_score,
            "heuristic_score": {
                **heuristic_score,
                "intent_score": intent_scores,
                "candidate_routes_ranking": candidate_ranking,
                "heuristic_route": heuristic_route,
                "heuristic_confidence": round(heuristic_confidence, 3),
                "heuristic_conflict_high": heuristic_conflict_high,
                "score_gap": round(score_gap, 3),
                "highest_priority_intent": highest_priority_intent,
            },
            "llm_used": llm_used,
            "decision_path": decision_path,
            "final_reason": reasoning,
            "task_understanding_applied": False,
            "fallback": "legacy_keyword_router",
        },
    }
    if DEBUG_ROUTER:
        route_result["debug_trace"]["routing_path"] = decision_path
        route_result["debug_trace"]["score_breakdown"] = {
            "keyword_score": keyword_score,
            "heuristic_score": route_result["debug_trace"]["heuristic_score"],
            "final_confidence": round(confidence, 3),
        }
        route_result["debug_trace"]["decision_reason"] = reasoning
        route_result["debug_trace"]["fallback_reason"] = fallback_reason
    if any(keyword in text for keyword in ["修改", "重写", "优化一下", "改成"]):
        write_memory(
            user_id=user_id,
            memory_type="short_term",
            content=f"user_feedback_like query={text[:160]}",
            tags=["feedback", "user_preference"],
            importance_score=build_importance_score(engagement=0.4, recency=1.0, success_rate=0.5),
            context={"stage": "full"},
        )
    write_memory(
        user_id=user_id,
        memory_type="semantic",
        content=f"route_decision route={final_intent} query={text[:160]}",
        tags=["routing", f"route_{final_intent}", "legacy_router"],
        importance_score=build_importance_score(engagement=0.2, recency=1.0, success_rate=0.7),
        context={"stage": "full"},
    )
    logger.info("router._route_legacy result route=%s", final_intent)
    print("[ROUTER] task_understanding:", route_result.get("task_understanding"))
    print("[ROUTER] final route:", final_intent)
    attach_pipeline_stage(route_result, semantic_contract=resolve_product_intent(text))
    return route_result


# MODIFIED: 优先任务理解，失败回退 _route_legacy（execution_plan 由 loop_controller 注入）
def route(
    query: str,
    user_id: str = "anonymous",
) -> dict[str, Any]:
    print("[ROUTER] start")
    text = query.strip()
    if not text:
        return _route_legacy(query, user_id)

    try:
        task = task_understanding(text)  # NEW
        if not _task_understanding_usable(task):
            raise ValueError("task_understanding invalid or empty subtasks")
    except Exception as exc:
        logger.warning("task_understanding failed, fallback to legacy router: %s", exc)
        return _route_legacy(query, user_id)

    memory_context = retrieve_memory(user_id=user_id, query_context=text)
    complexity_score, heuristic_score = _complexity_score(text)

    task_type = str(task.get("task_type", "strategy")).strip().lower()
    output_semantics = task.get("output_semantics") if isinstance(task.get("output_semantics"), dict) else None
    output_route = _route_from_output_semantics(output_semantics)
    final_intent = output_route or _route_from_task_type(task_type)
    multi_intent_dag = [dict(s) for s in task.get("subtasks", []) if isinstance(s, dict)]
    confidence = 0.9
    decision_path = "task_understanding"
    reasoning = str(task.get("reasoning", "")).strip()

    generation_mode = str(task.get("generation_mode", "PREVIEW_ONLY")).strip().upper()
    if generation_mode not in {"FORBIDDEN", "PREVIEW_ONLY", "ALLOW_GENERATION"}:
        generation_mode = "PREVIEW_ONLY"

    # NEW: planner 显式字段 generation_mode / task_type / subtasks
    planner_input = {
        "intent": final_intent,
        "route": final_intent,
        "multi_intent": multi_intent_dag,
        "subtasks": multi_intent_dag,
        "complexity_score": round(complexity_score, 3),
        "context": text,
        "user_id": user_id,
        "task_understanding": task,
        "generation_mode": generation_mode,
        "task_type": task_type,
        "output_semantics": output_semantics,
    }

    route_result = {
        "context": text,
        "user_id": user_id,
        "memory_context": memory_context,
        "intent": final_intent,
        "confidence": round(confidence, 3),
        "route": final_intent,
        "multi_intent": multi_intent_dag,
        "complexity_score": round(complexity_score, 3),
        "planner_input": planner_input,
        "reasoning": reasoning,
        "task_understanding": task,
        "debug_trace": {
            "keyword_score": _keyword_scores(text),
            "heuristic_score": {**heuristic_score, "legacy_note": "routing由任务理解驱动，关键词仅作观测"},
            "llm_used": False,
            "decision_path": decision_path,
            "final_reason": reasoning,
            "task_understanding_applied": True,
            "task_type": task_type,
            "output_semantics": output_semantics or {},
        },
    }
    attach_pipeline_stage(route_result, semantic_contract=resolve_product_intent(text))
    if DEBUG_ROUTER:
        route_result["debug_trace"]["routing_path"] = decision_path
        route_result["debug_trace"]["score_breakdown"] = {
            "keyword_score": route_result["debug_trace"]["keyword_score"],
            "heuristic_score": route_result["debug_trace"]["heuristic_score"],
            "final_confidence": round(confidence, 3),
        }
        route_result["debug_trace"]["decision_reason"] = reasoning
        route_result["debug_trace"]["fallback_reason"] = ""
    if any(keyword in text for keyword in ["修改", "重写", "优化一下", "改成"]):
        write_memory(
            user_id=user_id,
            memory_type="short_term",
            content=f"user_feedback_like query={text[:160]}",
            tags=["feedback", "user_preference"],
            importance_score=build_importance_score(engagement=0.4, recency=1.0, success_rate=0.5),
            context={"stage": "full"},
        )
    write_memory(
        user_id=user_id,
        memory_type="semantic",
        content=f"route_decision route={final_intent} query={text[:160]}",
        tags=["routing", f"route_{final_intent}"],
        importance_score=build_importance_score(engagement=0.2, recency=1.0, success_rate=0.7),
        context={"stage": "full"},
    )
    logger.info("router.route result=%s", route_result)
    print("[ROUTER] task_understanding:", task)
    print("[ROUTER] final route:", final_intent)
    if final_intent not in VALID_ROUTES:
        print("[ERROR] invalid route", final_intent)
    return route_result


# MODIFIED: 优先返回完整 planner_input（含 subtasks/constraints）
def to_planner_input(route_result: dict[str, Any]) -> dict[str, Any]:
    """提取可直接喂给 Planner 的最小结构。"""
    pi = route_result.get("planner_input")
    if isinstance(pi, dict):
        return pi
    tu_raw = route_result.get("task_understanding")
    tu_obj = tu_raw if isinstance(tu_raw, dict) else {}
    return {
        "intent": route_result.get("intent", "full"),
        "route": route_result.get("route", "full"),
        "multi_intent": route_result.get("multi_intent", []),
        "complexity_score": route_result.get("complexity_score", 0.0),
        "context": route_result.get("context", ""),
        "user_id": route_result.get("user_id", "anonymous"),
        "task_understanding": tu_raw if isinstance(tu_raw, dict) else None,
        "generation_mode": tu_obj.get("generation_mode"),
        "task_type": tu_obj.get("task_type"),
    }


def normalize_route_query_output(
    raw: Any,
    *,
    query: str,
    user_id: str,
    trace_id: str,
) -> dict[str, Any]:
    """强制 ``route`` / ``intent`` / ``planner_input`` 为合法 dict，禁止 None / 非 dict 泄漏到 SSE。"""
    if not isinstance(raw, dict):
        logger.error(
            "normalize_route_query_output: non-dict raw type=%s trace_id=%s",
            type(raw).__name__,
            trace_id,
        )
        raw = _route_legacy(query or "", user_id)

    out = dict(raw)
    route = str(out.get("route", "full")).strip().lower() or "full"
    if route not in VALID_ROUTES:
        route = "full"
    intent = str(out.get("intent", route)).strip().lower() or route
    if intent not in VALID_ROUTES:
        intent = route
    out["route"] = route
    out["intent"] = intent

    pi = out.get("planner_input")
    if not isinstance(pi, dict):
        pi = {}
    ctx = str(pi.get("context") or out.get("context") or query or "")
    uid = str(pi.get("user_id") or out.get("user_id") or user_id or "anonymous")
    mi = pi.get("multi_intent")
    if not isinstance(mi, list):
        mi = []
    out["planner_input"] = {
        **pi,
        "intent": str(pi.get("intent", intent)),
        "route": str(pi.get("route", route)),
        "context": ctx,
        "user_id": uid,
        "multi_intent": mi,
        "complexity_score": float(pi.get("complexity_score", out.get("complexity_score", 0.0)) or 0.0),
    }
    return out


# MODIFIED: 文档说明双路径
def route_query(
    query: str,
    user_id: str = "anonymous",
) -> dict[str, Any]:
    """入口：优先任务理解；失败时回退；**永远**返回带 ``planner_input`` dict 的 schema。"""
    trace_id = str(uuid4())
    try:
        raw = route(query, user_id=user_id)
    except Exception:
        logger.exception("route_query: route() crashed trace_id=%s", trace_id)
        raw = _route_legacy(query or "", user_id)
    return normalize_route_query_output(raw, query=query or "", user_id=user_id, trace_id=trace_id)
