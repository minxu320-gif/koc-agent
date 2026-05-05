"""通用工具与语义契约（新增层，与 workflow 核心解耦）。"""

from .evaluation_contract import (
    EvaluationContract,
    normalize_evaluation,
    resolve_evaluation_stage_for_api,
    should_redact_evaluation_scores_for_public_ui,
)
from .product_intent_resolver import contract_content_for_selected_topic, resolve_product_intent
from .workflow_context import bind_semantic_contract, get_semantic_contract, reset_semantic_contract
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
    ExecutionMode,
)

__all__ = [
    "EvaluationContract",
    "normalize_evaluation",
    "resolve_evaluation_stage_for_api",
    "should_redact_evaluation_scores_for_public_ui",
    "bind_semantic_contract",
    "contract_content_for_selected_topic",
    "get_semantic_contract",
    "reset_semantic_contract",
    "ExecutionContract",
    "ExecutionMode",
    "OUTPUT_POLICY_EMIT_ANALYSIS",
    "OUTPUT_POLICY_EMIT_CONTENT",
    "OUTPUT_POLICY_EMIT_TOPICS",
    "OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT",
    "STAGE_ANALYSIS",
    "STAGE_CONTENT",
    "STAGE_FULL_TOPIC_SELECTION",
    "STAGE_TOPIC",
    "resolve_product_intent",
]
