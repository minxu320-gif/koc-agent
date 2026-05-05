"""Trending Radar facade: orchestrates signal collection and topic ranking."""

from __future__ import annotations

import json
import logging
from concurrent.futures import TimeoutError as FuturesTimeoutError
from uuid import uuid4
from typing import Any

from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm

from trending.schema import TrendSignal, TrendTopic
from trending.signal_collector import SignalCollector, collect_trending_signals
from trending.topic_ranker import TopicRanker, score_topic

logger = logging.getLogger(__name__)

TREND_ANALYSIS_LLM_TIMEOUT_S = 120.0
KOC_TOPICS_FROM_TRENDS_LLM_TIMEOUT_S = 180.0

TREND_ANALYSIS_SYSTEM = (
    "你是内容趋势分析专家。只输出一个 JSON 对象，不要 Markdown 代码围栏、不要任何解释性前后文。"
    "对象必须包含键 \"trends\"（数组）；数组中每个元素为对象，且包含键："
    "\"trend\"（字符串）、\"description\"（字符串）、\"why_trending\"（字符串，说明为何此时走红、证据或机制）、"
    "\"audience\"（字符串）。"
    "全部使用中文。"
)

KOC_TOPICS_FROM_TRENDS_SYSTEM = (
    "你是 KOC 短视频/小红书内容专家。只输出一个 JSON 对象，不要 Markdown 代码围栏、不要任何解释性前后文。"
    "对象必须包含键 \"topics\"（数组），长度 6 到 10（含边界）。"
    "每个元素为对象，键为：\"title\"（字符串）、\"tags\"（字符串数组，2-5 个短标签）、"
    "\"angle\"（字符串，写清可拍结构/钩子/口播要点，能直接执行）、"
    "\"score\"（0-100 的整数，表示热度与爆款潜力估计）。"
    "要求：选题标题必须具体可拍，禁止空泛口号与大词堆砌（如「把握风口」「时代红利」等单独成题）；"
    "切入点需落到场景、人群、对比、清单、教程步骤等可执行形态。全部使用中文。"
)


def _serialize_signals_for_prompt(signals: Any) -> str:
    """Turn signals into stable JSON text for the user prompt."""
    if signals is None:
        return "[]"
    if isinstance(signals, str):
        return signals.strip() or "[]"
    if not isinstance(signals, (list, tuple)):
        signals = [signals]

    rows: list[dict[str, Any]] = []
    for item in signals:
        if isinstance(item, TrendSignal):
            rows.append(
                {"keyword": item.keyword, "source": item.source, "heat": item.heat}
            )
        elif isinstance(item, dict):
            heat_raw = item.get("heat")
            try:
                heat_val = float(heat_raw) if heat_raw is not None and str(heat_raw).strip() != "" else 0.0
            except (TypeError, ValueError):
                heat_val = 0.0
            rows.append(
                {
                    "keyword": str(item.get("keyword", "")).strip(),
                    "source": str(item.get("source", "")).strip(),
                    "heat": heat_val,
                }
            )
        else:
            rows.append({"keyword": str(item), "source": "", "heat": 0.0})

    return json.dumps(rows, ensure_ascii=False, indent=2)


