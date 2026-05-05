"""热点选题：单次 call_llm + parse_llm_json（对象内 topics 数组）。"""

from __future__ import annotations

import logging
from typing import Any

from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm

logger = logging.getLogger(__name__)


class HotTopicLLMTimeoutError(Exception):
    """单次热点选题 LLM 超过 HOT_TOPIC_LLM_TIMEOUT_S。"""


# 单次热点选题 LLM 线程等待上限（秒；与 call_llm 可选参数对齐）
HOT_TOPIC_LLM_TIMEOUT_S = 180.0

HOT_TOPIC_SYSTEM = (
    "你是资深短视频/小红书内容策划，只输出严格 JSON 对象，"
    "不要 Markdown 围栏、不要解释文字；键名必须与用户要求一致。"
)


def _clamp_score(value: Any) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return 50
    return max(0, min(100, n))


def _normalize_tags(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if s and s not in out:
            out.append(s)
    return out[:12]


def _normalize_topics_list(raw: Any) -> list[dict[str, Any]]:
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
                "score": _clamp_score(item.get("score", 50)),
                "tags": _normalize_tags(item.get("tags")),
                "angle": angle,
            }
        )
    return out


def _fixture_topics() -> list[dict[str, Any]]:
    """本地 mock LLM 无 JSON 时的占位数据，便于联调 UI。"""
    return [
        {
            "title": "军训消暑：宿舍神器清单",
            "score": 88,
            "tags": ["大学生", "好物", "夏季"],
            "angle": "痛点清单 + 对比测评，引导收藏与评论「你还用过什么」。",
        },
        {
            "title": "早八素颜：3 分钟出门妆",
            "score": 76,
            "tags": ["美妆", "通勤", "教程"],
            "angle": "快节奏分镜 + 产品特写，强调「真实赶课场景」。",
        },
        {
            "title": "实习简历：HR 一眼过的写法",
            "score": 71,
            "tags": ["求职", "干货", "模板"],
            "angle": "反例打码 + 修改前后对照，结尾送自检表。",
        },
        {
            "title": "校园恋爱：暧昧期聊天怎么接",
            "score": 65,
            "tags": ["情感", "段子", "互动"],
            "angle": "情景剧 + 评论区投票「你会怎么回」。",
        },
        {
            "title": "食堂隐藏吃法：窗口组合攻略",
            "score": 58,
            "tags": ["美食", "探店", "校园"],
            "angle": "第一视角跟拍 + 价格字幕，刺激同款打卡。",
        },
    ]


def generate_hot_topics() -> list[dict[str, Any]]:
    """生成 5–10 条热点选题；返回 dict 列表（title/score/tags/angle）。"""
    prompt = """
请根据当下中文短视频与小红书平台常见热点，生成 5 到 10 个「爆款潜力」选题。

输出一个 JSON 对象（仅此一个对象，无其它文字），格式严格如下：
{
  "topics": [
    {
      "title": "选题标题（短、有冲击力）",
      "score": 0,
      "tags": ["标签1", "标签2"],
      "angle": "一句话说明切入角度或内容结构"
    }
  ]
}

字段要求：
1) topics 数组长度必须在 5 到 10 之间（含边界）。
2) score 为 0-100 的整数，表示爆款潜力估计，分数越高越靠前。
3) tags 为 2-5 个中文短标签字符串。
4) angle 为中文，30-80 字为宜。
5) 全部内容使用中文。
""".strip()

    raw = call_llm(prompt, system=HOT_TOPIC_SYSTEM, timeout_seconds=HOT_TOPIC_LLM_TIMEOUT_S)
    parsed = parse_llm_json(raw or "")
    topics: list[dict[str, Any]] = []
    if isinstance(parsed, dict):
        topics = _normalize_topics_list(parsed.get("topics"))

    raw_text = raw or ""

    if not topics and "[MOCK LLM RESPONSE]" in raw_text:
        logger.info("hot_topic_generate: mock provider text, using fixture topics")
        return _fixture_topics()

    if not topics and ("[LLM timeout" in raw_text or "LLM timeout after" in raw_text):
        raise HotTopicLLMTimeoutError("热点选题 LLM 等待超时")

    if len(topics) < 5:
        logger.warning("hot_topic_generate: got %s topics, expected at least 5", len(topics))

    if not topics:
        raise ValueError("模型未返回有效 topics，请重试或检查 LLM 配置")

    return topics[:10]
