"""Evaluator：**评分** — 执行后多维启发式打分与改进建议。

全局链路::

    Router → LoopController → Planner → Executor → Evaluator（本模块）→ Frontend

- content：hook 强度、情绪密度、可传播性
- analysis：结构完整性、可执行性

公开入口：``evaluate_result(result, route, stage=None)``；``stage`` 为执行阶段（ExecutionStage），
缺省时按 ``route`` 或 ``result`` 可交付物推断。API 出口还可经 ``utils.evaluation_contract.normalize_evaluation`` 归一化。

另：``evaluate_feedback`` 等供策略优化旁路使用。
"""

from __future__ import annotations

import re
from typing import Any, Literal

# -----------------------------------------------------------------------------
# 评分语义字段（统一输出；``score_scope`` 不再承载 UI 决策）：
#
# - ``score_scope``：仅 **训练 / 分层** 语义（exploration / decision / execution）；不调 UI。
# - ``execution_scope``：``score_scope == "execution"``；策略学习 / memory / closed_loop 闸门。
# - ``ui_scope``：仅由规范化 **ExecutionStage**（topic / analysis / content / full / …）决定，与 ``score_scope`` 解耦。
#
# profile → ``score_scope``（训练标签，与 ExecutionStage / score profile 对齐）：
# - topic_generation → exploration
# - user topic selection（API 补丁）→ decision
# - content generation → execution
# - analysis → exploration；full（含正文维度）→ execution
# -----------------------------------------------------------------------------
ScoreScope = Literal["exploration", "decision", "execution"]
UIScope = Literal["visible", "hidden"]

_SUCCESS_THRESHOLD = 0.58
SUCCESS_THRESHOLD = _SUCCESS_THRESHOLD

# ExecutionStage：与路由解耦，供 evaluation / memory.tags / strategy API 对齐生命周期（全大写常量）
STAGE_TOPIC_GENERATION = "TOPIC_GENERATION"
STAGE_CONTENT_GENERATION = "CONTENT_GENERATION"
STAGE_ANALYSIS = "ANALYSIS"
STAGE_FULL = "FULL"
STAGE_UNKNOWN = "UNKNOWN"

_CANONICAL_STAGES = frozenset(
    {
        STAGE_TOPIC_GENERATION,
        STAGE_CONTENT_GENERATION,
        STAGE_ANALYSIS,
        STAGE_FULL,
        STAGE_UNKNOWN,
    }
)


def normalize_execution_stage(stage_raw: Any) -> str:
    """统一为 ExecutionStage 字符串；Evaluation.stage == Memory ``stage:*`` == Strategy 输出。"""
    if stage_raw is None:
        return STAGE_UNKNOWN
    t = str(stage_raw).strip()
    if not t:
        return STAGE_UNKNOWN
    u = t.upper()
    if u in _CANONICAL_STAGES:
        return u
    key = t.lower().replace("-", "_")
    legacy = {
        "topic": STAGE_TOPIC_GENERATION,
        "topic_generation": STAGE_TOPIC_GENERATION,
        "content": STAGE_CONTENT_GENERATION,
        "content_generation": STAGE_CONTENT_GENERATION,
        "analysis": STAGE_ANALYSIS,
        "full": STAGE_FULL,
        "unknown": STAGE_UNKNOWN,
    }
    if key in legacy:
        return legacy[key]
    return STAGE_FULL


def route_to_stage(route: Any) -> str:
    """legacy route → ExecutionStage（无 result 推断时）。"""
    r = str(route or "full").strip().lower()
    if r not in {"topic", "content", "analysis", "full"}:
        r = "full"
    return {
        "topic": STAGE_TOPIC_GENERATION,
        "content": STAGE_CONTENT_GENERATION,
        "analysis": STAGE_ANALYSIS,
        "full": STAGE_FULL,
    }[r]


def _payload_has_topics(topic_payload: Any) -> bool:
    if isinstance(topic_payload, dict):
        topics = topic_payload.get("topics", [])
        return isinstance(topics, list) and len(topics) > 0
    if isinstance(topic_payload, list):
        return any(_payload_has_topics(item) for item in topic_payload)
    return False


