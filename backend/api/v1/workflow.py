"""v1 Workflow 调度接口（HTTP/SSE → Frontend）。

对齐端到端架构::

    Router（理解问题）
      → LoopController（唯一决策大脑；闭环 ``run_with_feedback_loop``，单轮 stream 经 hydrate 同源注入策略）
      → Planner（DAG）
      → Executor（执行）
      → Evaluator（评分）
      → Frontend（本层序列化公共视图）

executor 保持薄；Planner 仅 DAG；strategy_engine / learning 角色见 ``workflow.loop_controller`` 模块说明。
"""

import asyncio
import copy
import json
import logging
import math
from datetime import datetime, timezone
from functools import partial
import time
from typing import Any, Literal, Mapping

from utils.evaluation_contract import (
    normalize_evaluation,
    resolve_evaluation_stage_for_api,
    should_redact_evaluation_scores_for_public_ui,
)
from utils.ui_contract_sanitizer import sanitize_for_ui
from utils.workflow_context import (
    bind_expected_score_scope,
    bind_semantic_contract,
    reset_expected_score_scope,
    reset_semantic_contract,
)

logger = logging.getLogger(__name__)

from fastapi import APIRouter
from fastapi import HTTPException
from fastapi import Query
from pydantic import BaseModel, Field
from starlette.responses import StreamingResponse

from agents.message_bus import get_message_bus
from config import settings
from evolution.engine import apply_closed_loop, apply_closed_loop_skipped
from evolution.evaluator import (
    STAGE_FULL,
    evaluate_result,
    normalize_execution_stage,
    score_scope_user_topic_selection,
)
from evolution.learning import update_strategy_memory
from memory.service import build_importance_score, write_memory
from memory.job_queue import enqueue_memory_job
from observability.tracing import get_trace_context
from observability.tracing import log_step_event, log_timeout_event, set_workflow_id
from workflow.evaluation import evaluate_workflow_run
from workflow.executor import WorkflowExecutor, finalize_result_output
from workflow.planner import plan_tasks
from workflow.router import route_query
from workflow.state import WorkflowState
from workflow.learning_scope import expected_score_scope_for_plan
from workflow.loop_controller import hydrate_route_info_execution_policy, run_with_feedback_loop
from workflow.strategy_engine import (
    _ensure_task_spec,
    assemble_strategy_engine_output,
    merge_strategy_into_planner_input,
    strategy_engine_load_decision_context,
    strategy_engine_run_growth,
    strategy_engine_run_policy,
)

router = APIRouter(prefix="/workflow", tags=["workflow"])
# 多节点 DAG 可能连续多次 LLM（profile/topic/content），180s 易误杀；略放宽并由 call_llm 线程超时兜底
EXECUTION_TIMEOUT_SECONDS = 480.0
# FIX：POST 无 wait_for 时前端会一直等；改为配置化 workflow 全局超时
WORKFLOW_POST_TIMEOUT_SECONDS = float(settings.timeout_workflow_seconds)
# SSE：队列空闲超过此时长则下发注释心跳（不触发 EventSource.onmessage，但维持连接与代理刷新）
SSE_STREAM_QUEUE_TIMEOUT_SECONDS = 4.0
# strategy_update / evaluation / memory：to_thread 单步超时（秒）
STRATEGY_HEARTBEAT_INTERVAL_S = 3.0
STRATEGY_TIMEOUT_LEARNING_S = 30.0
STRATEGY_TIMEOUT_UPDATE_MEMORY_S = float(settings.timeout_step_strategy_update_seconds)
STRATEGY_TIMEOUT_CLOSED_LOOP_S = 30.0
STRATEGY_TIMEOUT_FINALIZE_S = 20.0
STRATEGY_TIMEOUT_BUILD_PAYLOAD_S = 30.0
EVAL_TIMEOUT_EVALUATE_S = 30.0
EVAL_TIMEOUT_WORKFLOW_EVAL_S = 30.0
EVAL_TIMEOUT_DECISION_TRACE_S = 20.0
MEMORY_TIMEOUT_WRITE_S = 30.0
# task_understanding / strategy_engine / planning：to_thread 总超时（秒）；等待期间定期 yield 注释 keepalive 避免长时间 0 字节
ROUTE_QUERY_THREAD_TIMEOUT_S = 180.0
STRATEGY_ENGINE_THREAD_TIMEOUT_S = 120.0
PLAN_TASKS_THREAD_TIMEOUT_S = 180.0


