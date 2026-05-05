"""三阶段流水线语义：topic（纯探索）/ decision（显式决策窗）/ execution（学习与正文 DAG）。"""

from __future__ import annotations

from typing import Literal

from utils.semantic_contract import OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT, ExecutionContract

PipelineStage = Literal["topic", "decision", "execution"]


def infer_pipeline_stage(
    *,
    route: str,
    planner_input: dict,
    semantic_contract: ExecutionContract | None,
) -> PipelineStage:
    """推断 pipeline_stage（可被 planner_input.workflow_pipeline_stage 显式覆盖）。"""
    pi = planner_input if isinstance(planner_input, dict) else {}
    explicit = (pi.get("workflow_pipeline_stage") or "").strip().lower()
    if explicit in ("topic", "decision", "execution"):
        return explicit  # type: ignore[return-value]

    if (pi.get("selected_topic") or "").strip():
        return "execution"

    r = (route or "full").strip().lower()
    if r in {"content", "analysis"}:
        return "execution"

    if r == "topic":
        return "topic"

    if semantic_contract is not None:
        if (
            semantic_contract.mode == "full"
            and semantic_contract.output_policy == OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT
            and not (semantic_contract.selected_topic or "").strip()
        ):
            return "topic"

    return "execution"


def attach_pipeline_stage(route_result: dict, *, semantic_contract: ExecutionContract | None) -> PipelineStage:
    """写入 route_result['stage'] 与 planner_input['pipeline_stage']。"""
    pi = route_result.get("planner_input")
    if not isinstance(pi, dict):
        route_result["stage"] = "execution"
        return "execution"
    rt = str(route_result.get("route") or pi.get("route") or "full")
    stage = infer_pipeline_stage(route=rt, planner_input=pi, semantic_contract=semantic_contract)
    pi["pipeline_stage"] = stage
    route_result["stage"] = stage
    return stage