def _payload_has_content_or_script(content_payload: Any) -> bool:
    if isinstance(content_payload, dict):
        script = str(content_payload.get("script", "")).strip()
        content = str(content_payload.get("content", "")).strip()
        return bool(script or content)
    if isinstance(content_payload, list):
        return any(_payload_has_content_or_script(item) for item in content_payload)
    if isinstance(content_payload, str):
        return bool(content_payload.strip())
    return False


def infer_evaluation_stage(result: dict[str, Any], route: Any) -> str:
    """按最终可交付物推断评分阶段：full 路由下仅有选题时用 TOPIC，有成稿时用 FULL。"""
    res = result if isinstance(result, dict) else {}
    r = str(route or "full").strip().lower()
    if r != "full":
        return route_to_stage(r)
    if _payload_has_content_or_script(res.get("content")):
        return STAGE_FULL
    if _payload_has_topics(res.get("topic")):
        return STAGE_TOPIC_GENERATION
    if res.get("analysis"):
        return STAGE_ANALYSIS
    return STAGE_FULL


def _stage_to_score_profile(stage: str) -> str:
    """ExecutionStage → 与既有维度分支一致的 profile key（topic/content/analysis/full）。"""
    s = str(stage or "").strip().upper()
    if s == STAGE_TOPIC_GENERATION:
        return "topic"
    if s == STAGE_CONTENT_GENERATION:
        return "content"
    if s == STAGE_ANALYSIS:
        return "analysis"
    return "full"


def infer_score_scope_for_profile(score_profile: str) -> ScoreScope:
    """由 evaluate_result 内部使用的 score profile 推断 score_scope（仅标签）。"""
    sp = str(score_profile or "").strip().lower()
    if sp == "topic":
        return "exploration"
    if sp == "content":
        return "execution"
    if sp == "analysis":
        return "exploration"
    return "execution"


def infer_score_scope_for_normalized_stage(stage_normalized: str) -> ScoreScope:
    """由 normalize_execution_stage 后的阶段字符串推断 score_scope（仅标签）。"""
    prof = _stage_to_score_profile(stage_normalized)
    return infer_score_scope_for_profile(prof)


def default_ui_scope_for_training_scope(training_scope: str) -> UIScope:
    """契约默认：exploration / decision / execution 均可对外展示（hidden 预留给后续收紧策略）。"""
    _ = training_scope
    return "visible"


def derive_execution_scope_from_training_scope(training_scope: str) -> bool:
    return str(training_scope or "").strip().lower() == "execution"


def ui_scope_for_execution_stage(stage_norm: str) -> UIScope:
    """是否可对 UI 展示：仅由规范化 ExecutionStage 决定，**不**读取 ``score_scope``。

    约定：选题（TOPIC）、分析（ANALYSIS）、正文执行（CONTENT）、综合交付（FULL）均为 visible；
    UNKNOWN 保守为 visible（预留给后续按 stage 收紧策略）。
    """
    u = str(stage_norm or "").strip().upper()
    if u == STAGE_TOPIC_GENERATION:
        return "visible"
    if u == STAGE_ANALYSIS:
        return "visible"
    if u == STAGE_CONTENT_GENERATION:
        return "visible"
    if u == STAGE_FULL:
        return "visible"
    if u == STAGE_UNKNOWN:
        return "visible"
    return "visible"


def score_scope_user_topic_selection() -> Literal["decision"]:
    """用户选题锚点（UI / 请求参数），无选题生成 rubric 时由编排层引用此常量标记 decision。"""
    return "decision"


# NEW: 情绪密度词典
_EMOTION_LEXICON = frozenset(
    (
        "焦虑",
        "崩溃",
        "破防",
        "治愈",
        "爽",
        "感动",
        "怒",
        "惊喜",
        "遗憾",
        "后悔",
        "期待",
        "担心",
        "压力",
        "共鸣",
        "代入",
        "心疼",
        "无奈",
        "兴奋",
        "失落",
        "温暖",
        "扎心",
        "上头",
        "下头",
        "emo",
    )
)


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def _failed_node_count(result: dict[str, Any]) -> int:
    meta = result.get("execution_meta") if isinstance(result.get("execution_meta"), dict) else {}
    fn = meta.get("failed_nodes", [])
    return len(fn) if isinstance(fn, list) else 0


