"""产品意图解析：纯规则，不使用 LLM。输出 ExecutionContract 供 API / 编排增强层消费。"""
# NEW: resolve_product_intent / contract_content_for_selected_topic

from __future__ import annotations

from .semantic_contract import (
    OUTPUT_POLICY_EMIT_ANALYSIS,
    OUTPUT_POLICY_EMIT_CONTENT,
    OUTPUT_POLICY_EMIT_TOPICS,
    OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT,
    STAGE_ANALYSIS,
    STAGE_CONTENT,
    STAGE_FULL_TOPIC_SELECTION,
    STAGE_TOPIC,
    ExecutionContract,
)

# 写/生成类意图下，用于区分「短指令 → 直接正文」与「长描述 → 两阶段：先选题再写」
# 中文里「短句」按去掉空白后的字符数界定；阈值过高会把明显长需求误判为 content。
_SHORT_QUERY_MAX_CHARS = 16

_ANALYSIS_MARKERS = ("分析", "复盘", "对比")
_TOPIC_MARKERS = ("选题", "方向", "做什么")
_WRITE_MARKERS = ("写", "文案", "脚本")


def _contains_any(haystack: str, needles: tuple[str, ...]) -> bool:
    return any(n in haystack for n in needles)


def _is_short_write_query(text: str) -> bool:
    """短句：去掉首尾空白后的字符数不超过阈值（面向中文指令）。"""
    stripped = text.strip()
    return len(stripped) <= _SHORT_QUERY_MAX_CHARS


def resolve_product_intent(query: str) -> ExecutionContract:
    """
    规则优先级（先命中先返回）：
    1. 含「分析 / 复盘 / 对比」→ analysis
    2. 含「选题 / 方向 / 做什么」→ topic
    3. 含「写 / 文案 / 脚本」→ 短句 content，长句 full（两阶段）
    4. 默认 → full（两阶段：先选题）
    """
    q = query or ""
    topic_count = 5

    if _contains_any(q, _ANALYSIS_MARKERS):
        return ExecutionContract(
            mode="analysis",
            topic_count=topic_count,
            stage=STAGE_ANALYSIS,
            output_policy=OUTPUT_POLICY_EMIT_ANALYSIS,
        )

    if _contains_any(q, _TOPIC_MARKERS):
        return ExecutionContract(
            mode="topic",
            topic_count=topic_count,
            stage=STAGE_TOPIC,
            output_policy=OUTPUT_POLICY_EMIT_TOPICS,
        )

    if _contains_any(q, _WRITE_MARKERS):
        if _is_short_write_query(q):
            return ExecutionContract(
                mode="content",
                topic_count=topic_count,
                stage=STAGE_CONTENT,
                output_policy=OUTPUT_POLICY_EMIT_CONTENT,
            )
        return ExecutionContract(
            mode="full",
            topic_count=topic_count,
            stage=STAGE_FULL_TOPIC_SELECTION,
            output_policy=OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT,
        )

    return ExecutionContract(
        mode="full",
        topic_count=topic_count,
        stage=STAGE_FULL_TOPIC_SELECTION,
        output_policy=OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT,
    )


def contract_content_for_selected_topic(title: str) -> ExecutionContract:
    """第二段：用户已选选题 → 仅通过 ExecutionContract 声明正文阶段（非 prompt 控流）。"""
    t = (title or "").strip()
    return ExecutionContract(
        mode="content",
        topic_count=5,
        stage=STAGE_CONTENT,
        output_policy=OUTPUT_POLICY_EMIT_CONTENT,
        selected_topic=t or None,
    )
