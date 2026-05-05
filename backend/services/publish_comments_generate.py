"""发布内容模拟评论：单次 call_llm + parse_llm_json（comments 数组）。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm

logger = logging.getLogger(__name__)

PUBLISH_COMMENTS_LLM_TIMEOUT_S = 180.0

# 与 prompt/API 约定顺序一致；用于强校验与规范化 role 字段
EXPECTED_COMMENT_ROLES: tuple[str, ...] = (
    "普通用户（情绪化）",
    "质疑者（挑刺）",
    "专业分析（理性）",
    "吃瓜群众（娱乐）",
    "行业从业者（深度）",
    "反对意见",
    "支持意见",
    "中立分析",
    "传播角度（传播性）",
    "极端观点（轻度夸张但合理）",
)

PUBLISH_COMMENTS_SYSTEM = (
    "你是中文社交媒体评论模拟专家，只输出严格 JSON 对象，"
    "不要 Markdown 代码围栏、不要解释性前后文；键名必须为 comments；"
    "不得输出 JSON 以外的任何字符。"
)


def _normalize_comments_list(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "")).strip()
        content = str(item.get("content", "")).strip()
        if not content:
            continue
        out.append({"role": role, "content": content})
    return out


def _fixture_comments(source: str) -> list[dict[str, str]]:
    """mock LLM 无 JSON 时的占位，便于本地联调。"""
    snippet = (source or "").strip()[:80] or "（未提供正文）"
    return [
        {
            "role": role,
            "content": f"【模拟】针对「{snippet}…」从「{role}」视角的一条占位评论。",
        }
        for role in EXPECTED_COMMENT_ROLES
    ]


def _build_prompt(user_content: str) -> str:
    roles_block = "\n".join(f'{i + 1}. "{EXPECTED_COMMENT_ROLES[i]}"' for i in range(10))
    return f"""
下面是创作者拟发布的内容（可能为多段文本），请模拟 **10 条** 平台用户评论，用于预演舆情与互动。

【待评论正文】
{user_content.strip()}

硬性要求：
1) 输出 **唯一** 一个 JSON 对象，且顶层仅含键 `comments`。
2) `comments` 为长度 **恰好 10** 的数组；顺序必须与下列 role 列表 **逐条一致**（第 i 个元素的 `role` 必须与第 i 行字符串 **完全一致**，含全角括号与标点）。
3) 每个元素含两个键：`role`（字符串）、`content`（字符串）；不要包含 `id` 键（由服务端生成）。
4) 每条 `content` 为中文，20–150 字为宜；要贴合正文话题，体现该 role 的语气与立场。
5) 「极端观点」仅允许轻度夸张但逻辑上仍可能出现在真实评论区，禁止违法、人身攻击与露骨仇恨言论。

第 1–10 条 `role` 必须依次为（复制粘贴，一字不改）：
{roles_block}

输出 JSON 模板（仅结构示意，请替换为真实内容）：
{{
  "comments": [
    {{ "role": "{EXPECTED_COMMENT_ROLES[0]}", "content": "……" }},
    {{ "role": "{EXPECTED_COMMENT_ROLES[1]}", "content": "……" }}
  ]
}}

请直接输出完整 JSON 对象，不要其它文字。
""".strip()


def _attach_ids(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for row in rows:
        out.append(
            {
                "id": str(uuid.uuid4()),
                "role": row["role"],
                "content": row["content"],
            }
        )
    return out


def _align_to_expected_roles(rows: list[dict[str, str]]) -> list[dict[str, str]] | None:
    """若 LLM 返回 10 条且 role 与期望一致（或顺序一致），则规范化 role 为期望文案。"""
    if len(rows) != 10:
        return None
    by_exact = {r["role"]: r["content"] for r in rows}
    if len(by_exact) != 10:
        return None
    aligned: list[dict[str, str]] = []
    for expected in EXPECTED_COMMENT_ROLES:
        if expected not in by_exact:
            return None
        aligned.append({"role": expected, "content": by_exact[expected]})
    return aligned


def _align_by_order(rows: list[dict[str, str]]) -> list[dict[str, str]] | None:
    """顺序对齐：第 i 条使用期望 role，content 取第 i 条 LLM 输出。"""
    if len(rows) != 10:
        return None
    return [
        {"role": EXPECTED_COMMENT_ROLES[i], "content": rows[i]["content"]}
        for i in range(10)
    ]


def generate_publish_comments(content: str) -> list[dict[str, str]]:
    """基于正文生成 10 条多视角模拟评论；每项含 id、role、content。"""
    text = (content or "").strip()
    if not text:
        raise ValueError("content 不能为空")

    prompt = _build_prompt(text)
    raw = call_llm(prompt, system=PUBLISH_COMMENTS_SYSTEM, timeout_seconds=PUBLISH_COMMENTS_LLM_TIMEOUT_S)
    raw_text = raw or ""

    if "[MOCK LLM RESPONSE]" in raw_text:
        logger.info("publish_comments_generate: mock provider text, using fixture comments")
        return _attach_ids(_fixture_comments(text))

    if "[LLM timeout" in raw_text or "LLM timeout after" in raw_text:
        raise TimeoutError("模拟评论 LLM 等待超时")

    parsed = parse_llm_json(raw_text)
    rows = _normalize_comments_list(parsed.get("comments") if isinstance(parsed, dict) else None)

    aligned = _align_to_expected_roles(rows) or _align_by_order(rows)
    if aligned is None:
        logger.warning(
            "publish_comments_generate: parse got %s rows, expected 10 aligned comments",
            len(rows),
        )
        raise ValueError("模型未返回 10 条有效评论或 role 与约定不一致，请重试")

    return _attach_ids(aligned)