def _extract_texts(result: dict[str, Any]) -> tuple[str, str, list[str]]:
    out = result.get("output") if isinstance(result.get("output"), dict) else {}
    content_text = str(out.get("content_text", "") if isinstance(out, dict) else "")
    analysis_text = str(out.get("analysis_text", "") if isinstance(out, dict) else "")
    warnings: list[str] = []
    if isinstance(out.get("warnings"), list):
        warnings = [str(w) for w in out["warnings"] if w]
    if not content_text.strip() and isinstance(result.get("content"), dict):
        content_text = str(result["content"].get("script", "") or result["content"].get("body", "") or "")
    if not analysis_text.strip() and result.get("analysis"):
        a = result["analysis"]
        if isinstance(a, dict):
            analysis_text = str(a.get("summary", "") or a.get("text", "") or "")
        elif isinstance(a, str):
            analysis_text = a
    return content_text.strip(), analysis_text.strip(), warnings


def _opening_window(text: str, max_chars: int = 200) -> str:
    t = text.strip()
    if not t:
        return ""
    return t[: min(max_chars, len(t))]


def _score_hook_strength(content_text: str) -> float:
    """content：开头钩子强度（反差、提问、数字、强刺激词等）。"""
    t = content_text.strip()
    if len(t) < 18:
        return _clamp01(0.26)
    head = _opening_window(t, 220)
    s = 0.4
    if re.search(r"[?!？!…]", head):
        s += 0.12
    if any(x in head for x in ("反而", "却", "没想到", "别再", "千万别", "居然", "惊呆了", "离谱")):
        s += 0.14
    if re.search(r"\d", head):
        s += 0.09
    if any(x in head for x in ("为什么", "凭什么", "怎么", "如何", "谁懂")):
        s += 0.09
    if head.startswith("大家好") and "？" not in head and "?" not in head and len(head) < 35:
        s -= 0.08
    return _clamp01(s)


def _score_emotional_density(content_text: str) -> float:
    """content：情绪词密度 + 感叹/省略号等情绪标点。"""
    t = content_text.strip()
    if len(t) < 25:
        return _clamp01(0.28)
    hits = sum(t.count(w) for w in _EMOTION_LEXICON if w in t)
    bonus = len(re.findall(r"[!！…]{1,}", t)) * 0.04
    denom = max(len(t) / 100.0, 1.0)
    density = hits / denom
    s = 0.34 + 0.48 * _clamp01(min(2.2, density) / 2.2) + min(0.12, bonus)
    return _clamp01(s)


def _score_shareability(content_text: str) -> float:
    """content：转发/收藏动机、清单化、金句短行、体量是否利于剪辑传播。"""
    t = content_text.strip()
    if len(t) < 35:
        return _clamp01(0.3)
    s = 0.38
    if any(x in t for x in ("转发", "收藏", "保存", "截图", "发给", "闺蜜", "兄弟")):
        s += 0.12
    if any(x in t for x in ("点赞", "评论", "关注", "私信")):
        s += 0.06
    if re.search(r"(^|\n)\s*[\d一二三四五六][、.．\s]", t):
        s += 0.11
    lines = [x.strip() for x in t.split("\n") if x.strip()]
    punchy = sum(1 for L in lines if 6 <= len(L) <= 48)
    if punchy >= 2:
        s += 0.09
    L = len(t)
    if 140 <= L <= 3200:
        s += 0.09
    elif L > 4500:
        s -= 0.06
    return _clamp01(s)


def _score_structural_completeness(analysis_text: str) -> float:
    """analysis：章节链、列表、分段是否完整。"""
    t = analysis_text.strip()
    if len(t) < 32:
        return _clamp01(0.3)
    s = 0.44
    markers = ("现状", "问题", "原因", "结论", "建议", "风险", "数据", "对比", "总结", "复盘")
    hits = sum(1 for m in markers if m in t)
    s += 0.055 * min(hits, 5)
    if any(x in t for x in ("1.", "2.", "-", "•", "·", "第一", "第二", "第三")):
        s += 0.12
    lines = [x for x in t.split("\n") if x.strip()]
    if len(lines) >= 4:
        s += 0.1
    if len(t) > 500 and len(lines) <= 1:
        s -= 0.12
    return _clamp01(s)


