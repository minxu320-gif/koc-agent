"""任务理解层：在 router 之前结构化用户意图。

# NEW（九、输出要求）：本模块为任务理解独立文件；公开入口见 ``task_understanding``。

公开入口：``task_understanding(query) -> dict``（规则 + LLM，失败则启发式）。
兼容别名：``understand_task``。
"""

from __future__ import annotations

import logging
from typing import Any

from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm

logger = logging.getLogger(__name__)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


TASK_TYPES = frozenset({"diagnosis", "strategy", "creation", "planning", "mixed"})
SUBTASK_TYPES = frozenset({"analysis", "topic", "content", "optimization"})
OUTPUT_TYPES = frozenset({"topics", "content", "script", "post", "plan"})
GENERATION_MODES = frozenset({"FORBIDDEN", "PREVIEW_ONLY", "ALLOW_GENERATION"})

_TASK_UNDERSTANDING_PROMPT = """
你是 KOC 内容增长场景的任务结构分析器。根据用户自然语言，判断任务类型与需要执行的子任务 DAG。

task_type 含义（必须按此归类）：
- diagnosis：只分析 / 找原因（如：为什么不火、差在哪、数据复盘、诊断问题）
- strategy：要优化建议与改进方向（如：怎么提升、如何改进、优化建议、增长策略要点）
- creation：用户**明确**要求产出可发布级正文（写内容、写文案、写脚本、口播稿、成稿等）
- planning：要**全流程 / 完整方案**（如：从0到1、完整链路、整体方案、一站式规划），尚未单独强调「写稿」时仍可能不含成稿
- mixed：一句话里**同时**包含「分析/诊断/策略」与「明确写文案脚本」等多类硬意图

subtasks.type 只能是：analysis | topic | content | optimization
- depends_on 填写依赖的子任务 **类型**（字符串数组），如 ["analysis"]；无依赖则 []
- priority 从 1 开始，数字越小越先执行
- 除非用户明确要写正文，否则不要加入 content 或 optimization

generation_mode（系统最终以执行层为准，不在此阶段裁剪 DAG）：
- FORBIDDEN：安全/系统受限任务，不允许生成最终内容
- PREVIEW_ONLY：分析/策略类，仅预览
- ALLOW_GENERATION：明确写作/内容产出类，允许生成最终内容

只输出一个 JSON 对象，不要 markdown，不要其它文字。格式严格为：
{{
  "task_type": "diagnosis | strategy | creation | planning | mixed",
  "subtasks": [
    {{"type": "analysis | topic | content | optimization", "priority": 1, "depends_on": []}}
  ],
  "generation_mode": "FORBIDDEN | PREVIEW_ONLY | ALLOW_GENERATION",
  "reasoning": "简要说明判断依据"
}}

用户请求：
{query}
""".strip()


def _contains_any(text: str, keywords: list[str]) -> bool:
    return any(k in text for k in keywords)


# NEW: 输出导向语义解析（不止分类，而是识别用户最终要不要可直接使用的结果）
_OUTPUT_TRUE_MARKERS = [
    "选题",
    "ideas",
    "idea",
    "brainstorm",
    "想几个",
    "推荐内容",
    "做内容",
    "写文案",
    "帮我写",
    "脚本",
    "帖子",
    "小红书",
    "抖音内容",
    "给我方案",
    "给我内容",
    "帮我生成",
    "做什么",
    "给我什么",
]
_OUTPUT_FALSE_MARKERS = [
    "为什么不火",
    "为什么失败",
    "解释机制",
    "算法这样",
    "诊断报告",
    "系统设计讨论",
    "分析原因",
]


def _parse_output_semantics(query: str) -> dict[str, Any]:
    """返回统一结构：intent/need_output/output_type/clarity。"""
    text = (query or "").strip().lower()
    if not text:
        return {
            "intent": "unclear",
            "need_output": False,
            "output_type": [],
            "clarity": "low",
        }

    need_output = _contains_any(text, _OUTPUT_TRUE_MARKERS)
    if _contains_any(text, _OUTPUT_FALSE_MARKERS) and not need_output:
        need_output = False

    output_types: list[str] = []
    if _contains_any(text, ["选题", "ideas", "idea", "brainstorm", "想几个"]):
        output_types.append("topics")
    if _contains_any(text, ["脚本"]):
        output_types.append("script")
    if _contains_any(text, ["帖子", "小红书", "抖音内容"]):
        output_types.append("post")
    if _contains_any(text, ["文案", "内容", "帮我写", "帮我生成"]):
        output_types.append("content")
    if _contains_any(text, ["方案"]):
        output_types.append("plan")
    output_types = [t for t in list(dict.fromkeys(output_types)) if t in OUTPUT_TYPES]

    if need_output:
        if _contains_any(text, ["帮我", "给我", "做什么", "给我什么", "想几个", "生成", "写"]):
            clarity = "high"
        else:
            clarity = "medium"
    else:
        clarity = "medium" if _contains_any(text, _OUTPUT_FALSE_MARKERS) else "low"

    if "topics" in output_types:
        intent = "get_topics"
    elif "script" in output_types:
        intent = "get_script"
    elif "post" in output_types:
        intent = "get_post"
    elif "content" in output_types:
        intent = "get_content"
    elif "plan" in output_types:
        intent = "get_plan"
    else:
        intent = "analyze_only"

    return {
        "intent": intent,
        "need_output": bool(need_output),
        "output_type": output_types,
        "clarity": clarity if clarity in {"high", "medium", "low"} else "low",
    }