def _normalize_trends(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        trend = str(item.get("trend", "")).strip()
        if not trend:
            continue
        why = item.get("why_trending")
        if why is None or (isinstance(why, str) and not str(why).strip()):
            why = item.get("explain", "")
        out.append(
            {
                "trend": trend,
                "description": str(item.get("description", "")).strip(),
                "why_trending": str(why or "").strip(),
                "audience": str(item.get("audience", "")).strip(),
            }
        )
    return out


def _serialize_trends_for_prompt(trends: Any) -> str:
    """Accept analyze_trends 输出、趋势 dict 列表或 JSON 字符串。"""
    if trends is None:
        return "[]"
    if isinstance(trends, str):
        return trends.strip() or "[]"
    if isinstance(trends, dict):
        trends = {k: v for k, v in trends.items() if not str(k).startswith("_")}
    if isinstance(trends, dict) and "trends" in trends:
        block = trends.get("trends")
        if isinstance(block, list):
            return json.dumps(block, ensure_ascii=False, indent=2)
        return json.dumps(trends, ensure_ascii=False, indent=2)
    if isinstance(trends, (list, tuple)):
        return json.dumps(list(trends), ensure_ascii=False, indent=2)
    return json.dumps(trends, ensure_ascii=False, indent=2)


def _clamp_topic_score(value: Any) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return 50
    return max(0, min(100, n))


def _normalize_topic_tags(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if s and s not in out:
            out.append(s)
    return out[:12]


def _normalize_koc_topics(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        angle = str(item.get("angle", "")).strip()
        out.append(
            {
                "title": title,
                "score": _clamp_topic_score(item.get("score", 50)),
                "tags": _normalize_topic_tags(item.get("tags")),
                "angle": angle,
            }
        )
    return out


def analyze_trends(signals: Any) -> dict[str, Any]:
    """将 raw signals 转为可做内容的趋势主题；返回结构化 JSON（dict），非纯文本。"""
    serialized = _serialize_signals_for_prompt(signals)
    prompt = f"""
你是内容趋势分析专家。

以下是当前热点信号：
{serialized}

请提炼成内容趋势，每个趋势输出：
- trend（趋势名称）
- description（趋势解释：现象与内容机会）
- why_trending（为何走红：平台/情绪/事件/数据等可观察依据）
- audience（适合人群）

仅输出一个 JSON 对象，格式为 {{"trends": [{{"trend": "...", "description": "...", "why_trending": "...", "audience": "..."}}]}}。
不要 Markdown、不要 JSON 以外的文字。
""".strip()

    raw_text = call_llm(
        prompt,
        system=TREND_ANALYSIS_SYSTEM,
        timeout_seconds=TREND_ANALYSIS_LLM_TIMEOUT_S,
    )
    parsed = parse_llm_json(raw_text or "")
    trends: list[dict[str, str]] = []
    if isinstance(parsed, dict):
        trends = _normalize_trends(parsed.get("trends"))

    rt = raw_text or ""
    diag: dict[str, Any] = {
        "parse_failed": parsed is None,
        "empty_normalized": bool(not trends),
        "llm_timeout_text": ("[LLM timeout" in rt or "timeout after" in rt.lower()),
    }
    if not trends:
        logger.warning(
            "analyze_trends: no valid trends after parse (parsed=%s)",
            "dict" if isinstance(parsed, dict) else type(parsed).__name__,
        )

    return {"trends": trends, "_diag": diag}


def generate_topics_from_trends(trends: Any) -> dict[str, Any]:
    """将趋势转为可执行 KOC 选题；返回结构化 JSON（dict），非纯文本。"""
    serialized = _serialize_trends_for_prompt(trends)
    prompt = f"""
你是KOC内容专家。

基于这些趋势：
{serialized}

生成 6-10 个适合KOC的选题：

每个包含：
- title
- tags
- angle（切入点）
- score（0-100 热度）

选题必须具体可执行：标题能直接用作封面/口播主题；切入点写清镜头结构、信息密度或互动设计。
避免空泛趋势复述；每个选题需能对应至少一种常见内容形态（教程、清单、对比、故事、测评、避坑等）。
仅输出一个 JSON 对象，格式为 {{"topics": [{{"title": "...", "tags": ["..."], "angle": "...", "score": 0}}]}}。
不要 Markdown、不要 JSON 以外的文字。
""".strip()

    raw_text = call_llm(
        prompt,
        system=KOC_TOPICS_FROM_TRENDS_SYSTEM,
        timeout_seconds=KOC_TOPICS_FROM_TRENDS_LLM_TIMEOUT_S,
    )
    parsed = parse_llm_json(raw_text or "")
    topics: list[dict[str, Any]] = []
    if isinstance(parsed, dict):
        topics = _normalize_koc_topics(parsed.get("topics"))

    rt2 = raw_text or ""
    diag2: dict[str, Any] = {
        "parse_failed": parsed is None,
        "empty_normalized": bool(not topics),
        "llm_timeout_text": ("[LLM timeout" in rt2 or "timeout after" in rt2.lower()),
    }
    if not topics:
        logger.warning(
            "generate_topics_from_trends: no valid topics after parse (parsed=%s)",
            "dict" if isinstance(parsed, dict) else type(parsed).__name__,
        )
    elif len(topics) < 6:
        logger.warning(
            "generate_topics_from_trends: got %s topics, expected at least 6",
            len(topics),
        )

    return {"topics": topics[:10], "_diag": diag2}


def _classify_radar_exception(exc: BaseException) -> str:
    """timeout / parse / crash — 用于 status 与日志。"""
    msg = str(exc).lower()
    if isinstance(exc, FuturesTimeoutError) or "timeout" in msg or "timed out" in msg:
        return "timeout"
    if isinstance(exc, (json.JSONDecodeError, ValueError, TypeError, KeyError)):
        return "parse"
    return "crash"


def _diag_to_bucket(diag: dict[str, Any] | None) -> str | None:
    if not isinstance(diag, dict):
        return None
    if diag.get("llm_timeout_text"):
        return "timeout"
    if diag.get("parse_failed") or diag.get("empty_normalized"):
        return "parse"
    return None


def fallback_radar_topics() -> list[dict[str, Any]]:
    """LLM 或解析全失败时的占位选题，保证 API 与 UI 始终有可渲染列表。"""
    return [
        {
            "title": "联调占位：请检查 LLM 配置与网络",
            "score": 72,
            "tags": ["雷达", "占位", "联调"],
            "angle": "真实环境恢复后点「刷新趋势」将替换为模型生成选题。",
        },
        {
            "title": "占位：短视频开头 3 秒留人结构",
            "score": 68,
            "tags": ["结构", "完播", "教程"],
            "angle": "痛点前置 + 结果预告 + 一条反常识；结尾引导评论。",
        },
        {
            "title": "占位：小红书封面标题公式",
            "score": 65,
            "tags": ["小红书", "标题", "清单"],
            "angle": "数字 + 人群 + 结果 + 情绪词；配 3 组前后对照截图。",
        },
    ]


def heuristic_topics_from_signals(signals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """无 LLM：由热点信号生成可渲染选题（毫秒级）。"""
    out: list[dict[str, Any]] = []
    for row in signals:
        kw = str(row.get("keyword", "")).strip()
        if not kw:
            continue
        src = str(row.get("source", "")).strip() or "signal"
        try:
            heat = float(row.get("heat", 0.7))
        except (TypeError, ValueError):
            heat = 0.7
        est = int(min(100, max(45, 40 + heat * 55)))
        out.append(
            {
                "title": f"{kw}｜信号快选题",
                "score": est,
                "tags": [src, "热点信号", "快反"],
                "angle": (
                    f"围绕「{kw}」做短内容：开场一句现象 + 一条可执行观点或清单，结尾引导评论；"
                    f"来源渠道：{src}。"
                ),
            }
        )
    return out[:12]


def run_trending_radar_fast_payload() -> dict[str, Any]:
    """HTTP 快路径：不调用 LLM；启发式选题 + 规则分。后台任务负责 LLM  enrichment 写 Redis。"""
    radar_trace_id = str(uuid4())
    signals: list[dict[str, Any]] = []
    try:
        raw_sig = collect_trending_signals()
        if isinstance(raw_sig, list):
            signals = [dict(x) for x in raw_sig if isinstance(x, dict)]
    except Exception as exc:
        logger.warning("run_trending_radar_fast_payload: collect_trending_signals failed: %s", exc)

    raw_topics = heuristic_topics_from_signals(signals)
    scored: list[dict[str, Any]] = []
    for t in raw_topics:
        try:
            scored.append({**t, "score": score_topic(t)})
        except Exception as exc:
            logger.warning("run_trending_radar_fast_payload: score_topic skip: %s", exc)
            row = dict(t)
            row["score"] = 60
            scored.append(row)
    scored = sorted(scored, key=lambda x: float(x.get("score", 0) or 0), reverse=True)
    if not scored:
        scored = fallback_radar_topics()

    return {
        "topics": scored,
        "signals": signals,
        "trends": [],
        "status": "degraded",
        "source": "heuristic",
        "radar_trace_id": radar_trace_id,
        "error_trace_id": None,
        "detail": "fast_path: signal/heuristic only; LLM enrichment runs in background — refresh shortly for cached model output",
    }


def run_trending_radar_llm_pipeline() -> dict[str, Any]:
    """完整 LLM 管道（仅后台 enrichment / 脚本）；耗时可数十秒至数分钟。"""
    radar_trace_id = str(uuid4())
    extra = {"radar_trace_id": radar_trace_id}

    signals: list[dict[str, Any]] = []
    trends: list[dict[str, Any]] = []
    warnings: list[str] = []
    llm_buckets: list[str] = []
    trends_exc_kind: str | None = None
    topics_exc_kind: str | None = None

    try:
        raw_sig = collect_trending_signals()
        if isinstance(raw_sig, list):
            signals = [dict(x) for x in raw_sig if isinstance(x, dict)]
    except Exception as exc:
        logger.exception("run_trending_radar_llm_pipeline: collect_trending_signals", extra=extra)
        warnings.append(f"signals:{_classify_radar_exception(exc)}:{exc}")

    trends_block: dict[str, Any] = {"trends": [], "_diag": {}}
    try:
        trends_block = analyze_trends(signals)
    except Exception as exc:
        kind = _classify_radar_exception(exc)
        trends_exc_kind = kind
        logger.exception(
            "run_trending_radar_llm_pipeline: analyze_trends kind=%s",
            kind,
            extra=extra,
        )
        warnings.append(f"trends_exc:{kind}:{exc}")
        llm_buckets.append(kind)
        trends_block = {"trends": [], "_diag": {}}
    trends_diag = trends_block.pop("_diag", {}) if isinstance(trends_block, dict) else {}
    if not isinstance(trends_diag, dict):
        trends_diag = {}
    bkt = _diag_to_bucket(trends_diag)
    if bkt:
        llm_buckets.append(bkt)
        logger.warning(
            "run_trending_radar_llm_pipeline: analyze_trends soft-fail bucket=%s diag=%s",
            bkt,
            trends_diag,
            extra=extra,
        )
        warnings.append(f"trends_soft:{bkt}")
    if isinstance(trends_block, dict) and isinstance(trends_block.get("trends"), list):
        trends = [t for t in trends_block["trends"] if isinstance(t, dict)]

    topics_block: dict[str, Any] = {"topics": [], "_diag": {}}
    try:
        topics_block = generate_topics_from_trends(
            {"trends": trends} if trends else {"trends": []}
        )
    except Exception as exc:
        kind = _classify_radar_exception(exc)
        topics_exc_kind = kind
        logger.exception(
            "run_trending_radar_llm_pipeline: generate_topics_from_trends kind=%s",
            kind,
            extra=extra,
        )
        warnings.append(f"topics_exc:{kind}:{exc}")
        llm_buckets.append(kind)
        topics_block = {"topics": [], "_diag": {}}
    topics_diag = topics_block.pop("_diag", {}) if isinstance(topics_block, dict) else {}
    if not isinstance(topics_diag, dict):
        topics_diag = {}
    bkt2 = _diag_to_bucket(topics_diag)
    if bkt2:
        llm_buckets.append(bkt2)
        logger.warning(
            "run_trending_radar_llm_pipeline: generate_topics soft-fail bucket=%s diag=%s",
            bkt2,
            topics_diag,
            extra=extra,
        )
        warnings.append(f"topics_soft:{bkt2}")

    topic_rows: list[dict[str, Any]] = []
    if isinstance(topics_block, dict) and isinstance(topics_block.get("topics"), list):
        topic_rows = [x for x in topics_block["topics"] if isinstance(x, dict)]

    scored: list[dict[str, Any]] = []
    for t in topic_rows:
        try:
            scored.append({**t, "score": score_topic(t)})
        except Exception as exc:
            logger.warning("score_topic skip row: %s", exc, extra=extra)
            row = dict(t) if isinstance(t, dict) else {}
            row["score"] = 60
            scored.append(row)

    scored = sorted(scored, key=lambda x: float(x.get("score", 0) or 0), reverse=True)

    error_trace_id: str | None = None
    status = "ok"
    source = "llm"

    if not scored:
        error_trace_id = str(uuid4())
        scored = fallback_radar_topics()
        status = "degraded"
        source = "fallback"
        warnings.append(f"empty_topics:fallback trace={error_trace_id}")
        logger.error(
            "run_trending_radar_llm_pipeline: using fallback topics trace=%s radar_trace=%s warnings=%s",
            error_trace_id,
            radar_trace_id,
            warnings,
            extra=extra,
        )
    elif trends_exc_kind == "crash" or topics_exc_kind == "crash":
        status = "error"
        source = "llm"
        error_trace_id = str(uuid4())
        if not scored:
            scored = fallback_radar_topics()
        logger.error(
            "run_trending_radar_llm_pipeline: crash-class failure, topics+fallback trace=%s",
            error_trace_id,
            extra=extra,
        )
        warnings.append(f"crash_trace:{error_trace_id}")
    elif warnings or llm_buckets:
        status = "degraded"
        source = "llm"

    return {
        "topics": scored,
        "signals": signals,
        "trends": trends,
        "status": status,
        "source": source,
        "radar_trace_id": radar_trace_id,
        "error_trace_id": error_trace_id,
        "detail": "; ".join(warnings) if warnings else None,
    }


def run_trending_radar_payload() -> dict[str, Any]:
    """向后兼容：等同 ``run_trending_radar_llm_pipeline``（阻塞 LLM）。"""
    return run_trending_radar_llm_pipeline()


def run_trending_radar() -> list[dict[str, Any]]:
    """兼容旧调用：同步跑完整 LLM 管道，仅返回 topics。"""
    return list(run_trending_radar_llm_pipeline().get("topics") or [])


class TrendingRadarService:
    """High-level radar API; does not depend on workflow modules."""

    def __init__(
        self,
        collector: SignalCollector | None = None,
        ranker: TopicRanker | None = None,
    ) -> None:
        self._collector = collector or SignalCollector()
        self._ranker = ranker or TopicRanker()

    def scan(self) -> tuple[list[TrendSignal], list[TrendTopic]]:
        signals = self._collector.collect()
        topics = self._ranker.rank(signals)
        return signals, topics