def _score_actionability(analysis_text: str) -> float:
    """analysis：是否给出可执行动作、优先级与度量。"""
    t = analysis_text.strip()
    if len(t) < 28:
        return _clamp01(0.3)
    s = 0.42
    action_markers = (
        "建议",
        "可以",
        "应该",
        "优先",
        "下一步",
        "尝试",
        "执行",
        "落地",
        "指标",
        "复盘",
        "优化",
        "调整",
        "A/B",
        "可量化",
        "本周",
        "天内",
        "立刻",
        "先",
    )
    hits = sum(1 for m in action_markers if m in t)
    s += 0.045 * min(hits, 6)
    if re.search(r"^\s*[\d一二三四五][、.．\s]", t, re.M):
        s += 0.07
    return _clamp01(s)


def _aggregate_score(values: list[float], failed_nodes: int) -> float:
    if not values:
        return 0.0
    v = sum(values) / len(values)
    if failed_nodes:
        v *= max(0.72, 1.0 - 0.08 * min(failed_nodes, 3))
    return _clamp01(v)


def _feedback_for_weakest(dims: dict[str, float]) -> str | None:
    hints = {
        "hook_strength": "开头钩子偏弱：前 3 秒增加反差、提问、具体数字或痛点句。",
        "emotional_density": "情绪密度不足：补充具体感受、场景细节或利益冲突，避免纯信息罗列。",
        "shareability": "可传播性一般：增加可截图金句、清单结构，或点明「为何值得转发/收藏」。",
        "structural_completeness": "结构不完整：补齐「现状—原因—结论/建议」链条，并加小标题或编号。",
        "actionability": "可执行性偏弱：写出可落地的下一步、优先级与可量化指标或时间节点。",
    }
    if not dims:
        return None
    weakest = min(dims, key=lambda k: dims[k])
    if dims[weakest] >= 0.55:
        return None
    return hints.get(weakest)


def _build_feedback(
    dims: dict[str, float],
    score_profile: str,
    warnings: list[str],
    failed_nodes: int,
    content_len: int,
    analysis_len: int,
) -> str:
    sp = str(score_profile or "full").strip().lower()
    tips: list[str] = []
    if failed_nodes:
        tips.append(f"有 {failed_nodes} 个节点执行失败，建议缩短链路或检查上游依赖后重试。")
    for w in warnings[:3]:
        if w == "NO_CONTENT_GENERATED" and sp in {"content", "full"}:
            tips.append("未检测到成稿正文：可明确要求写脚本/口播稿，或检查路由是否为纯分析模式。")
        elif w == "NO_ANALYSIS_TEXT" and sp in {"analysis", "full"}:
            tips.append("分析段落过短：可补充数据对比、原因假设与可验证的优化假设。")

    wk = _feedback_for_weakest(dims)
    if wk:
        tips.append(wk)

    if sp in {"content", "full"} and content_len < 80:
        tips.append("正文体量偏少：在合规前提下补充论据、步骤或示例，便于传播。")
    if sp in {"analysis", "full", "topic"} and analysis_len < 40:
        tips.append("分析段落可加长：补充对比对象与分点结论。")

    if not tips:
        tips.append("整体达标：可继续做开头 A/B 与结构微调，用数据验证传播与转化。")
    return " ".join(tips)


def _is_success(
    score: float,
    failed_nodes: int,
    score_profile: str,
    content_len: int,
    analysis_len: int,
    warnings: list[str],
) -> bool:
    sp = str(score_profile or "full").strip().lower()
    if failed_nodes > 0:
        return False
    if score < _SUCCESS_THRESHOLD:
        return False
    if sp == "content" and content_len < 40:
        return False
    if sp == "analysis" and analysis_len < 30:
        return False
    if sp in {"content", "full"} and "NO_CONTENT_GENERATED" in warnings and content_len < 20:
        return False
    return True