# NEW: 硬规则 — 未命中明确写稿信号则禁止成稿
_EXPLICIT_WRITE_MARKERS = [
    "写内容",
    "写文案",
    "写脚本",
    "写笔记",
    "写口播",
    "帮我写",
    "给一版文案",
    "给篇文案",
    "来一篇",
    "出一篇",
    "写一篇",
    "撰文案",
    "撰稿",
    "成稿",
    "口播稿",
    "短视频脚本",
    "完整脚本",
    "生成文案",
    "生成脚本",
    "产出脚本",
    "润色成文案",
    "输出文案",
    "输出脚本",
    "出一稿",
    "写一稿",
    "写稿",
    "来份文案",
    "来条脚本",
]

_WRITE_NEGATIONS = [
    "不要写",
    "别写",
    "不写",
    "不要生成",
    "无需写",
    "不用写",
    "只要分析",
    "仅分析",
    "只分析",
    "不要文案",
    "不出稿",
]


def _explicit_write_intent(text: str) -> bool:
    """用户是否明确要产出可发布级正文（写内容 / 文案 / 脚本等）。"""
    t = (text or "").strip()
    if not t:
        return False
    if _contains_any(t, _WRITE_NEGATIONS):
        return False
    if _contains_any(t, _EXPLICIT_WRITE_MARKERS):
        return True
    if "写" in t and _contains_any(t, ["文案", "脚本", "笔记", "口播", "稿", "一篇", "成稿"]):
        return True
    if "生成" in t and _contains_any(t, ["文案", "脚本", "笔记", "口播", "全文", "成稿"]):
        return True
    return False


def _generation_mode_from_task(task_type: str, query_text: str) -> str:
    t = str(task_type or "").strip().lower()
    q = str(query_text or "").strip().lower()
    if _contains_any(q, ["safety", "system", "系统指令", "安全策略", "越权"]):
        return "FORBIDDEN"
    if t in {"diagnosis", "strategy", "planning"}:
        return "PREVIEW_ONLY"
    if t in {"creation", "mixed"}:
        return "ALLOW_GENERATION"
    return "PREVIEW_ONLY"


def _finalize_task_understanding(
    query: str,
    payload: dict[str, Any],
    *,
    intent_confidence_hint: float | None = None,
) -> dict[str, Any]:
    """# MODIFIED: 产品硬规则收口（generation_mode）+ intent_confidence。"""
    text = (query or "").strip()
    explicit_write = _explicit_write_intent(text)
    task_type = str(payload.get("task_type", "")).strip().lower()
    if task_type not in TASK_TYPES:
        task_type = "strategy"
    subtasks = _normalize_subtasks(payload.get("subtasks"))

    if task_type == "creation" and not explicit_write:
        task_type = "strategy"

    if task_type == "mixed" and not explicit_write:
        task_type = "strategy"
    generation_mode = str(payload.get("generation_mode", "")).strip().upper()
    if generation_mode not in GENERATION_MODES:
        generation_mode = _generation_mode_from_task(task_type, text)

    if not subtasks:
        subtasks = _default_subtasks_for_task_type(task_type, generation_mode == "ALLOW_GENERATION")
    if not subtasks:
        subtasks = [{"type": "analysis", "priority": 1, "depends_on": []}]

    reasoning = str(payload.get("reasoning", "")).strip()
    suffix = "［硬规则：无明确写稿则不成稿；diagnosis/strategy 强制 preview］"
    if reasoning:
        reasoning = f"{reasoning} {suffix}" if suffix not in reasoning else reasoning
    else:
        reasoning = suffix

    if intent_confidence_hint is None:
        intent_confidence_hint = 0.72
    intent_confidence = _clamp(float(intent_confidence_hint), 0.0, 1.0)

    output_semantics = _parse_output_semantics(text)

    return {
        "task_type": task_type,
        "subtasks": subtasks,
        "generation_mode": generation_mode,
        "intent_confidence": intent_confidence,
        "reasoning": reasoning,
        "output_semantics": output_semantics,
    }


