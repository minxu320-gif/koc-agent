"""Workflow 状态管理。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class WorkflowState:
    query: str
    route: str
    user_id: str = "anonymous"
    steps: list[str] = field(default_factory=list)
    planned_steps: list[str] = field(default_factory=list)
    current_step: str = ""
    artifacts: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    llm_results: list[dict[str, Any]] = field(default_factory=list)
    plan_graph: dict[str, Any] = field(default_factory=dict)
    executor_input: dict[str, Any] = field(default_factory=dict)
    # Routing observability (filled by API from route_query; used for output.confidence_score)
    routing_confidence: float = 0.0
    routing_decision_path: str = ""
    routing_conflict_high: bool = False
    # Per-stage scores + weighted final_score（与 route 级 evaluation 解耦，供 output.final_score）
    final_evaluation: dict[str, Any] = field(default_factory=dict)

    def start_step(self, step: str) -> None:
        self.current_step = step

    def complete_step(self, step: str, payload: Any | None = None) -> None:
        self.steps.append(step)
        if payload is not None:
            self.artifacts[step] = payload
        self.current_step = ""

    def merge_context(self, payload: dict[str, Any] | None = None) -> None:
        """合并执行上下文，供后续步骤复用。"""
        if not payload:
            return
        self.context.update(payload)

    def record_llm_result(self, name: str, result: Any) -> None:
        self.llm_results.append({"name": name, "result": result})