# NEW: 路由分维度评分主入口
def evaluate_result(result: Any, route: Any, stage: str | None = None) -> dict[str, Any]:
    """按执行阶段（stage）选择 content / analysis / topic / full 维度集。

    核心语义字段（稳定契约）：``score``、``score_scope``、``execution_scope``、``ui_scope``、
    ``dimensions``、``feedback``。其中 ``ui_scope`` 仅由规范化 ``stage`` 推导，与 ``score_scope`` 无关。

    另保留 ``stage``、``is_success`` 供编排 / memory / API 聚合（非 UI 闸门字段）。
    """
    res = result if isinstance(result, dict) else {}
    r = str(route or "full").strip().lower()
    if r not in {"topic", "content", "analysis", "full"}:
        r = "full"

    stage_resolved = (str(stage).strip() if stage is not None and str(stage).strip() else "") or infer_evaluation_stage(
        res, r
    )
    sp = _stage_to_score_profile(stage_resolved)

    content_text, analysis_text, warnings = _extract_texts(res)
    failed_nodes = _failed_node_count(res)

    dimensions: dict[str, float] = {}

    if sp == "content":
        dimensions = {
            "hook_strength": round(_score_hook_strength(content_text), 4),
            "emotional_density": round(_score_emotional_density(content_text), 4),
            "shareability": round(_score_shareability(content_text), 4),
        }
        score_vals = list(dimensions.values())
    elif sp == "analysis":
        dimensions = {
            "structural_completeness": round(_score_structural_completeness(analysis_text), 4),
            "actionability": round(_score_actionability(analysis_text), 4),
        }
        score_vals = list(dimensions.values())
    elif sp == "topic":
        blob = analysis_text or content_text
        dimensions = {
            "structural_completeness": round(_score_structural_completeness(blob), 4),
            "actionability": round(_score_actionability(blob), 4),
        }
        score_vals = list(dimensions.values())
    else:
        # full：同时评正文与分析与传播/结构
        dimensions = {
            "hook_strength": round(_score_hook_strength(content_text), 4),
            "emotional_density": round(_score_emotional_density(content_text), 4),
            "shareability": round(_score_shareability(content_text), 4),
            "structural_completeness": round(_score_structural_completeness(analysis_text), 4),
            "actionability": round(_score_actionability(analysis_text), 4),
        }
        score_vals = list(dimensions.values())

    score = round(_aggregate_score(score_vals, failed_nodes), 4)
    feedback = _build_feedback(
        dimensions,
        sp,
        warnings,
        failed_nodes,
        len(content_text),
        len(analysis_text),
    )
    is_success = _is_success(
        score,
        failed_nodes,
        sp,
        len(content_text),
        len(analysis_text),
        warnings,
    )

    stage_norm = normalize_execution_stage(stage_resolved)
    training = infer_score_scope_for_profile(sp)
    exec_scope = derive_execution_scope_from_training_scope(training)
    ui_vis = ui_scope_for_execution_stage(stage_norm)
    return {
        "score": score,
        "score_scope": training,
        "execution_scope": exec_scope,
        "ui_scope": ui_vis,
        "dimensions": dimensions,
        "feedback": feedback,
        "stage": stage_norm,
        "is_success": is_success,
    }


# NEW: 供 evolution.optimizer 将反馈转为标量 reward
def evaluate_feedback(feedback: dict[str, Any]) -> dict[str, Any]:
    """从 ``collect_feedback`` 结果中抽取 optimize_strategy 所需的 reward / success。"""
    fb = feedback if isinstance(feedback, dict) else {}
    metrics = fb.get("metrics") if isinstance(fb.get("metrics"), dict) else {}
    engagement = float(metrics.get("engagement", 0.5) or 0.5)
    wr = metrics.get("workflow_run_score")
    if wr is not None:
        engagement = _clamp01(0.55 * engagement + 0.45 * float(wr))
    else:
        engagement = _clamp01(engagement)
    success = bool(engagement >= 0.55)
    return {
        "score": round(engagement, 6),
        "score_scope": "execution",
        "execution_scope": True,
        "ui_scope": ui_scope_for_execution_stage(STAGE_CONTENT_GENERATION),
        "reward": round(engagement, 6),
        "success": success,
    }


__all__ = [
    "ScoreScope",
    "UIScope",
    "default_ui_scope_for_training_scope",
    "derive_execution_scope_from_training_scope",
    "ui_scope_for_execution_stage",
    "evaluate_result",
    "evaluate_feedback",
    "infer_score_scope_for_profile",
    "infer_score_scope_for_normalized_stage",
    "score_scope_user_topic_selection",
    "SUCCESS_THRESHOLD",
    "STAGE_TOPIC_GENERATION",
    "STAGE_CONTENT_GENERATION",
    "STAGE_ANALYSIS",
    "STAGE_FULL",
    "STAGE_UNKNOWN",
    "normalize_execution_stage",
    "route_to_stage",
    "infer_evaluation_stage",
]