def _normalize_subtasks(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            continue
        t = str(item.get("type", "")).strip().lower()
        if t not in SUBTASK_TYPES:
            continue
        pr = item.get("priority", i)
        try:
            pr_i = int(pr)
        except (TypeError, ValueError):
            pr_i = i
        deps_raw = item.get("depends_on", [])
        deps: list[str] = []
        if isinstance(deps_raw, list):
            for d in deps_raw:
                ds = str(d).strip().lower()
                if ds in SUBTASK_TYPES:
                    deps.append(ds)
        out.append({"type": t, "priority": pr_i, "depends_on": list(dict.fromkeys(deps))})
    return sorted(out, key=lambda x: (int(x.get("priority", 999)), x["type"]))


def _default_subtasks_for_task_type(task_type: str, allow_content: bool) -> list[dict[str, Any]]:
    if task_type == "diagnosis":
        return [{"type": "analysis", "priority": 1, "depends_on": []}]
    if task_type == "planning":
        return [
            {"type": "analysis", "priority": 1, "depends_on": []},
            {"type": "topic", "priority": 2, "depends_on": ["analysis"]},
        ]
    if task_type == "creation" and allow_content:
        return [{"type": "content", "priority": 1, "depends_on": []}]
    if task_type == "strategy":
        return [
            {"type": "analysis", "priority": 1, "depends_on": []},
            {"type": "topic", "priority": 2, "depends_on": ["analysis"]},
        ]
    if task_type == "mixed" and allow_content:
        return [
            {"type": "analysis", "priority": 1, "depends_on": []},
            {"type": "topic", "priority": 2, "depends_on": ["analysis"]},
            {"type": "content", "priority": 3, "depends_on": ["topic"]},
        ]
    return [{"type": "analysis", "priority": 1, "depends_on": []}]


def _route_intent_from_task_understanding(
    task_type: str,
    subtasks: list[dict[str, Any]],
    allow_content: bool,
) -> str:
    types_set = {str(s.get("type", "")).lower() for s in subtasks}
    if task_type == "diagnosis":
        return "analysis"
    if task_type == "planning":
        return "full"
    if task_type == "creation":
        return "content" if allow_content and "content" in types_set else "topic"
    if task_type == "strategy":
        if allow_content and "content" in types_set:
            return "full"
        return "analysis"
    if task_type == "mixed":
        return "full"
    return "full"


def heuristic_task_understanding(query: str) -> dict[str, Any]:
    text = (query or "").strip()
    explicit = _explicit_write_intent(text)
    planning_markers = [
        "从0到1",
        "从0到",
        "全流程",
        "完整方案",
        "整体方案",
        "一站式",
        "完整链路",
        "全链路",
    ]
    strong_analysis = _contains_any(
        text,
        [
            "为什么不火",
            "复盘",
            "数据分析",
            "原因",
            "诊断",
            "问题在哪",
            "没流量",
            "播放量",
            "差在哪",
        ],
    )
    strategy_markers = ["优化", "改进", "提升", "建议", "打法", "怎么做", "增长", "策略"]
    multi_connector = _contains_any(text, ["并且", "然后", "顺便", "同时", "还要", "再帮我"])

    if explicit and (strong_analysis or multi_connector):
        task_type = "mixed"
        subtasks = _default_subtasks_for_task_type("mixed", True)
    elif explicit:
        task_type = "creation"
        subtasks = _default_subtasks_for_task_type("creation", True)
    elif _contains_any(text, planning_markers) or _contains_any(
        text,
        ["帮我做一个", "完整流程", "整体规划"],
    ):
        task_type = "planning"
        subtasks = _default_subtasks_for_task_type("planning", False)
    elif strong_analysis:
        task_type = "diagnosis"
        subtasks = _default_subtasks_for_task_type("diagnosis", False)
    elif _contains_any(text, strategy_markers):
        task_type = "strategy"
        subtasks = _default_subtasks_for_task_type("strategy", False)
    else:
        task_type = "strategy"
        subtasks = _default_subtasks_for_task_type("strategy", False)

    return _finalize_task_understanding(
        text,
        {
            "task_type": task_type,
            "subtasks": subtasks,
            "generation_mode": "ALLOW_GENERATION" if explicit else "PREVIEW_ONLY",
            "reasoning": "关键词启发式：无 LLM 或解析失败时的保守回退。",
        },
        intent_confidence_hint=0.68,
    )


def _validate_and_build_payload(data: dict[str, Any], query: str) -> dict[str, Any] | None:
    task_type = str(data.get("task_type", "")).strip().lower()
    if task_type not in TASK_TYPES:
        return None
    raw_subtasks = _normalize_subtasks(data.get("subtasks"))
    generation_mode = str(data.get("generation_mode", "")).strip().upper()
    if generation_mode not in GENERATION_MODES:
        generation_mode = _generation_mode_from_task(task_type, query)
    reasoning = str(data.get("reasoning", "")).strip() or "（模型未给出 reasoning）"
    subtasks = raw_subtasks
    if not subtasks:
        subtasks = _default_subtasks_for_task_type(task_type, generation_mode == "ALLOW_GENERATION")
    if not subtasks:
        subtasks = [{"type": "analysis", "priority": 1, "depends_on": []}]
    return _finalize_task_understanding(
        query,
        {
            "task_type": task_type,
            "subtasks": subtasks,
            "generation_mode": generation_mode,
            "reasoning": reasoning,
        },
        intent_confidence_hint=0.88,
    )


def task_understanding(query: str) -> dict:
    """# NEW（九、输出要求）：对外主入口；LLM + 规则，失败走 ``heuristic_task_understanding``。

    返回键：task_type, subtasks, generation_mode, reasoning
    """
    text = (query or "").strip()
    if not text:
        return _finalize_task_understanding(
            "",
            {
                "task_type": "planning",
                "subtasks": _default_subtasks_for_task_type("planning", False),
                "generation_mode": "PREVIEW_ONLY",
                "reasoning": "空输入默认全流程规划占位。",
            },
            intent_confidence_hint=0.55,
        )

    prompt = _TASK_UNDERSTANDING_PROMPT.format(query=text)
    try:
        raw = call_llm(prompt, system="你是任务结构分析器，只输出严格 JSON，键名与示例一致。")
        parsed = parse_llm_json(raw)
        if isinstance(parsed, dict):
            built = _validate_and_build_payload(parsed, text)
            if built is not None:
                logger.info("task_understanding llm ok task_type=%s", built["task_type"])
                return {
                    "task_type": built["task_type"],
                    "subtasks": built["subtasks"],
                    "generation_mode": built["generation_mode"],
                    "intent_confidence": built["intent_confidence"],
                    "reasoning": built["reasoning"],
                    "output_semantics": built.get("output_semantics", {}),
                }
    except Exception as exc:
        logger.warning("task_understanding LLM failed: %s", exc)

    return heuristic_task_understanding(text)


# NEW: 兼容旧调用名
understand_task = task_understanding

# NEW: 显式导出
__all__ = [
    "task_understanding",
    "understand_task",
    "is_valid_task_understanding",
    "merge_task_understanding_into_route",
]


def is_valid_task_understanding(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    if obj.get("task_type") not in TASK_TYPES:
        return False
    if not isinstance(obj.get("subtasks"), list):
        return False
    generation_mode = str(obj.get("generation_mode", "")).strip().upper()
    if generation_mode not in GENERATION_MODES:
        return False
    if not isinstance(obj.get("reasoning"), str):
        return False
    ic = obj.get("intent_confidence")
    if not isinstance(ic, (int, float)) or isinstance(ic, bool):
        return False
    return 0.0 <= float(ic) <= 1.0


def merge_task_understanding_into_route(
    task_understanding: dict[str, Any],
    *,
    complexity_score: float,
) -> tuple[str, float, str, str, list[dict[str, Any]]]:
    """由任务理解层推导 legacy route、置信度与 multi_intent（planner 可用的 subtask 列表）。"""
    tu = task_understanding
    generation_mode = str(tu.get("generation_mode", "PREVIEW_ONLY")).strip().upper()
    allow_content = generation_mode == "ALLOW_GENERATION"
    subtasks = _normalize_subtasks(tu.get("subtasks"))
    if not subtasks:
        subtasks = [{"type": "analysis", "priority": 1, "depends_on": []}]
    task_type = str(tu.get("task_type", "strategy")).strip().lower()
    if task_type not in TASK_TYPES:
        task_type = "strategy"
    route = _route_intent_from_task_understanding(task_type, subtasks, allow_content)
    confidence = _clamp(0.88 + 0.04 * min(complexity_score, 0.5), 0.86, 0.96)
    reasoning = str(tu.get("reasoning", "")).strip()
    path = "task_understanding"
    return route, confidence, path, reasoning, subtasks
