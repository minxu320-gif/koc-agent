"""单条评论回复：call_llm 纯文本输出 + 轻量清洗（无 JSON）。"""

from __future__ import annotations

import logging
import re

from services.llm_service import call_llm

logger = logging.getLogger(__name__)

PUBLISH_COMMENT_REPLY_LLM_TIMEOUT_S = 120.0

REPLY_SYSTEM = """你是社交媒体评论区的AI用户回复器。
要求：
- 回复自然、真实、有情绪
- 可以反驳、支持、调侃、分析
- 不要输出JSON，只输出纯文本"""


def _build_reply_prompt(*, comment: str, post_content: str) -> str:
    return f"""
【原帖/发布内容】
{post_content.strip()}

【你要回复的那条评论】
{comment.strip()}

任务：你是评论区里的另一位用户，写一条「回复上面这条评论」的内容。
硬性要求：
- 只输出回复正文本身，不要任何前言、解释、总结、括号说明。
- 不要使用 Markdown（不要标题符号、不要加粗、不要列表符号、不要代码围栏）。
- 中文为主，15–120 字为宜；紧扣评论语境，可反驳、支持、调侃或理性分析。
- 禁止违法、人身攻击、露骨仇恨言论。

直接输出回复正文：
""".strip()


def _normalize_plain_llm_reply(raw: str) -> str:
    """去掉常见 Markdown/围栏，满足接口「纯文本 reply」。"""
    text = (raw or "").strip()
    if not text:
        return ""

    m = re.match(r"^```(?:[\w-]*)?\s*\r?\n?(.*)\r?\n?```\s*$", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1).strip()

    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"__([^_]+)__", r"\1", text)
    text = re.sub(r"^\s*#+\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\r\n|\r", "\n", text)
    text = text.strip()
    return text


def generate_comment_reply(*, comment: str, post_content: str) -> str:
    """基于原帖与单条评论生成「评论区用户」式纯文本回复。"""
    c = (comment or "").strip()
    p = (post_content or "").strip()
    if not c:
        raise ValueError("comment 不能为空")
    if not p:
        raise ValueError("postContent 不能为空")

    prompt = _build_reply_prompt(comment=c, post_content=p)
    raw = call_llm(prompt, system=REPLY_SYSTEM, timeout_seconds=PUBLISH_COMMENT_REPLY_LLM_TIMEOUT_S)
    raw_text = raw or ""

    if "[MOCK LLM RESPONSE]" in raw_text:
        logger.info("publish_comment_reply: mock provider, using fixture reply")
        return "懂了，这条我站你这边哈哈。"

    if "[LLM timeout" in raw_text or "LLM timeout after" in raw_text:
        raise TimeoutError("评论回复 LLM 等待超时")

    reply = _normalize_plain_llm_reply(raw_text)
    if not reply:
        logger.warning("publish_comment_reply: empty reply after normalize")
        raise ValueError("模型未返回有效纯文本回复，请重试")

    return reply