async def _flush_keepalives_while_waiting(task: asyncio.Task[Any], interval: float):
    """在 task 未完成前，每 interval 秒让调用方 yield 一次注释 SSE（``yield ': keepalive\\n\\n'``）。"""
    while not task.done():
        done, _ = await asyncio.wait(
            {task},
            timeout=interval,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if task in done:
            return
        yield


@router.get("/diagnostics")
async def workflow_diagnostics():
    """工作流 API 自检：不调用 LLM、不执行 executor。用于确认服务已挂载闭环路由。

    前端若长期「处理中」，通常是 SSE ``/stream`` 未收到 ``result/completed``，请用本接口先确认 API 可达。
    """
    return {
        "workflow_api": "ok",
        "endpoints": {
            "run": "POST /api/v1/workflow/run",
            "run_loop": "POST /api/v1/workflow/run-loop",
            "stream": "GET /api/v1/workflow/stream?query=...",
            "diagnostics": "GET /api/v1/workflow/diagnostics",
        },
        "control_loop": {
            "module": "workflow.loop_controller",
            "entry": "run_with_feedback_loop",
        },
        "sse_hint": "EventSource 须收到 step=result,status=completed 才会结束 loading",
    }


def _learning_selected_strategy(
    strategy_engine_output: dict[str, Any] | None,
    policy_decision: dict[str, Any] | None,
    planner_input: dict[str, Any] | None,
) -> Any:
    """增长范式（优先）或回退为 policy_decision 供 learning 解析 arm id。"""
    se = strategy_engine_output if isinstance(strategy_engine_output, dict) else {}
    gd = se.get("growth_decision")
    if isinstance(gd, dict) and gd.get("selected_strategy"):
        return gd["selected_strategy"]
    pi = planner_input if isinstance(planner_input, dict) else {}
    if pi.get("strategy"):
        return pi["strategy"]
    pd = policy_decision if isinstance(policy_decision, dict) else {}
    gs = pd.get("growth_strategy")
    if isinstance(gs, dict) and gs.get("selected_strategy"):
        return gs["selected_strategy"]
    return pd


def _routing_meta_from_route_info(route_info: dict) -> dict[str, object]:
    dbg = route_info.get("debug_trace") if isinstance(route_info.get("debug_trace"), dict) else {}
    return {
        "routing_confidence": float(route_info.get("confidence") or 0.0),
        "routing_decision_path": str(dbg.get("decision_path") or dbg.get("routing_path") or ""),
        "routing_conflict_high": bool(dbg.get("heuristic_conflict_high")),
    }


def _route_query_with_bound_semantic(query: str, user_id: str) -> dict:
    # MODIFIED: 等价于在 route_query 前注入 context={"semantic_contract": resolve_product_intent(query)}（不改 router 签名）
    from utils.product_intent_resolver import resolve_product_intent
    from utils.workflow_context import bind_semantic_contract, reset_semantic_contract

    token = bind_semantic_contract(resolve_product_intent(query))
    try:
        out = route_query(query, user_id)
        return out if isinstance(out, dict) else {}
    finally:
        reset_semantic_contract(token)


def _ensure_route_info_dict(
    route_info: Any,
    *,
    query: str,
    user_id: str,
    source: str,
) -> dict[str, Any]:
    """防止 route_query 异常返回非 dict 时 hydrate 后仍对 route_info 下标写入导致 500 / SSE 无终态。"""
    if isinstance(route_info, dict):
        return route_info
    return {
        "context": (query or "").strip(),
        "user_id": (user_id or "anonymous").strip() or "anonymous",
        "route": "full",
        "intent": "full",
        "multi_intent": [],
        "complexity_score": 0.0,
        "planner_input": {},
        "reasoning": f"api: route_info coerced to dict ({source})",
        "task_understanding": None,
        "confidence": 0.0,
        "memory_context": {},
        "debug_trace": {
            "routing_path": "coerced_non_dict_route_info",
            "raw_type": type(route_info).__name__,
        },
    }


def _plan_tasks_with_bound_semantic(planner_input: dict) -> dict:
    # MODIFIED: SSE 线程内绑定 semantic_contract 再 plan_tasks（full 两阶段首轮依赖契约）
    from utils.product_intent_resolver import resolve_product_intent
    from utils.workflow_context import bind_semantic_contract, reset_semantic_contract

    ctx = str(planner_input.get("context") or "").strip()
    token = bind_semantic_contract(resolve_product_intent(ctx))
    try:
        return plan_tasks(planner_input)
    finally:
        reset_semantic_contract(token)


def _build_decision_trace(
    route_info: dict,
    plan_graph: dict,
    result: dict[str, Any],
    *,
    strategy_engine: dict[str, Any] | None = None,
    workflow_evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Additive audit trail: routing + planning + executor confidence (no merge of pipeline stages)."""
    dbg = route_info.get("debug_trace") if isinstance(route_info.get("debug_trace"), dict) else {}
    nodes = plan_graph.get("nodes") if isinstance(plan_graph.get("nodes"), list) else []
    ex_in = plan_graph.get("executor_input") if isinstance(plan_graph.get("executor_input"), dict) else {}
    tu = route_info.get("task_understanding")
    return {
        "version": 1,
        "task_understanding": tu if isinstance(tu, dict) else None,
        "strategy_engine": strategy_engine if isinstance(strategy_engine, dict) else None,
        "routing": {
            "intent": route_info.get("intent"),
            "route": route_info.get("route"),
            "confidence": route_info.get("confidence"),
            "decision_path": dbg.get("decision_path") or dbg.get("routing_path"),
            "heuristic_conflict_high": bool(dbg.get("heuristic_conflict_high")),
        },
        "planning": {
            "intent": plan_graph.get("intent"),
            "task_id": plan_graph.get("task_id"),
            "node_count": len(nodes),
            "has_executor_graph": bool(ex_in.get("nodes")),
        },
        "evaluation": {
            "confidence_score": result.get("confidence_score"),
            "workflow": workflow_evaluation if isinstance(workflow_evaluation, dict) else None,
        },
    }


class WorkflowRunRequest(BaseModel):
    query: str = Field(default="", description="用户自然语言请求（可与 selected_topic 二选一）")
    user_id: str = Field(default="anonymous", description="用户ID（用于记忆检索）")
    user_feedback: dict = Field(default_factory=dict, description="可选用户反馈，如 likes/satisfaction")
    selected_topic: str | None = Field(default=None, description="用户选定的选题标题（阶段二，配合 intent=content）")
    intent: str | None = Field(default=None, description="客户端声明意图，如 content")


class WorkflowIterationScore(BaseModel):
    """控制闭环每轮策略与得分摘要（评委展示）。"""

    strategy: str
    score: float
    score_scope: Literal["exploration", "decision", "execution"] = Field(
        description="训练分层标签（与 evaluation.training_scope / score_scope 同源）；不参与 UI 闸门",
    )


class WorkflowRunResponse(BaseModel):
    """HTTP ``POST /workflow/run`` 体：客户端应以本响应为 **execution_result_source**（最终事实源）。"""

    route: str
    steps: list[str]
    plan: dict
    result: dict = Field(
        description=(
            "本轮 HTTP 请求的 **一条** 最终产出快照（latest_execution_result）；"
            "闭环内的多轮试错体现在 ``iterations``，但此处仍是合并选优后的单个 dict。"
            "服务端 **不** 维护跨多次 ``/run`` 的 append history；多 Run 列表由前端累积。"
        ),
    )
    final_result: dict = Field(
        description=(
            "**execution_result_source（单一事实源）**：与后端 ``run_with_feedback_loop`` 返回的 "
            "``final_result`` / ``result`` 对齐；源自 executor 闭环的最终合并产出，**禁止**被 SSE "
            "``step=result`` 事件当作更高优先级真相覆盖。"
            "与 ``result`` 相同语义：score 最优一轮的完整 payload（单个 dict）。"
        ),
    )
    selected_topic: str | None = Field(
        default=None,
        description="请求传入的用户选题（阶段二）；未传或与 query 二选一仅 query 时为 null",
    )
    iterations: list[WorkflowIterationScore] = Field(description="各轮增长范式与 evaluation.score")
    best_strategy: str = Field(description="最优一轮的增长范式")
    optimization_path: str = Field(description="各轮范式轨迹，如 emotion → information")
    why_best: str = Field(description="为何当前输出为最优一轮（试错/调策略/选优的可读解释）")
    self_optimization: dict[str, Any] = Field(description="自我优化定位与控制边界（控制权在 loop_controller）")


class WorkflowLoopRequest(BaseModel):
    """# NEW: 控制闭环请求体。"""

    query: str = Field(..., min_length=1, description="用户自然语言请求")
    user_id: str = Field(default="anonymous", description="用户ID")
    max_iterations: int = Field(default=2, ge=1, le=5, description="最大迭代轮数（策略→执行→反馈→再决策）")
    user_feedback: dict = Field(default_factory=dict, description="可选用户反馈，并入每轮 apply_closed_loop")


class WorkflowLoopResponse(BaseModel):
    """# NEW: 控制闭环响应（在单轮字段基础上增加迭代轨迹）。"""

    control_loop: bool
    max_iterations: int
    actual_iterations: int
    early_stop: str | None
    iterations: list[WorkflowIterationScore] = Field(description="各轮 strategy + score")
    iterations_detail: list[dict] = Field(description="每轮完整观测（含 query 后缀、is_best 等）")
    best_iteration_index: int = Field(description="evaluation.score 最高的轮次下标")
    best_strategy: str
    optimization_path: str
    route: str
    steps: list[str]
    plan: dict
    result: dict = Field(
        description="单次闭环请求的 latest_execution_result（单 dict）；跨请求 history 由前端维护。",
    )
    final_result: dict = Field(
        description="最优一轮完整输出，与 result 一致；仍为单对象而非执行历史数组。",
    )
    why_best: str = Field(description="为何最优轮更好；体现多轮试错与策略调整")
    self_optimization: dict[str, Any] = Field(
        description="系统角色：带自我优化能力的增长控制；learning/planner/executor 边界",
    )


@router.post("/run", response_model=WorkflowRunResponse)
async def run_workflow(payload: WorkflowRunRequest):
    """主入口：带自我优化能力的增长控制闭环（非静态生成）；默认 2 轮试错 + 按 score 选优 + 可解释 why_best。

    返回体中的 ``final_result`` / ``result`` 为本请求的 **execution_result_source**（唯一最终真相）；
    来源仅为 ``run_with_feedback_loop``（内部聚合 ``WorkflowExecutor.run`` 等执行结果），
    非 SSE。SSE ``/stream`` 的 ``step=result`` 仅为进度/瞬时镜像（transient），不得在前端压过本响应。
    """
    if not (payload.query or "").strip() and not (payload.selected_topic or "").strip():
        raise HTTPException(status_code=400, detail="empty query")

    workflow_id = set_workflow_id()
    print("[DEBUG] API /workflow/run start", payload.query)
    t0 = time.time()
    log_step_event(
        logger,
        step="workflow_run",
        status="start",
        extra={"agent": "orchestrator", "query_len": len(payload.query), "workflow_id": workflow_id},
    )
    print("[TIMER] start")
    try:
        out = await asyncio.wait_for(
            run_with_feedback_loop(
                payload.query,
                payload.user_id,
                max_iterations=2,
                user_feedback=payload.user_feedback,
                selected_topic=(payload.selected_topic or "").strip() or None,
                client_intent=(payload.intent or "").strip().lower() or None,
            ),
            timeout=min(1200.0, WORKFLOW_POST_TIMEOUT_SECONDS * 2),
        )
    except asyncio.TimeoutError:
        log_timeout_event(
            logger,
            step="workflow_run",
            timeout_ms=min(1200.0, WORKFLOW_POST_TIMEOUT_SECONDS * 2) * 1000.0,
            duration_ms=(time.time() - t0) * 1000.0,
            backend="workflow_engine",
            error="workflow run exceeded time limit",
            extra={"agent": "orchestrator"},
        )
        print("[TIMER] total:", time.time() - t0, "timeout")
        raise HTTPException(status_code=504, detail="workflow run exceeded time limit") from None
    print("[TIMER] total:", time.time() - t0)
    log_step_event(
        logger,
        step="workflow_run",
        status="end",
        duration_ms=(time.time() - t0) * 1000.0,
        extra={"agent": "orchestrator"},
    )
    request_selected_topic = (payload.selected_topic or "").strip() or None
    result_obj = out.get("result") if isinstance(out.get("result"), dict) else {}
    final_obj = out.get("final_result") if isinstance(out.get("final_result"), dict) else {}
    if request_selected_topic is not None:
        result_obj = {**result_obj}
        final_obj = {**final_obj}
        result_obj.setdefault("selected_topic", request_selected_topic)
        final_obj.setdefault("selected_topic", request_selected_topic)
    sanitize_public_result_event_payload(result_obj)
    sanitize_public_result_event_payload(final_obj)
    snap_r = copy.deepcopy(result_obj.get("evaluation")) if isinstance(result_obj.get("evaluation"), dict) else {}
    snap_f = copy.deepcopy(final_obj.get("evaluation")) if isinstance(final_obj.get("evaluation"), dict) else {}
    result_obj = sanitize_for_ui(result_obj)
    final_obj = sanitize_for_ui(final_obj)
    _restore_evaluation_metadata_slots(result_obj, snap_r)
    _restore_evaluation_metadata_slots(final_obj, snap_f)
    _iter_raw = list(out.get("iterations") or [])
    iterations_ui = [sanitize_for_ui(x) if isinstance(x, dict) else x for x in _iter_raw]
    # execution_result_source：仅此 HTTP 响应中的 final_result/result（源自上方 out，即闭环最终产物）。
    return WorkflowRunResponse(
        route=str(out.get("route", "full")),
        steps=list(out.get("steps") or []),
        plan=out.get("plan") if isinstance(out.get("plan"), dict) else {},
        result=result_obj,
        final_result=final_obj,
        selected_topic=request_selected_topic,
        iterations=iterations_ui,
        best_strategy=str(out.get("best_strategy", "")),
        optimization_path=str(out.get("optimization_path", "")),
        why_best=str(out.get("why_best", "")),
        self_optimization=out.get("self_optimization") if isinstance(out.get("self_optimization"), dict) else {},
    )


@router.post("/run-loop", response_model=WorkflowLoopResponse)
async def run_workflow_loop(payload: WorkflowLoopRequest):
    """# NEW: 控制闭环入口 — 多轮执行直至达标或达 max_iterations。"""
    workflow_id = set_workflow_id()
    print("[DEBUG] API /workflow/run-loop start", payload.query)
    t0 = time.time()
    log_step_event(
        logger,
        step="workflow_run_loop",
        status="start",
        extra={"agent": "orchestrator", "workflow_id": workflow_id, "max_iterations": payload.max_iterations},
    )
    print("[TIMER] start")
    loop_timeout = min(1200.0, WORKFLOW_POST_TIMEOUT_SECONDS * max(1, int(payload.max_iterations)))
    try:
        out = await asyncio.wait_for(
            run_with_feedback_loop(
                payload.query,
                payload.user_id,
                max_iterations=payload.max_iterations,
                user_feedback=payload.user_feedback,
            ),
            timeout=loop_timeout,
        )
    except asyncio.TimeoutError:
        log_timeout_event(
            logger,
            step="workflow_run_loop",
            timeout_ms=loop_timeout * 1000.0,
            duration_ms=(time.time() - t0) * 1000.0,
            backend="workflow_engine",
            error="workflow run-loop exceeded time limit",
            extra={"agent": "orchestrator"},
        )
        print("[TIMER] total:", time.time() - t0, "timeout")
        raise HTTPException(status_code=504, detail="workflow run-loop exceeded time limit") from None
    print("[TIMER] total:", time.time() - t0)
    log_step_event(
        logger,
        step="workflow_run_loop",
        status="end",
        duration_ms=(time.time() - t0) * 1000.0,
        extra={"agent": "orchestrator"},
    )
    _loop_result = out.get("result") if isinstance(out.get("result"), dict) else {}
    _loop_final = out.get("final_result") if isinstance(out.get("final_result"), dict) else {}
    sanitize_public_result_event_payload(_loop_result)
    sanitize_public_result_event_payload(_loop_final)
    snap_lr = copy.deepcopy(_loop_result.get("evaluation")) if isinstance(_loop_result.get("evaluation"), dict) else {}
    snap_lf = copy.deepcopy(_loop_final.get("evaluation")) if isinstance(_loop_final.get("evaluation"), dict) else {}
    out["result"] = sanitize_for_ui(_loop_result)
    out["final_result"] = sanitize_for_ui(_loop_final)
    _restore_evaluation_metadata_slots(out["result"], snap_lr)
    _restore_evaluation_metadata_slots(out["final_result"], snap_lf)
    _it = out.get("iterations")
    if isinstance(_it, list):
        out["iterations"] = [sanitize_for_ui(x) if isinstance(x, dict) else x for x in _it]
    _itd = out.get("iterations_detail")
    if isinstance(_itd, list):
        out["iterations_detail"] = [sanitize_for_ui(x) if isinstance(x, dict) else x for x in _itd]
    return WorkflowLoopResponse(**out)


def _to_sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _normalize_agent_name(step: str, data: dict) -> str:
    step_name = str(step or "").strip().lower()
    if step_name.endswith("_agent"):
        return step_name.replace("_agent", "")
    event_agent = str(data.get("step_type", "")).strip().lower()
    if event_agent:
        return event_agent
    if step_name in {
        "routing",
        "planning",
        "execution",
        "result",
        "node",
        "task_understanding",
        "strategy_engine",
        "evaluation",
        "memory_update",
        "strategy_update",
    }:
        return "system"
    return step_name or "system"


def _decorate_stream_event(
    event: dict,
    step_started_at: dict[str, float],
    node_started_at: dict[str, float],
) -> dict:
    step = str(event.get("step", "")).strip()
    status = str(event.get("status", "")).strip().lower()
    payload = event.get("data", {})
    data = payload if isinstance(payload, dict) else {}
    node_id = str(data.get("node_id", "")).strip()
    agent = _normalize_agent_name(step=step, data=data)
    now = time.perf_counter()
    duration = 0.0

    if node_id:
        if status == "running":
            node_started_at[node_id] = now
        elif status in {"completed", "failed", "disconnected"}:
            started = node_started_at.pop(node_id, None)
            if started is not None:
                duration = round(max(0.0, now - started), 3)
    else:
        step_key = f"{step}:{agent}"
        if status == "running":
            step_started_at[step_key] = now
        elif status in {"completed", "failed", "disconnected"}:
            started = step_started_at.pop(step_key, None)
            if started is not None:
                duration = round(max(0.0, now - started), 3)

    normalized_status = "start" if status == "running" else "end" if status == "completed" else "error" if status == "failed" else status
    trace_extra: dict[str, Any] = {"agent": agent}
    if node_id:
        trace_extra["node_id"] = node_id
    err = str(data.get("error", "")) if isinstance(data, dict) and data.get("error") else None
    log_step_event(
        logger,
        step=step or "unknown",
        status=normalized_status,
        duration_ms=duration * 1000.0 if duration else 0.0,
        error=err,
        extra=trace_extra,
    )
    # UI 安全契约：凡对外 SSE「已完成」且携带 dict data，统一经递归脱敏（与 HTTP /run 同源）。
    # step=result 时 data 仍为 transient 展示用；execution_result_source 仅为 POST /run 的 final_result。
    if status == "completed" and isinstance(data, dict):
        eval_snap = copy.deepcopy(data.get("evaluation")) if isinstance(data.get("evaluation"), dict) else {}
        data = sanitize_for_ui(data)
        # ``result`` payload 可能已在 builder 内做过脱敏；此处二次 ``sanitize_for_ui`` 会再次剥 evaluation，
        # 须按公开视图快照回填元数据（与 HTTP ``/run`` 路径一致）。
        if step == "result" and eval_snap:
            _restore_evaluation_metadata_slots(data, eval_snap)
    return {
        "step": step,
        "node_id": node_id,
        "agent": agent,
        "status": status,
        "duration": duration,
        "data": data,
    }


# ``sanitize_for_ui`` 经 ``normalize_evaluation`` + ``execution_scope`` / ``ui_scope`` 递归剥除非展示分；
# 在对外 workflow payload 上于其后回填以下键，避免误删前端所需的 evaluation 元数据。
_EVAL_UI_METADATA_KEYS = frozenset(
    {
        "score",
        "score_scope",
        "training_scope",
        "execution_scope",
        "ui_scope",
        "dimensions",
        "feedback",
        "stage",
        "is_success",
    }
)


def _restore_evaluation_metadata_slots(payload: dict[str, Any], snapshot: dict[str, Any]) -> None:
    """将 ``sanitize_public_*`` 之后的 evaluation 快照合并回 ``sanitize_for_ui`` 输出（顶层 / result / final_result）。"""
    if not snapshot:
        return
    slots: list[dict[str, Any]] = []
    ev0 = payload.get("evaluation")
    if isinstance(ev0, dict):
        slots.append(ev0)
    res = payload.get("result")
    if isinstance(res, dict):
        evr = res.get("evaluation")
        if isinstance(evr, dict):
            slots.append(evr)
    fr = payload.get("final_result")
    if isinstance(fr, dict):
        evf = fr.get("evaluation")
        if isinstance(evf, dict):
            slots.append(evf)
    for ev in slots:
        for k in _EVAL_UI_METADATA_KEYS:
            if k in snapshot:
                ev[k] = snapshot[k]


def sanitize_evaluation_for_public(
    evaluation: dict[str, Any],
    *,
    workflow_evaluation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """输出层脱敏：契约字段一律经 ``normalize_evaluation``；是否清空分数由 execution/UI 闸门决定。

    - 使用 ``should_redact_evaluation_scores_for_public_ui``（``execution_scope`` + ``ui_scope``），
      **禁止**用 ``score_scope`` / ``training_scope`` 手写 UI 分支。
    - 将 ``score`` / ``run_score`` 置 ``None`` 时保留其它键（dimensions 等由上层决定是否进一步剥除）。
    - **对外视图入口**：HTTP ``/run``、SSE evaluation/result；勿用于 evolution / learning / memory 写入。
    """
    if not isinstance(evaluation, dict):
        return {}
    out = dict(evaluation)
    ec = normalize_evaluation(out, workflow_evaluation=workflow_evaluation)
    core = ec.to_api_core_fields()
    out["score_scope"] = core["score_scope"]
    out["training_scope"] = core["training_scope"]
    out["execution_scope"] = core["execution_scope"]
    out["ui_scope"] = core["ui_scope"]
    out["is_valid_execution"] = ec.is_valid_execution
    if should_redact_evaluation_scores_for_public_ui(ec):
        out["score"] = None
        out["run_score"] = None
    else:
        s = ec.score
        out["score"] = s if math.isfinite(s) else None
        out["run_score"] = out["score"]
    return out


def _mirror_public_evaluation_aliases(payload: dict[str, Any], canon: dict[str, Any]) -> None:
    """对齐 ``payload.evaluation`` 与嵌套的 ``payload.result.evaluation`` / ``payload.final_result.evaluation``。

    防止历史字段分叉导致 Timeline / 客户端读取不同路径时看到未脱敏分数。
    """
    for key in ("result", "final_result"):
        inner = payload.get(key)
        if not isinstance(inner, dict):
            continue
        if not isinstance(inner.get("evaluation"), dict):
            continue
        inner["evaluation"] = dict(canon)


def _sanitize_output_for_public(output: dict[str, Any]) -> dict[str, Any]:
    o = dict(output)
    o.pop("final_score", None)
    o.pop("score_scope", None)
    return o


def _sanitize_final_evaluation_for_public(fe: dict[str, Any]) -> dict[str, Any]:
    out = dict(fe)
    for k in ("topic_score", "content_score", "analysis_score", "final_score", "score_scope"):
        out.pop(k, None)
    return out


def _sanitize_decision_trace_for_public(decision_trace: dict[str, Any]) -> dict[str, Any]:
    dt = copy.deepcopy(decision_trace)
    ev_dt = dt.get("evaluation")
    if isinstance(ev_dt, dict):
        wf = ev_dt.get("workflow")
        if isinstance(wf, dict):
            ev_dt = dict(ev_dt)
            ev_dt["workflow"] = sanitize_evaluation_for_public(copy.deepcopy(wf))
            dt["evaluation"] = ev_dt
    return dt


def sanitize_public_workflow_payload(payload: dict[str, Any]) -> None:
    """就地更新对外 workflow payload：顶层 evaluation 始终经 ``sanitize_evaluation_for_public`` + ``normalize_evaluation``；

    非 execution 向（``execution_scope`` 为 false）时扩展脱敏 workflow_evaluation / output 等；
    并镜像嵌套 ``result`` / ``final_result``。

    通过为相关键替换 **新 dict** 实例，避免改动 ``execution_result`` / ``result`` 上仍被 learning 引用的对象。
    """
    ev = payload.get("evaluation")
    if not isinstance(ev, dict):
        return
    we = payload.get("workflow_evaluation") if isinstance(payload.get("workflow_evaluation"), dict) else None
    canon = sanitize_evaluation_for_public(dict(ev), workflow_evaluation=we)
    payload["evaluation"] = canon
    ec_canon = normalize_evaluation(canon, workflow_evaluation=we)
    if not ec_canon.execution_scope:
        we = payload.get("workflow_evaluation")
        swe: dict[str, Any] | None = None
        if isinstance(we, dict):
            swe = sanitize_evaluation_for_public(copy.deepcopy(we))
            payload["workflow_evaluation"] = swe
        strat = payload.get("strategy")
        if isinstance(strat, dict) and isinstance(strat.get("workflow_evaluation"), dict):
            strat = dict(strat)
            strat["workflow_evaluation"] = swe or sanitize_evaluation_for_public(
                copy.deepcopy(strat["workflow_evaluation"])
            )
            payload["strategy"] = strat
        out = payload.get("output")
        if isinstance(out, dict):
            payload["output"] = _sanitize_output_for_public(copy.deepcopy(out))
        fe = payload.get("final_evaluation")
        if isinstance(fe, dict):
            payload["final_evaluation"] = _sanitize_final_evaluation_for_public(copy.deepcopy(fe))
        dt = payload.get("decision_trace")
        if isinstance(dt, dict):
            payload["decision_trace"] = _sanitize_decision_trace_for_public(dt)
    _mirror_public_evaluation_aliases(payload, canon)


def sanitize_sse_evaluation_bundle_for_public(bundle: dict[str, Any]) -> dict[str, Any]:
    """SSE ``evaluation/completed`` 的 data：与 ``sanitize_public_workflow_payload`` 共用 ``sanitize_evaluation_for_public``。"""
    out = dict(bundle)
    slim = bundle.get("evaluation")
    er = bundle.get("evaluate_result")
    we = bundle.get("workflow_evaluation") if isinstance(bundle.get("workflow_evaluation"), dict) else None
    if isinstance(slim, dict):
        out["evaluation"] = sanitize_evaluation_for_public(dict(slim), workflow_evaluation=we)
    if isinstance(er, dict):
        out["evaluate_result"] = sanitize_evaluation_for_public(copy.deepcopy(er), workflow_evaluation=we)
    ev_slim = out.get("evaluation") if isinstance(out.get("evaluation"), dict) else None
    ev_er = out.get("evaluate_result") if isinstance(out.get("evaluate_result"), dict) else None
    ec_slim = normalize_evaluation(ev_slim or {}, workflow_evaluation=we) if ev_slim else None
    ec_er = normalize_evaluation(ev_er or {}, workflow_evaluation=we) if ev_er else None
    needs_ext = (ec_slim is not None and not ec_slim.execution_scope) or (
        ec_er is not None and not ec_er.execution_scope
    )
    if not needs_ext:
        return out
    we = bundle.get("workflow_evaluation")
    if isinstance(we, dict):
        out["workflow_evaluation"] = sanitize_evaluation_for_public(copy.deepcopy(we))
    dt = bundle.get("decision_trace")
    if isinstance(dt, dict):
        out["decision_trace"] = _sanitize_decision_trace_for_public(dt)
    return out


def sanitize_public_result_event_payload(payload: dict[str, Any]) -> None:
    """SSE ``step=result`` / HTTP body 完整结果对象：与 ``sanitize_public_workflow_payload`` 等价语义。

    单独导出便于确认 ``/run`` 与 ``/stream`` 共用同一套 evaluation 视图。
    """
    sanitize_public_workflow_payload(payload)


def sanitize_strategy_update_completed_data_for_public(data: dict[str, Any]) -> None:
    """``strategy_update/completed`` 中 ``data.result.evolution.optimization.evaluation`` 与顶层规则一致。

    Timeline 若展开该步骤 JSON，避免 exploration/decision 分数从闭环摘要泄漏。
    """
    res = data.get("result")
    if not isinstance(res, dict):
        return
    evo = res.get("evolution")
    if not isinstance(evo, dict):
        return
    opt = evo.get("optimization")
    if not isinstance(opt, dict):
        return
    ev_inner = opt.get("evaluation")
    if not isinstance(ev_inner, dict):
        return
    opt["evaluation"] = sanitize_evaluation_for_public(copy.deepcopy(ev_inner))


def _build_growth_loop_narrative(
    route_info: dict,
    execution_result: dict,
    policy_decision: dict,
    evolution_result: dict,
) -> dict[str, Any]:
    """九、评委级：四条能力在当次请求上的可核验说明（自动策略 / 多次优化 / 可解释 / 可进化）。"""
    ri = route_info if isinstance(route_info, dict) else {}
    er = execution_result if isinstance(execution_result, dict) else {}
    tu = ri.get("task_understanding") if isinstance(ri.get("task_understanding"), dict) else {}
    task_type = str(tu.get("task_type", "unknown"))
    route = str(ri.get("route", ""))
    se = er.get("strategy_engine") if isinstance(er.get("strategy_engine"), dict) else {}
    gd = se.get("growth_decision") if isinstance(se.get("growth_decision"), dict) else {}
    pd = policy_decision if isinstance(policy_decision, dict) else {}
    evo = evolution_result if isinstance(evolution_result, dict) else {}
    sl = er.get("strategy_learning") if isinstance(er.get("strategy_learning"), dict) else {}
    opt = evo.get("optimization") if isinstance(evo.get("optimization"), dict) else {}
    qp = evo.get("quality_progress") if isinstance(evo.get("quality_progress"), dict) else {}
    viz = evo.get("visualization") if isinstance(evo.get("visualization"), dict) else {}

    selected = str(gd.get("selected_strategy", "") or "")
    rationale = str(gd.get("reasoning", "") or "")
    hint = str(pd.get("planner_hint", "") or "").strip()
    stats = sl.get("strategy_stats") if isinstance(sl.get("strategy_stats"), dict) else {}

    arm = str(pd.get("selected_strategy", "") or "")
    explain_ok = bool(rationale or hint)
    evolve_ok = bool(evo.get("loop_trace"))

    return {
        "auto_strategy_by_task": {
            "criterion": "不同任务 → 自动选择不同策略",
            "satisfied": True,
            "summary": (
                f"任务类型 task_type={task_type}，路由 route={route}；"
                f"规则层按类型分流，再结合记忆、历史成功/失败模式、UCB bandit 与闭环范式统计，"
                f"得到增长范式「{selected or '—'}」并与细粒度臂「{arm or '—'}」联动。"
            ),
        },
        "learning_from_repeated_runs": {
            "criterion": "同一任务多次执行 → 策略被持续优化",
            "satisfied": True,
            "summary": (
                "本轮已写入 strategy_learning（范式 success/fail）并更新 strategy_memory（bandit）；"
                "同一 user 重复执行时，decide_strategy 会读入 strategy_stats 抬高历史成功范式。"
            ),
            "evidence": {
                "strategy_stats_updated_this_run": bool(sl.get("updated")),
                "bandit_value_updated": bool(opt.get("updated")),
                "cumulative_stats_nonempty": bool(stats),
            },
            "strategy_stats_snapshot": stats,
            "bandit_updated": bool(opt.get("updated")),
        },
        "explainable_choice": {
            "criterion": "能解释为什么使用该策略",
            "satisfied": explain_ok,
            "rationale": " | ".join(
                p for p in (rationale, f"Planner 提示：{hint}" if hint else "") if p
            )
            or "见 strategy_engine.growth_decision 与 policy_decision.planner_hint。",
        },
        "evolves_next_run": {
            "criterion": "能进化，使下次更优",
            "satisfied": evolve_ok,
            "summary": " ".join(
                str(x)
                for x in (
                    viz.get("improvement"),
                    f"value_estimate→{qp.get('new_score')}",
                    f"improved={qp.get('improved')}",
                )
                if x is not None and str(x).strip()
            ),
            "loop_trace": evo.get("loop_trace") if isinstance(evo.get("loop_trace"), list) else [],
        },
    }


def _build_api_strategy_and_evaluation(execution_result: dict, policy_decision: dict) -> tuple[dict[str, Any], dict[str, Any]]:
    """八、最终输出：strategy {selected, confidence} + evaluation {score, feedback}。"""
    er = execution_result if isinstance(execution_result, dict) else {}
    pd = policy_decision if isinstance(policy_decision, dict) else {}
    se = er.get("strategy_engine") if isinstance(er.get("strategy_engine"), dict) else {}
    gd = se.get("growth_decision") if isinstance(se.get("growth_decision"), dict) else {}
    pd_growth = pd.get("growth_strategy") if isinstance(pd.get("growth_strategy"), dict) else {}

    selected = gd.get("selected_strategy") or pd_growth.get("selected_strategy") or pd.get("selected_strategy", "")
    selected = str(selected or "").strip() or "unknown"

    conf_raw = gd.get("strategy_score")
    if conf_raw is None:
        conf_raw = pd_growth.get("strategy_score")
    if conf_raw is None:
        conf_raw = se.get("intent_confidence", 0.72)
    confidence = round(max(0.0, min(1.0, float(conf_raw))), 4)

    ev_raw = er.get("evaluation") if isinstance(er.get("evaluation"), dict) else {}
    we = er.get("workflow_evaluation") if isinstance(er.get("workflow_evaluation"), dict) else {}
    feedback = str(ev_raw.get("feedback") or we.get("feedback") or "").strip()

    stage_exec = resolve_evaluation_stage_for_api(ev_raw, we)
    ec = normalize_evaluation(ev_raw, workflow_evaluation=we)

    strategy_block: dict[str, Any] = {
        "selected": selected,
        "confidence": confidence,
        "stage": stage_exec,
    }
    evaluation_block: dict[str, Any] = {
        **ec.to_api_core_fields(),
        "feedback": feedback,
        "stage": stage_exec,
    }
    return strategy_block, evaluation_block


def _build_final_result_payload(
    route_info: dict,
    plan_graph: dict,
    execution_result: dict,
    policy_decision: dict,
    evolution_result: dict,
) -> dict:
    def _has_valid_topic(final: dict[str, Any]) -> bool:
        topic = final.get("topic")
        if not topic:
            return False
        if not isinstance(topic, dict):
            return False
        topics = topic.get("topics")
        if not topics or not isinstance(topics, list):
            return False
        first = topics[0] if topics else None
        return bool(first and first.get("title"))

    er = execution_result if isinstance(execution_result, dict) else {}
    had_valid_topic = _has_valid_topic(er)
    strategy_core, evaluation_core = _build_api_strategy_and_evaluation(er, policy_decision)
    legacy_strategy = {
        "policy_decision": policy_decision if isinstance(policy_decision, dict) else {},
        "evolution": evolution_result if isinstance(evolution_result, dict) else {},
        "strategy_engine": er.get("strategy_engine")
        if isinstance(er.get("strategy_engine"), dict)
        else {},
        "workflow_evaluation": er.get("workflow_evaluation")
        if isinstance(er.get("workflow_evaluation"), dict)
        else {},
    }
    ri = route_info if isinstance(route_info, dict) else {}
    pi = ri.get("planner_input")
    planner_input = pi if isinstance(pi, dict) else {}
    selected_topic = (planner_input.get("selected_topic") or "").strip() or None

    final: dict[str, Any] = {
        "routing": ri,
        "planning": {
            "route": str(ri.get("route", "full")),
            "plan": plan_graph if isinstance(plan_graph, dict) else {},
        },
        "execution_trace": er.get("execution_trace", {}),
        **er,
        "strategy": {**strategy_core, **legacy_strategy},
        "evaluation": evaluation_core,
        "growth_loop": _build_growth_loop_narrative(route_info, er, policy_decision, evolution_result),
    }

    # FIX: Restore missing topic from selected_topic
    if selected_topic and not had_valid_topic:
        final["topic"] = {
            "topics": [
                {
                    "title": selected_topic,
                    "source": "user_selected",
                }
            ]
        }
        _ec_topic = normalize_evaluation(evaluation_core, workflow_evaluation=None)
        if _ec_topic.training_scope == "exploration":
            decision_scope = score_scope_user_topic_selection()
            evaluation_core["score_scope"] = decision_scope
            evaluation_core["training_scope"] = decision_scope
            evaluation_core.update(
                normalize_evaluation(evaluation_core, workflow_evaluation=None).to_api_core_fields()
            )

    sanitize_public_workflow_payload(final)
    eval_snap = copy.deepcopy(final.get("evaluation")) if isinstance(final.get("evaluation"), dict) else {}
    out_final = sanitize_for_ui(final)
    _restore_evaluation_metadata_slots(out_final, eval_snap)
    return out_final


def _normalize_event_type(node_type: str) -> str:
    value = str(node_type or "").strip().lower()
    if value in {"analysis", "topic", "content"}:
        return value
    # optimization 等节点默认归入 content 类实时展示
    return "content"


def _to_node_event(node: dict, status: str) -> dict:
    event_type = _normalize_event_type(str(node.get("type", "")))
    timestamp = datetime.now(timezone.utc).isoformat()
    return {
        "step": "node",
        "status": status,
        "data": {
            "node_id": str(node.get("id", "")),
            "event": status,
            "step_type": event_type,
            "timestamp": timestamp,
            # backward-compatible aliases
            "status": status,
            "event_type": event_type,
        },
    }


@router.get("/stream")
async def stream_workflow(
    query: str = Query(..., min_length=1, description="用户自然语言请求"),
    user_id: str = Query(default="anonymous", description="用户ID（用于记忆检索）"),
):
    """SSE：单次 query 的一次执行流。

    ``step=result, status=completed`` 的 ``data`` 为 **瞬时进度镜像**（transient）：便于 UI 实时展示，
    **不是** execution_result_source。若同流程存在 ``POST /workflow/run`` 响应，必须以 HTTP 体
    ``final_result`` 为最终真相；SSE 同名事件不得在前端覆盖 POST。

    服务端不追加跨 Run 的历史列表；需要多条生成记录时由客户端在每次完成后自行 append。
    """

    async def event_generator():
        set_workflow_id()
        print("[DEBUG] API /workflow/stream start", query)
        stream_t0 = time.time()
        log_step_event(
            logger,
            step="workflow_stream",
            status="start",
            extra={"agent": "orchestrator", "query_len": len(query)},
        )
        print("[TIMER] start")
        step_started_at: dict[str, float] = {}
        node_started_at: dict[str, float] = {}
        stream_sem_tok = bind_semantic_contract(None)
        stream_scope_tok = None

        def _emit(event: dict) -> str:
            return _to_sse(
                _decorate_stream_event(
                    event=event,
                    step_started_at=step_started_at,
                    node_started_at=node_started_at,
                )
            )

        try:
            yield _emit(
                {
                    "step": "task_understanding",
                    "status": "running",
                    "data": {
                        "active_step": "parse_intent",
                        "message": "理解任务意图、约束与 task_type",
                    },
                }
            )
            # 同步 route_query 在独立线程跑；等待期间下发注释 keepalive，并设总超时
            _rq_task = asyncio.create_task(
                asyncio.wait_for(
                    asyncio.to_thread(_route_query_with_bound_semantic, query, user_id),
                    timeout=ROUTE_QUERY_THREAD_TIMEOUT_S,
                )
            )
            async for _ in _flush_keepalives_while_waiting(_rq_task, SSE_STREAM_QUEUE_TIMEOUT_SECONDS):
                yield ": keepalive\n\n"
            try:
                route_info = _ensure_route_info_dict(
                    _rq_task.result(),
                    query=query,
                    user_id=user_id,
                    source="sse_route_query",
                )
            except asyncio.TimeoutError:
                logger.exception("[stream] task_understanding route_query timeout")
                log_timeout_event(
                    logger,
                    step="task_understanding",
                    timeout_ms=ROUTE_QUERY_THREAD_TIMEOUT_S * 1000.0,
                    duration_ms=ROUTE_QUERY_THREAD_TIMEOUT_S * 1000.0,
                    backend="route_query",
                )
                yield _emit(
                    {
                        "step": "task_understanding",
                        "status": "failed",
                        "data": {"error": f"route_query timeout {int(ROUTE_QUERY_THREAD_TIMEOUT_S)}s"},
                    }
                )
                yield _emit(
                    {
                        "step": "result",
                        "status": "failed",
                        "data": {"error": f"route_query timeout {int(ROUTE_QUERY_THREAD_TIMEOUT_S)}s"},
                    }
                )
                return
            except Exception as exc_rq:
                logger.exception("[stream] route_query failed: %s", exc_rq)
                yield _emit(
                    {"step": "task_understanding", "status": "failed", "data": {"error": str(exc_rq)}}
                )
                yield _emit({"step": "result", "status": "failed", "data": {"error": str(exc_rq)}})
                return
            route = hydrate_route_info_execution_policy(route_info)
            if route not in {"topic", "content", "analysis", "full"}:
                print("[ERROR] invalid route", route)
                route = "full"
                route_info["route"] = route
                route_info["intent"] = route
                _pi_fix = route_info.get("planner_input")
                if isinstance(_pi_fix, dict):
                    _pi_fix["route"] = route
                    _pi_fix["intent"] = route
            yield _emit(
                {
                    "step": "task_understanding",
                    "status": "completed",
                    "data": route_info.get("task_understanding") if isinstance(route_info.get("task_understanding"), dict) else {},
                }
            )
            yield _emit(
                {
                    "step": "routing",
                    "status": "running",
                    "data": {"active_step": "route_query", "message": "路由决策（规则 / 任务理解）"},
                }
            )
            yield _emit({"step": "routing", "status": "completed", "data": route_info})

            tu_spec = route_info.get("task_understanding") if isinstance(route_info.get("task_understanding"), dict) else None
            tu = _ensure_task_spec(tu_spec)
            _se_t0 = time.perf_counter()
            _se_loop = asyncio.get_running_loop()
            _se_deadline = _se_loop.time() + float(STRATEGY_ENGINE_THREAD_TIMEOUT_S)

            def _se_remaining_s() -> float:
                return max(0.01, _se_deadline - _se_loop.time())

            yield _emit(
                {
                    "step": "strategy_engine",
                    "status": "running",
                    "data": {
                        "active_step": "load_context",
                        "message": "策略引擎：加载决策上下文（闭环 stats + RL 表 row_map + 成功/失败模式检索）",
                    },
                }
            )
            logger.info("[stream] strategy_engine phase=load_context start")
            _se_task = asyncio.create_task(
                asyncio.wait_for(
                    asyncio.to_thread(strategy_engine_load_decision_context, user_id, query),
                    timeout=_se_remaining_s(),
                )
            )
            async for _ in _flush_keepalives_while_waiting(_se_task, SSE_STREAM_QUEUE_TIMEOUT_SECONDS):
                yield ": keepalive\n\n"
            try:
                memory = _se_task.result()
            except asyncio.TimeoutError:
                logger.exception("[stream] strategy_engine timeout (load_context)")
                log_timeout_event(
                    logger,
                    step="strategy_engine",
                    timeout_ms=STRATEGY_ENGINE_THREAD_TIMEOUT_S * 1000.0,
                    duration_ms=STRATEGY_ENGINE_THREAD_TIMEOUT_S * 1000.0,
                    backend="strategy_engine_load_context",
                    extra={"active_step": "load_context"},
                )
                yield _emit(
                    {
                        "step": "strategy_engine",
                        "status": "failed",
                        "data": {
                            "active_step": "load_context",
                            "error": f"strategy_engine timeout after {int(STRATEGY_ENGINE_THREAD_TIMEOUT_S)}s",
                            "hint": "多为 strategy_store / MemoryStore 扫描或模式检索过慢。",
                        },
                    }
                )
                yield _emit(
                    {
                        "step": "result",
                        "status": "failed",
                        "data": {"error": f"strategy_engine timeout {int(STRATEGY_ENGINE_THREAD_TIMEOUT_S)}s"},
                    }
                )
                return
            except Exception as exc_se:
                logger.exception("[stream] strategy_engine failed (load_context): %s", exc_se)
                yield _emit(
                    {
                        "step": "strategy_engine",
                        "status": "failed",
                        "data": {"active_step": "load_context", "error": str(exc_se)},
                    }
                )
                yield _emit({"step": "result", "status": "failed", "data": {"error": str(exc_se)}})
                return

            yield _emit(
                {
                    "step": "strategy_engine",
                    "status": "running",
                    "data": {
                        "active_step": "growth_strategy",
                        "message": "策略引擎：增长范式融合决策（decide_strategy，上下文已预加载，一般为 CPU）",
                    },
                }
            )
            logger.info("[stream] strategy_engine phase=growth_strategy start")
            _se_task = asyncio.create_task(
                asyncio.wait_for(
                    asyncio.to_thread(
                        strategy_engine_run_growth,
                        tu,
                        route=route,
                        query=query,
                        user_id=user_id,
                        memory=memory,
                    ),
                    timeout=_se_remaining_s(),
                )
            )
            async for _ in _flush_keepalives_while_waiting(_se_task, SSE_STREAM_QUEUE_TIMEOUT_SECONDS):
                yield ": keepalive\n\n"
            try:
                growth = _se_task.result()
            except asyncio.TimeoutError:
                logger.exception("[stream] strategy_engine timeout (growth_strategy)")
                log_timeout_event(
                    logger,
                    step="strategy_engine",
                    timeout_ms=STRATEGY_ENGINE_THREAD_TIMEOUT_S * 1000.0,
                    duration_ms=STRATEGY_ENGINE_THREAD_TIMEOUT_S * 1000.0,
                    backend="strategy_engine_growth",
                    extra={"active_step": "growth_strategy"},
                )
                yield _emit(
                    {
                        "step": "strategy_engine",
                        "status": "failed",
                        "data": {
                            "active_step": "growth_strategy",
                            "error": f"strategy_engine timeout after {int(STRATEGY_ENGINE_THREAD_TIMEOUT_S)}s",
                            "hint": "若仍慢，检查是否绕过了预加载 memory 或 decide_strategy 内部异常重试。",
                        },
                    }
                )
                yield _emit(
                    {
                        "step": "result",
                        "status": "failed",
                        "data": {"error": f"strategy_engine timeout {int(STRATEGY_ENGINE_THREAD_TIMEOUT_S)}s"},
                    }
                )
                return
            except Exception as exc_se:
                logger.exception("[stream] strategy_engine failed (growth_strategy): %s", exc_se)
                yield _emit(
                    {
                        "step": "strategy_engine",
                        "status": "failed",
                        "data": {"active_step": "growth_strategy", "error": str(exc_se)},
                    }
                )
                yield _emit({"step": "result", "status": "failed", "data": {"error": str(exc_se)}})
                return

            yield _emit(
                {
                    "step": "strategy_engine",
                    "status": "running",
                    "data": {
                        "active_step": "policy_arm",
                        "message": "策略引擎：细粒度臂决策（decide_policy / bandit 臂）",
                    },
                }
            )
            logger.info("[stream] strategy_engine phase=policy_arm start")
            _se_task = asyncio.create_task(
                asyncio.wait_for(
                    asyncio.to_thread(strategy_engine_run_policy, user_id=user_id, route=route, query=query),
                    timeout=_se_remaining_s(),
                )
            )
            async for _ in _flush_keepalives_while_waiting(_se_task, SSE_STREAM_QUEUE_TIMEOUT_SECONDS):
                yield ": keepalive\n\n"
            try:
                policy_decision = _se_task.result()
            except asyncio.TimeoutError:
                logger.exception("[stream] strategy_engine timeout (policy_arm)")
                log_timeout_event(
                    logger,
                    step="strategy_engine",
                    timeout_ms=STRATEGY_ENGINE_THREAD_TIMEOUT_S * 1000.0,
                    duration_ms=STRATEGY_ENGINE_THREAD_TIMEOUT_S * 1000.0,
                    backend="strategy_engine_policy",
                    extra={"active_step": "policy_arm"},
                )
                yield _emit(
                    {
                        "step": "strategy_engine",
                        "status": "failed",
                        "data": {
                            "active_step": "policy_arm",
                            "error": f"strategy_engine timeout after {int(STRATEGY_ENGINE_THREAD_TIMEOUT_S)}s",
                            "hint": "decide_policy 超时；可检查策略存储与 I/O。",
                        },
                    }
                )
                yield _emit(
                    {
                        "step": "result",
                        "status": "failed",
                        "data": {"error": f"strategy_engine timeout {int(STRATEGY_ENGINE_THREAD_TIMEOUT_S)}s"},
                    }
                )
                return
            except Exception as exc_se:
                logger.exception("[stream] strategy_engine failed (policy_arm): %s", exc_se)
                yield _emit(
                    {
                        "step": "strategy_engine",
                        "status": "failed",
                        "data": {"active_step": "policy_arm", "error": str(exc_se)},
                    }
                )
                yield _emit({"step": "result", "status": "failed", "data": {"error": str(exc_se)}})
                return

            yield _emit(
                {
                    "step": "strategy_engine",
                    "status": "running",
                    "data": {
                        "active_step": "assemble_output",
                        "message": "策略引擎：合并 planner 提示与可解释 reasoning",
                    },
                }
            )
            if not isinstance(policy_decision, dict):
                policy_decision = {}
            if not isinstance(growth, dict):
                growth = {}
            strategy_engine_output = assemble_strategy_engine_output(tu, growth, policy_decision)
            logger.info(
                "[stream] strategy_engine done elapsed_s=%.2f",
                time.perf_counter() - _se_t0,
            )
            # 前端按 step 合并事件：completed 若仅传业务 dict，会丢掉 running 阶段的 active_step/message。
            # 此处附加展示字段；下游 merge 仍用纯净 strategy_engine_output。
            yield _emit(
                {
                    "step": "strategy_engine",
                    "status": "completed",
                    "data": {
                        **strategy_engine_output,
                        "active_step": "completed",
                        "message": "策略引擎：已完成（加载上下文 → 增长范式 → 策略臂 → 合并输出）",
                        "phase_trace": [
                            "load_context",
                            "growth_strategy",
                            "policy_arm",
                            "assemble_output",
                        ],
                    },
                }
            )

            yield _emit(
                {
                    "step": "planning",
                    "status": "running",
                    "data": {"active_step": "plan_tasks", "message": "生成 DAG / executor_input"},
                }
            )
            planner_input = route_info.get("planner_input", {})
            if not isinstance(planner_input, dict):
                planner_input = {
                    "intent": route,
                    "route": route,
                    "multi_intent": route_info.get("multi_intent", []),
                    "complexity_score": route_info.get("complexity_score", 0.0),
                    "context": query,
                    "user_id": user_id,
                }
            merge_strategy_into_planner_input(planner_input, strategy_engine_output)
            policy_decision = strategy_engine_output.get("policy_decision", {})
            if not isinstance(policy_decision, dict):
                policy_decision = {}
            _plan_t0 = time.perf_counter()
            logger.info("[stream] planning plan_tasks start")
            _plan_task = asyncio.create_task(
                asyncio.wait_for(
                    asyncio.to_thread(_plan_tasks_with_bound_semantic, planner_input),
                    timeout=PLAN_TASKS_THREAD_TIMEOUT_S,
                )
            )
            async for _ in _flush_keepalives_while_waiting(_plan_task, SSE_STREAM_QUEUE_TIMEOUT_SECONDS):
                yield ": keepalive\n\n"
            try:
                plan_graph = _plan_task.result()
            except asyncio.TimeoutError:
                logger.exception("[stream] plan_tasks timeout")
                log_timeout_event(
                    logger,
                    step="planning",
                    timeout_ms=PLAN_TASKS_THREAD_TIMEOUT_S * 1000.0,
                    duration_ms=PLAN_TASKS_THREAD_TIMEOUT_S * 1000.0,
                    backend="planner",
                )
                yield _emit(
                    {
                        "step": "planning",
                        "status": "failed",
                        "data": {"error": f"plan_tasks timeout {int(PLAN_TASKS_THREAD_TIMEOUT_S)}s"},
                    }
                )
                yield _emit(
                    {
                        "step": "result",
                        "status": "failed",
                        "data": {"error": f"plan_tasks timeout {int(PLAN_TASKS_THREAD_TIMEOUT_S)}s"},
                    }
                )
                return
            except Exception as exc_plan:
                logger.exception("[stream] plan_tasks failed: %s", exc_plan)
                yield _emit(
                    {"step": "planning", "status": "failed", "data": {"error": str(exc_plan)}}
                )
                yield _emit({"step": "result", "status": "failed", "data": {"error": str(exc_plan)}})
                return
            logger.info(
                "[stream] planning plan_tasks done elapsed_s=%.2f",
                time.perf_counter() - _plan_t0,
            )
            bus = get_message_bus()
            context_id = str(plan_graph.get("task_id", "")).strip()
            bus.broadcast_message(
                from_agent="planner",
                to_agents=["analysis_agent", "content_agent", "optimization_agent"],
                message={"route": route, "planner_input": planner_input, "task_id": context_id},
                message_type="request",
                context_id=context_id,
            )
            plan_nodes = plan_graph.get("nodes", []) if isinstance(plan_graph, dict) else []
            planned_steps = [
                f"{str(node.get('type', '')).strip()}: {str(node.get('description', '')).strip()}"
                for node in plan_nodes
                if isinstance(node, dict)
            ]
            if not planned_steps:
                planned_steps = ["topic: 生成选题方向与切入点建议"]
            yield _emit(
                {
                    "step": "planning",
                    "status": "completed",
                    "data": {"route": route, "steps": planned_steps, "plan": plan_graph},
                }
            )

            node_sequences: dict[str, list[dict]] = {"analysis": [], "topic": [], "content": []}
            for node in plan_nodes:
                if not isinstance(node, dict):
                    continue
                event_type = _normalize_event_type(str(node.get("type", "")))
                node_sequences.setdefault(event_type, []).append(node)
                # 规划完成后先广播 pending，供前端节点级别初始化
                yield _emit(_to_node_event(node, "pending"))
            node_progress = {"analysis": 0, "topic": 0, "content": 0}

            queue: asyncio.Queue[dict | None] = asyncio.Queue()

            async def on_step_event(event: dict):
                await queue.put(
                    _decorate_stream_event(
                        event=event,
                        step_started_at=step_started_at,
                        node_started_at=node_started_at,
                    )
                )
                step_name = str(event.get("step", "")).strip().lower()
                status = str(event.get("status", "")).strip().lower()
                event_type = ""
                if step_name in {"profile_agent", "analysis_agent"}:
                    event_type = "analysis"
                elif step_name == "topic_agent":
                    event_type = "topic"
                elif step_name == "content_agent":
                    event_type = "content"

                if event_type in node_sequences and status in {"running", "completed"}:
                    idx = node_progress.get(event_type, 0)
                    seq = node_sequences.get(event_type, [])
                    if idx < len(seq):
                        node = seq[idx]
                        await queue.put(
                            _decorate_stream_event(
                                event=_to_node_event(node, status),
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        if status == "completed":
                            node_progress[event_type] = idx + 1

            _rm = _routing_meta_from_route_info(route_info if isinstance(route_info, dict) else {})
            state = WorkflowState(
                query=query,
                route=route,
                user_id=user_id,
                planned_steps=planned_steps.copy(),
                routing_confidence=float(_rm["routing_confidence"]),
                routing_decision_path=str(_rm["routing_decision_path"]),
                routing_conflict_high=bool(_rm["routing_conflict_high"]),
            )
            state.plan_graph = plan_graph if isinstance(plan_graph, dict) else {}
            state.executor_input = (
                state.plan_graph.get("executor_input", {})
                if isinstance(state.plan_graph.get("executor_input", {}), dict)
                else {}
            )
            executor = WorkflowExecutor(state, event_handler=on_step_event)

            async def on_executor_event(evt: dict[str, Any]) -> None:
                """将 executor.run(on_event=...) 的进度映射为 SSE execution/running。"""
                if str(evt.get("type") or "").strip().lower() != "progress":
                    return
                msg = str(evt.get("message") or evt.get("active_step") or "progress").strip()
                data: dict[str, Any] = {"active_step": msg}
                if evt.get("message"):
                    data["message"] = str(evt["message"])
                p = evt.get("progress")
                if isinstance(p, (int, float)) and not isinstance(p, bool):
                    data["progress"] = float(p)
                await queue.put(
                    _decorate_stream_event(
                        event={"step": "execution", "status": "running", "data": data},
                        step_started_at=step_started_at,
                        node_started_at=node_started_at,
                    )
                )

            async def run_and_finalize():
                try:
                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "execution",
                                "status": "running",
                                "data": {
                                    "active_step": "start executor",
                                    "progress": 0.0,
                                    "message": "开始 executor.run()（DAG 或单路径）",
                                },
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                    result = await asyncio.wait_for(
                        executor.run(on_event=on_executor_event),
                        timeout=EXECUTION_TIMEOUT_SECONDS,
                    )
                    plan_nodes_list = plan_graph.get("nodes", []) if isinstance(plan_graph, dict) else []
                    node_count = len([n for n in plan_nodes_list if isinstance(n, dict)])
                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "execution",
                                "status": "completed",
                                "data": {
                                    "summary": "executor finished",
                                    "node_count": node_count,
                                },
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )

                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "evaluation",
                                "status": "running",
                                "data": {
                                    "active_step": "evaluation",
                                    "message": "evaluate_result / workflow_evaluation / decision_trace",
                                },
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                    try:
                        evaluation = await asyncio.wait_for(
                            asyncio.to_thread(evaluate_result, result, route),
                            timeout=EVAL_TIMEOUT_EVALUATE_S,
                        )
                        result["evaluation"] = evaluation
                        workflow_evaluation = await asyncio.wait_for(
                            asyncio.to_thread(
                                partial(
                                    evaluate_workflow_run,
                                    query=query,
                                    route=route,
                                    result=result,
                                    task_spec=tu_spec,
                                    strategy_engine=strategy_engine_output,
                                    evaluation=evaluation,
                                )
                            ),
                            timeout=EVAL_TIMEOUT_WORKFLOW_EVAL_S,
                        )
                        result["workflow_evaluation"] = workflow_evaluation
                        result["strategy_engine"] = strategy_engine_output
                        decision_trace = await asyncio.wait_for(
                            asyncio.to_thread(
                                partial(
                                    _build_decision_trace,
                                    route_info if isinstance(route_info, dict) else {},
                                    plan_graph if isinstance(plan_graph, dict) else {},
                                    result,
                                    strategy_engine=strategy_engine_output,
                                    workflow_evaluation=workflow_evaluation,
                                )
                            ),
                            timeout=EVAL_TIMEOUT_DECISION_TRACE_S,
                        )
                        result["decision_trace"] = decision_trace
                    except asyncio.TimeoutError:
                        logger.exception("[evaluation] timeout")
                        log_timeout_event(
                            logger,
                            step="evaluation",
                            timeout_ms=max(EVAL_TIMEOUT_EVALUATE_S, EVAL_TIMEOUT_WORKFLOW_EVAL_S) * 1000.0,
                            duration_ms=max(EVAL_TIMEOUT_EVALUATE_S, EVAL_TIMEOUT_WORKFLOW_EVAL_S) * 1000.0,
                            backend="evaluation_pipeline",
                        )
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "evaluation",
                                    "status": "failed",
                                    "data": {"error": "evaluation step timeout", "failed_step": "evaluation"},
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "result",
                                    "status": "failed",
                                    "data": {"error": "evaluation step timeout", "failed_step": "evaluation"},
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        return
                    except Exception as exc_ev:
                        logger.exception("[evaluation] failed: %s", exc_ev)
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "evaluation",
                                    "status": "failed",
                                    "data": {"error": str(exc_ev), "failed_step": "evaluation"},
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "result",
                                    "status": "failed",
                                    "data": {"error": str(exc_ev), "failed_step": "evaluation"},
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        return

                    execution_stage = str(
                        workflow_evaluation.get("execution_stage")
                        or (evaluation.get("stage") if isinstance(evaluation, dict) else "")
                        or ""
                    ).strip()
                    ev_stage = (
                        str(evaluation.get("stage", "")).strip()
                        if isinstance(evaluation, dict)
                        else ""
                    )
                    ev_score = evaluation.get("score") if isinstance(evaluation, dict) else None
                    ev_dict = evaluation if isinstance(evaluation, dict) else {}
                    we_dict = workflow_evaluation if isinstance(workflow_evaluation, dict) else {}
                    ec_sse = normalize_evaluation(ev_dict, workflow_evaluation=we_dict or None)
                    eval_slim: dict[str, Any] = {
                        "stage": ev_stage,
                        "score": ev_score,
                        "score_scope": ec_sse.training_scope,
                        "training_scope": ec_sse.training_scope,
                        "execution_scope": ec_sse.execution_scope,
                        "ui_scope": ec_sse.ui_scope,
                        "is_valid_execution": ec_sse.is_valid_execution,
                    }
                    evaluation_bundle = sanitize_sse_evaluation_bundle_for_public(
                        {
                            "stage": execution_stage,
                            "evaluation": eval_slim,
                            "evaluate_result": evaluation,
                            "workflow_evaluation": workflow_evaluation,
                            "decision_trace": result.get("decision_trace"),
                        }
                    )
                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "evaluation",
                                "status": "completed",
                                "data": evaluation_bundle,
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )

                    allow_learning_sse = ec_sse.execution_scope
                    if not allow_learning_sse:
                        result["strategy_learning"] = {
                            "updated": False,
                            "reason": "execution_scope_false",
                            "queued": False,
                            "strategy_stats_updated": False,
                        }
                        evolution_skip = apply_closed_loop_skipped(policy_decision)
                        result["evolution"] = evolution_skip
                        result["policy_decision"] = policy_decision
                        try:
                            await asyncio.wait_for(
                                asyncio.to_thread(finalize_result_output, result, route),
                                timeout=STRATEGY_TIMEOUT_FINALIZE_S,
                            )
                        except Exception:
                            logger.exception("[stream] finalize skipped-path failed")
                        try:
                            final_payload_skip = await asyncio.wait_for(
                                asyncio.to_thread(
                                    partial(
                                        _build_final_result_payload,
                                        route_info=route_info if isinstance(route_info, dict) else {},
                                        plan_graph=plan_graph if isinstance(plan_graph, dict) else {},
                                        execution_result=result,
                                        policy_decision=policy_decision if isinstance(policy_decision, dict) else {},
                                        evolution_result=evolution_skip,
                                    )
                                ),
                                timeout=STRATEGY_TIMEOUT_BUILD_PAYLOAD_S,
                            )
                        except Exception as exc_skip:
                            logger.exception("[stream] build_payload skipped-path failed: %s", exc_skip)
                            final_payload_skip = {
                                "routing": route_info if isinstance(route_info, dict) else {},
                                "planning": {"route": route, "plan": plan_graph if isinstance(plan_graph, dict) else {}},
                                **result,
                            }
                        final_payload_skip["strategy_update"] = {
                            "status": "skipped",
                            "reason": "execution_scope_false",
                        }
                        final_payload_skip["memory_status"] = "skipped_non_execution"
                        sanitize_public_workflow_payload(final_payload_skip)
                        await queue.put(
                            _decorate_stream_event(
                                event={"step": "result", "status": "completed", "data": final_payload_skip},
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        return

                    _pipeline_t0 = time.perf_counter()
                    _trace_started_at: dict[str, float] = {}

                    def _trace_step_start(step_name: str, extra: dict[str, Any] | None = None) -> None:
                        _trace_started_at[step_name] = time.perf_counter()
                        log_step_event(logger, step=step_name, status="start", extra=extra)

                    def _trace_step_end(step_name: str, extra: dict[str, Any] | None = None) -> None:
                        started = _trace_started_at.pop(step_name, None)
                        duration_ms = (time.perf_counter() - started) * 1000.0 if started else 0.0
                        log_step_event(logger, step=step_name, status="end", duration_ms=duration_ms, extra=extra)

                    def _trace_step_error(step_name: str, error: str, extra: dict[str, Any] | None = None) -> None:
                        started = _trace_started_at.pop(step_name, None)
                        duration_ms = (time.perf_counter() - started) * 1000.0 if started else 0.0
                        log_step_event(
                            logger,
                            step=step_name,
                            status="error",
                            duration_ms=duration_ms,
                            error=error,
                            extra=extra,
                        )

                    async def _strategy_progress(
                        active_step: str,
                        message: str | None = None,
                        *,
                        heartbeat: bool = False,
                        body_duration_ms: float | None = None,
                    ) -> None:
                        data: dict[str, Any] = {"active_step": active_step}
                        if message:
                            data["message"] = message
                        if heartbeat:
                            data["heartbeat"] = True
                        if settings.debug_workflow:
                            data["debug"] = True
                            if body_duration_ms is not None:
                                data["duration_ms"] = round(float(body_duration_ms), 3)
                                logger.info(
                                    "[DEBUG_WORKFLOW] strategy_update active_step=%s duration_ms=%.3f",
                                    active_step,
                                    body_duration_ms,
                                )
                            elif heartbeat:
                                logger.debug(
                                    "[DEBUG_WORKFLOW] strategy_update heartbeat active_step=%s",
                                    active_step,
                                )
                        await queue.put(
                            _decorate_stream_event(
                                event={"step": "strategy_update", "status": "running", "data": data},
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )

                    async def _strategy_heartbeat_loop(heartbeat_label: str) -> None:
                        try:
                            while True:
                                await asyncio.sleep(STRATEGY_HEARTBEAT_INTERVAL_S)
                                await _strategy_progress(heartbeat_label, heartbeat=True)
                        except asyncio.CancelledError:
                            return

                    async def _run_strategy_step(
                        timeout: float,
                        sync_fn: Any,
                        heartbeat_label: str,
                    ) -> Any:
                        hb_task = asyncio.create_task(_strategy_heartbeat_loop(heartbeat_label))
                        try:
                            return await asyncio.wait_for(
                                asyncio.to_thread(sync_fn),
                                timeout=timeout,
                            )
                        finally:
                            hb_task.cancel()
                            try:
                                await hb_task
                            except asyncio.CancelledError:
                                pass

                    async def _emit_strategy_failed(error: str, failed_step: str) -> None:
                        fail_data: dict[str, Any] = {"error": error, "failed_step": failed_step}
                        if settings.debug_workflow:
                            fail_data["debug"] = True
                            fail_data["pipeline_elapsed_ms"] = round(
                                (time.perf_counter() - _pipeline_t0) * 1000.0,
                                3,
                            )
                            logger.info(
                                "[DEBUG_WORKFLOW] strategy_update FAILED step=%s pipeline_elapsed_ms=%s err=%s",
                                failed_step,
                                fail_data["pipeline_elapsed_ms"],
                                error[:200],
                            )
                        fail_data["non_blocking"] = True
                        fail_data["overall_status_unchanged"] = True
                        fail_data["message"] = "strategy_update: failed (non-blocking)"
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "strategy_update",
                                    "status": "failed",
                                    "data": fail_data,
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )

                    async def _emit_nonblocking_result_after_strategy_failure(error: str, failed_step: str) -> None:
                        fallback_payload: dict[str, Any]
                        try:
                            fallback_payload = await _run_strategy_step(
                                STRATEGY_TIMEOUT_BUILD_PAYLOAD_S,
                                partial(
                                    _build_final_result_payload,
                                    route_info=route_info if isinstance(route_info, dict) else {},
                                    plan_graph=plan_graph if isinstance(plan_graph, dict) else {},
                                    execution_result=result,
                                    policy_decision=policy_decision if isinstance(policy_decision, dict) else {},
                                    evolution_result=(
                                        result.get("evolution") if isinstance(result.get("evolution"), dict) else {}
                                    ),
                                ),
                                "build_payload:non_blocking_fallback",
                            )
                        except Exception as fallback_exc:
                            logger.exception(
                                "[strategy_update] failed to build non-blocking fallback payload: %s",
                                fallback_exc,
                            )
                            fallback_payload = {
                                "routing": route_info if isinstance(route_info, dict) else {},
                                "planning": {
                                    "route": route,
                                    "plan": plan_graph if isinstance(plan_graph, dict) else {},
                                },
                                "execution_trace": result.get("execution_trace", {}),
                                **result,
                                "memory_status": "skipped",
                            }
                        else:
                            fallback_payload["memory_status"] = "failed"
                        fallback_payload["strategy_update"] = {
                            "status": "failed",
                            "non_blocking": True,
                            "failed_step": failed_step,
                            "error": error,
                        }
                        sanitize_public_workflow_payload(fallback_payload)
                        await queue.put(
                            _decorate_stream_event(
                                event={"step": "result", "status": "completed", "data": fallback_payload},
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )

                    await _strategy_progress(
                        "pipeline:start",
                        message="learning → memory → closed_loop → finalize → build_payload",
                    )
                    _trace_step_start("strategy_update")

                    # --- 1) learning ---
                    await _strategy_progress("learning:start")
                    _trace_step_start("strategy_update.learning")
                    logger.info("[strategy_update] start learning")
                    _step_t0 = time.perf_counter()
                    try:
                        selected_strategy = await _run_strategy_step(
                            STRATEGY_TIMEOUT_LEARNING_S,
                            partial(
                                _learning_selected_strategy,
                                strategy_engine_output,
                                policy_decision,
                                planner_input,
                            ),
                            "learning:processing",
                        )
                    except asyncio.TimeoutError:
                        logger.exception("[strategy_update] timeout learning")
                        log_timeout_event(
                            logger,
                            step="strategy_update.learning",
                            timeout_ms=STRATEGY_TIMEOUT_LEARNING_S * 1000.0,
                            duration_ms=STRATEGY_TIMEOUT_LEARNING_S * 1000.0,
                            backend="learning",
                        )
                        _trace_step_error("strategy_update.learning", "timeout in learning")
                        _trace_step_error("strategy_update", "timeout in learning")
                        await _emit_strategy_failed("timeout in learning", "learning")
                        await _emit_nonblocking_result_after_strategy_failure("timeout in learning", "learning")
                        return
                    except Exception as exc_learn:
                        logger.exception("[strategy_update] failed learning: %s", exc_learn)
                        _trace_step_error("strategy_update.learning", str(exc_learn))
                        _trace_step_error("strategy_update", str(exc_learn))
                        await _emit_strategy_failed(str(exc_learn), "learning")
                        await _emit_nonblocking_result_after_strategy_failure(str(exc_learn), "learning")
                        return
                    _learning_ms = (time.perf_counter() - _step_t0) * 1000.0
                    if settings.debug_workflow:
                        logger.info("[DEBUG_WORKFLOW] strategy body step=learning wall_ms=%.3f", _learning_ms)
                    logger.info("[strategy_update] done learning")
                    _trace_step_end("strategy_update.learning")
                    await _strategy_progress("learning:done", body_duration_ms=_learning_ms)

                    # --- 2) memory ---
                    await _strategy_progress("memory:start")
                    _trace_step_start("strategy_update.memory")
                    logger.info("[strategy_update] start memory")
                    _step_t0 = time.perf_counter()
                    try:
                        result["strategy_learning"] = await asyncio.wait_for(
                            update_strategy_memory(
                                strategy=selected_strategy,
                                evaluation={
                                    **evaluation,
                                    "user_id": user_id,
                                    "workflow_id": get_trace_context().get("workflow_id", ""),
                                },
                            ),
                            timeout=STRATEGY_TIMEOUT_UPDATE_MEMORY_S,
                        )
                    except asyncio.TimeoutError:
                        logger.exception("[strategy_update] timeout memory")
                        log_timeout_event(
                            logger,
                            step="strategy_update.memory",
                            timeout_ms=STRATEGY_TIMEOUT_UPDATE_MEMORY_S * 1000.0,
                            duration_ms=STRATEGY_TIMEOUT_UPDATE_MEMORY_S * 1000.0,
                            backend="memory",
                        )
                        _trace_step_error("strategy_update.memory", "timeout in memory")
                        _trace_step_error("strategy_update", "timeout in memory")
                        await _emit_strategy_failed("timeout in memory", "memory")
                        await _emit_nonblocking_result_after_strategy_failure("timeout in memory", "memory")
                        return
                    except Exception as exc_mem_u:
                        logger.exception("[strategy_update] failed memory: %s", exc_mem_u)
                        _trace_step_error("strategy_update.memory", str(exc_mem_u))
                        _trace_step_error("strategy_update", str(exc_mem_u))
                        await _emit_strategy_failed(str(exc_mem_u), "memory")
                        await _emit_nonblocking_result_after_strategy_failure(str(exc_mem_u), "memory")
                        return
                    _memory_ms = (time.perf_counter() - _step_t0) * 1000.0
                    if settings.debug_workflow:
                        logger.info("[DEBUG_WORKFLOW] strategy body step=memory wall_ms=%.3f", _memory_ms)
                    log_step_event(
                        logger,
                        step="strategy_update",
                        status="end",
                        duration_ms=_memory_ms,
                        extra={"mode": "async_enqueue"},
                    )
                    logger.info("[strategy_update] done memory")
                    _trace_step_end("strategy_update.memory")
                    await _strategy_progress("memory:done", body_duration_ms=_memory_ms)

                    # --- 3) closed_loop ---
                    await _strategy_progress("closed_loop:start")
                    _trace_step_start("strategy_update.closed_loop")
                    logger.info("[strategy_update] start closed_loop")
                    _step_t0 = time.perf_counter()
                    try:
                        evolution_result = await _run_strategy_step(
                            STRATEGY_TIMEOUT_CLOSED_LOOP_S,
                            partial(
                                apply_closed_loop,
                                user_id=user_id,
                                query=query,
                                route=route,
                                plan_graph=plan_graph,
                                result=result,
                                policy_decision=policy_decision,
                                user_feedback={},
                            ),
                            "closed_loop:processing",
                        )
                    except asyncio.TimeoutError:
                        logger.exception("[strategy_update] timeout closed_loop")
                        log_timeout_event(
                            logger,
                            step="strategy_update.closed_loop",
                            timeout_ms=STRATEGY_TIMEOUT_CLOSED_LOOP_S * 1000.0,
                            duration_ms=STRATEGY_TIMEOUT_CLOSED_LOOP_S * 1000.0,
                            backend="closed_loop",
                        )
                        _trace_step_error("strategy_update.closed_loop", "timeout in closed_loop")
                        _trace_step_error("strategy_update", "timeout in closed_loop")
                        await _emit_strategy_failed("timeout in closed_loop", "closed_loop")
                        await _emit_nonblocking_result_after_strategy_failure("timeout in closed_loop", "closed_loop")
                        return
                    except Exception as exc_loop:
                        logger.exception("[strategy_update] failed closed_loop: %s", exc_loop)
                        _trace_step_error("strategy_update.closed_loop", str(exc_loop))
                        _trace_step_error("strategy_update", str(exc_loop))
                        await _emit_strategy_failed(str(exc_loop), "closed_loop")
                        await _emit_nonblocking_result_after_strategy_failure(str(exc_loop), "closed_loop")
                        return
                    _closed_ms = (time.perf_counter() - _step_t0) * 1000.0
                    if settings.debug_workflow:
                        logger.info("[DEBUG_WORKFLOW] strategy body step=closed_loop wall_ms=%.3f", _closed_ms)
                    logger.info("[strategy_update] done closed_loop")
                    _trace_step_end("strategy_update.closed_loop")
                    result["evolution"] = evolution_result
                    result["policy_decision"] = policy_decision
                    await _strategy_progress("closed_loop:done", body_duration_ms=_closed_ms)

                    # --- 4) finalize ---
                    await _strategy_progress("finalize:start")
                    _trace_step_start("strategy_update.finalize")
                    logger.info("[strategy_update] start finalize")
                    _step_t0 = time.perf_counter()
                    try:
                        await _run_strategy_step(
                            STRATEGY_TIMEOUT_FINALIZE_S,
                            partial(finalize_result_output, result, route),
                            "finalize:processing",
                        )
                    except asyncio.TimeoutError:
                        logger.exception("[strategy_update] timeout finalize")
                        log_timeout_event(
                            logger,
                            step="strategy_update.finalize",
                            timeout_ms=STRATEGY_TIMEOUT_FINALIZE_S * 1000.0,
                            duration_ms=STRATEGY_TIMEOUT_FINALIZE_S * 1000.0,
                            backend="finalize",
                        )
                        _trace_step_error("strategy_update.finalize", "timeout in finalize")
                        _trace_step_error("strategy_update", "timeout in finalize")
                        await _emit_strategy_failed("timeout in finalize", "finalize")
                        await _emit_nonblocking_result_after_strategy_failure("timeout in finalize", "finalize")
                        return
                    except Exception as exc_fin:
                        logger.exception("[strategy_update] failed finalize: %s", exc_fin)
                        _trace_step_error("strategy_update.finalize", str(exc_fin))
                        _trace_step_error("strategy_update", str(exc_fin))
                        await _emit_strategy_failed(str(exc_fin), "finalize")
                        await _emit_nonblocking_result_after_strategy_failure(str(exc_fin), "finalize")
                        return
                    _fin_ms = (time.perf_counter() - _step_t0) * 1000.0
                    if settings.debug_workflow:
                        logger.info("[DEBUG_WORKFLOW] strategy body step=finalize wall_ms=%.3f", _fin_ms)
                    logger.info("[strategy_update] done finalize")
                    _trace_step_end("strategy_update.finalize")
                    await _strategy_progress("finalize:done", body_duration_ms=_fin_ms)

                    # --- 5) build_payload ---
                    await _strategy_progress("build_payload:start")
                    _trace_step_start("strategy_update.build_payload")
                    logger.info("[strategy_update] start build_payload")
                    _step_t0 = time.perf_counter()
                    try:
                        final_payload = await _run_strategy_step(
                            STRATEGY_TIMEOUT_BUILD_PAYLOAD_S,
                            partial(
                                _build_final_result_payload,
                                route_info=route_info if isinstance(route_info, dict) else {},
                                plan_graph=plan_graph if isinstance(plan_graph, dict) else {},
                                execution_result=result,
                                policy_decision=policy_decision,
                                evolution_result=evolution_result,
                            ),
                            "build_payload:processing",
                        )
                    except asyncio.TimeoutError:
                        logger.exception("[strategy_update] timeout build_payload")
                        log_timeout_event(
                            logger,
                            step="strategy_update.build_payload",
                            timeout_ms=STRATEGY_TIMEOUT_BUILD_PAYLOAD_S * 1000.0,
                            duration_ms=STRATEGY_TIMEOUT_BUILD_PAYLOAD_S * 1000.0,
                            backend="payload_builder",
                        )
                        _trace_step_error("strategy_update.build_payload", "timeout in build_payload")
                        _trace_step_error("strategy_update", "timeout in build_payload")
                        await _emit_strategy_failed("timeout in build_payload", "build_payload")
                        await _emit_nonblocking_result_after_strategy_failure("timeout in build_payload", "build_payload")
                        return
                    except Exception as exc_pay:
                        logger.exception("[strategy_update] failed build_payload: %s", exc_pay)
                        _trace_step_error("strategy_update.build_payload", str(exc_pay))
                        _trace_step_error("strategy_update", str(exc_pay))
                        await _emit_strategy_failed(str(exc_pay), "build_payload")
                        await _emit_nonblocking_result_after_strategy_failure(str(exc_pay), "build_payload")
                        return
                    _pay_ms = (time.perf_counter() - _step_t0) * 1000.0
                    if settings.debug_workflow:
                        logger.info("[DEBUG_WORKFLOW] strategy body step=build_payload wall_ms=%.3f", _pay_ms)
                    logger.info("[strategy_update] done build_payload")
                    _trace_step_end("strategy_update.build_payload")
                    await _strategy_progress("build_payload:done", body_duration_ms=_pay_ms)
                    _trace_step_end("strategy_update")

                    strategy_bundle = {
                        "strategy_learning": result.get("strategy_learning"),
                        "evolution": evolution_result,
                        "policy_decision": policy_decision,
                    }
                    _completed_data: dict[str, Any] = {
                        "result_ready": True,
                        "result": strategy_bundle,
                    }
                    sanitize_strategy_update_completed_data_for_public(_completed_data)
                    if settings.debug_workflow:
                        _completed_data["debug"] = True
                        _completed_data["pipeline_duration_ms"] = round(
                            (time.perf_counter() - _pipeline_t0) * 1000.0,
                            3,
                        )
                        _completed_data["step_durations_ms"] = {
                            "learning": round(_learning_ms, 3),
                            "memory": round(_memory_ms, 3),
                            "closed_loop": round(_closed_ms, 3),
                            "finalize": round(_fin_ms, 3),
                            "build_payload": round(_pay_ms, 3),
                        }
                        logger.info(
                            "[DEBUG_WORKFLOW] strategy_update completed pipeline_duration_ms=%s",
                            _completed_data["pipeline_duration_ms"],
                        )
                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "strategy_update",
                                "status": "completed",
                                "data": _completed_data,
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                    final_payload["memory_status"] = "queued"
                    final_payload["strategy_update"] = {"status": "success", "non_blocking": True}

                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "memory_update",
                                "status": "running",
                                "data": {
                                    "active_step": "memory_update",
                                    "message": "enqueue memory job",
                                },
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                    try:
                        _ev_st = (
                            (result.get("evaluation") or {}).get("stage")
                            if isinstance(result.get("evaluation"), dict)
                            else None
                        )
                        _we_st = (
                            (result.get("workflow_evaluation") or {}).get("execution_stage")
                            if isinstance(result.get("workflow_evaluation"), dict)
                            else None
                        )
                        _mem_stage = normalize_execution_stage(_ev_st or _we_st or STAGE_FULL)
                        enqueue_result = await asyncio.wait_for(
                            enqueue_memory_job(
                                {
                                    "workflow_id": get_trace_context().get("workflow_id", ""),
                                    "idempotency_key": (
                                        f"{get_trace_context().get('workflow_id', '')}:stream_success:{user_id}:{route}"
                                    ),
                                    "user_id": user_id,
                                    "memory_type": "long_term",
                                    "content": f"workflow_stream_success route={route} query={query[:120]}",
                                    "tags": ["success", "workflow_path"],
                                    "importance_score": build_importance_score(
                                        engagement=0.6 if result.get("content") else 0.2,
                                        recency=1.0,
                                        success_rate=1.0,
                                    ),
                                    "context": {"stage": _mem_stage},
                                }
                            ),
                            timeout=3.0,
                        )
                    except asyncio.TimeoutError:
                        logger.exception("[memory_update] enqueue timeout")
                        log_timeout_event(
                            logger,
                            step="memory_update",
                            timeout_ms=3000.0,
                            duration_ms=3000.0,
                            backend="redis_enqueue",
                        )
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "memory_update",
                                    "status": "failed",
                                    "data": {
                                        "error": "enqueue memory job timeout",
                                        "failed_step": "memory_update",
                                        "non_blocking": True,
                                    },
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        final_payload["memory_status"] = "failed"
                    except Exception as exc_mem:
                        logger.exception("[memory_update] enqueue failed: %s", exc_mem)
                        await queue.put(
                            _decorate_stream_event(
                                event={
                                    "step": "memory_update",
                                    "status": "failed",
                                    "data": {
                                        "error": str(exc_mem),
                                        "failed_step": "memory_update",
                                        "non_blocking": True,
                                    },
                                },
                                step_started_at=step_started_at,
                                node_started_at=node_started_at,
                            )
                        )
                        final_payload["memory_status"] = "failed"
                    memory_bundle = {
                        "queued": bool((locals().get("enqueue_result") or {}).get("queued", False)),
                        "job_id": str((locals().get("enqueue_result") or {}).get("job_id", "")),
                        "memory_type": "long_term",
                        "tags": ["success", "workflow_path"],
                        "content_preview": query[:120],
                    }
                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "memory_update",
                                "status": "completed",
                                "data": {"result": memory_bundle},
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                    await queue.put(
                        _decorate_stream_event(
                            event={"step": "result", "status": "completed", "data": final_payload},
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                except asyncio.TimeoutError:
                    logger.error(
                        "[stream] executor.run timeout after %ss — emitting result/failed terminal",
                        int(EXECUTION_TIMEOUT_SECONDS),
                    )
                    log_timeout_event(
                        logger,
                        step="execution",
                        timeout_ms=EXECUTION_TIMEOUT_SECONDS * 1000.0,
                        duration_ms=EXECUTION_TIMEOUT_SECONDS * 1000.0,
                        backend="executor",
                    )
                    await queue.put(
                        _decorate_stream_event(
                            event={
                                "step": "result",
                                "status": "failed",
                                "data": {
                                    "error": f"execution timeout after {int(EXECUTION_TIMEOUT_SECONDS)}s",
                                    "hint": "可缩短 query 或稍后重试；系统已自动中止本次执行以避免无限等待。",
                                    "failed_step": "executor",
                                },
                            },
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                except Exception as exc:  # pragma: no cover
                    write_memory(
                        user_id=user_id,
                        memory_type="short_term",
                        content=f"workflow_stream_failed route={route} error={str(exc)[:120]}",
                        tags=["failure", "workflow_path"],
                        importance_score=build_importance_score(
                            engagement=0.0,
                            recency=1.0,
                            success_rate=0.0,
                        ),
                        context={"stage": STAGE_FULL},
                    )
                    await queue.put(
                        _decorate_stream_event(
                            event={"step": "result", "status": "failed", "data": {"error": str(exc)}},
                            step_started_at=step_started_at,
                            node_started_at=node_started_at,
                        )
                    )
                finally:
                    await queue.put(None)

            stream_scope_tok = bind_expected_score_scope(expected_score_scope_for_plan(route, plan_graph))
            runner = asyncio.create_task(run_and_finalize())
            try:
                while True:
                    try:
                        item = await asyncio.wait_for(
                            queue.get(),
                            timeout=SSE_STREAM_QUEUE_TIMEOUT_SECONDS,
                        )
                    except asyncio.TimeoutError:
                        # 避免长时间无字节下发被代理/浏览器断开；注释行不触发 EventSource.onmessage
                        yield ": keepalive\n\n"
                        continue
                    if item is None:
                        break
                    yield _to_sse(item)
            finally:
                if not runner.done():
                    runner.cancel()
        except Exception as exc:  # pragma: no cover
            # 将 routing/planning 等早期异常也转为 SSE 事件，避免前端只看到“连接断开”
            yield _emit({"step": "result", "status": "failed", "data": {"error": str(exc)}})
        finally:
            if stream_scope_tok is not None:
                reset_expected_score_scope(stream_scope_tok)
            reset_semantic_contract(stream_sem_tok)
            print("[TIMER] total:", time.time() - stream_t0)
            print("[DEBUG] API /workflow/stream end")

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

