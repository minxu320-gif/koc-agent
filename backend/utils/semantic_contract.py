"""跨层语义契约：描述产品侧 **执行形态 / output_policy**（与 ContextVar 绑定）。

对齐链路：Router → **LoopController** → Planner → Executor → Evaluator → Frontend。

- **不得**参与 Router 的路径决策（route / intent）。
- **仅**影响 LoopController / Planner 之下的执行策略与 DAG 形态（如 ``infer_pipeline_stage``、``plan_tasks``）。
"""
# ExecutionContract — 结构化语义入口（API/SSE 线程内绑定）

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

ExecutionMode = Literal["topic", "content", "analysis", "full"]

# 与 resolver / 下游约定一致的 stage 取值（可按需扩展，保持字符串稳定便于兼容）
STAGE_ANALYSIS = "analysis"
STAGE_TOPIC = "topic"
STAGE_CONTENT = "content"
STAGE_FULL_TOPIC_SELECTION = "full_topic_selection"

OUTPUT_POLICY_EMIT_ANALYSIS = "emit_analysis"
OUTPUT_POLICY_EMIT_TOPICS = "emit_topics"
OUTPUT_POLICY_EMIT_CONTENT = "emit_content"
OUTPUT_POLICY_TWO_PHASE_TOPICS_THEN_CONTENT = "two_phase_topics_then_content"


@dataclass
class ExecutionContract:
    """统一描述当前请求应以何种模式产出（选题 / 正文 / 分析 / 两阶段完整流程）。"""

    mode: ExecutionMode
    topic_count: int = 5
    stage: str = ""
    output_policy: str = ""
    selected_topic: Optional[str] = None
