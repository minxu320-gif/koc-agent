"""Workflow 模块导出。

端到端架构（须对齐）::

    Router（理解问题）
      → LoopController（唯一决策大脑）
      → Planner（生成 DAG）
      → Executor（执行）
      → Evaluator（评分，``evolution.evaluator`` / 契约归一化）
      → Frontend（展示，HTTP/SSE 响应）

本包导出最常用的编排切入点；闭环中枢见 ``workflow.loop_controller``。
"""

from workflow.executor import WorkflowExecutor
from workflow.planner import plan_tasks
from workflow.router import route_query
from workflow.state import WorkflowState

__all__ = ["WorkflowState", "route_query", "plan_tasks", "WorkflowExecutor"]
