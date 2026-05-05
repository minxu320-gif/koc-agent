"""Executor：**执行** — 按 DAG 调度各 Agent。

全局链路::

    Router → LoopController → Planner → Executor（本模块）→ Evaluator → Frontend

增长闭环原则：不在此模块内做对外评分契约或 strategy_memory 更新，保持 executor 薄；
评估由 **Evaluator**（``evolution.evaluator`` 等）在 LoopController/API 编排下调用。

数据流约定（避免与「历史列表」混淆）：
- ``WorkflowExecutor.run()`` **每次调用** 返回 **一个** 合并后的 ``result`` dict，语义为 **latest_execution_result**
  （本轮请求内的最新完整产物）。
- **没有** 服务端跨 Run 的 ``execution_history`` / append 列表；多次 HTTP/SSE 调用之间彼此覆盖响应体中的
  ``result`` 字段含义均为「当前这一次」的最终快照。
- 若 UI 需要「同选题多次生成」记录，由 **前端** 在收到每次 ``result`` 后自行维护 history（推荐方案）。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
import time
from typing import Any
from typing import Awaitable
from typing import Callable

from agents.analysis_agent import AnalysisAgent
from agents.analysis_agent import analyze_content_performance
from agents.content_agent import ContentAgent
from agents.content_agent import generate_content_by_topic
from agents.message_bus import get_message_bus
from agents.topic_agent import TopicAgent
from agents.topic_agent import generate_topic_suggestions
from evolution.evaluator import (
    STAGE_ANALYSIS,
    STAGE_CONTENT_GENERATION,
    STAGE_TOPIC_GENERATION,
    evaluate_result,
)
from evolution.feedback_collector import record_feedback
from evolution.strategy_resolve import resolve_strategy_from_result
from memory.service import build_importance_score, write_memory
from observability.system_observability import log_execution_trace
from tools.registry import run_tool
from workflow.state import WorkflowState

EventHandler = Callable[[dict[str, Any]], Awaitable[None] | None]
ExecutorRunEventCallback = Callable[[dict[str, Any]], Awaitable[None]]
MAX_NODE_RETRIES = 1


def compute_confidence_score(state: WorkflowState) -> float:
    """Route-level confidence (0-1) for executor output.

    Rules:
    - conflict (heuristic_conflict_high): 0.5
    - LLM routing path: clamp router confidence to [0.6, 0.8]
    - heuristic / rule / unknown: 0.7
    """
    if state.routing_conflict_high:
        return 0.5
    path = (state.routing_decision_path or "").strip().lower()
    conf = float(state.routing_confidence or 0.0)
    if "llm" in path:
        if conf <= 0.0:
            return 0.7
        return max(0.6, min(0.8, conf))
    if path in {"heuristic", "rule"} or not path:
        return 0.7
    return 0.7


def extract_strategy_text(result: dict[str, Any]) -> str:
    """Unified strategy line (evolution + policy_decision only; see strategy_resolve)."""
    if not isinstance(result, dict):
        return ""
    return resolve_strategy_from_result(result)["text"]


def _extract_content_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            script = str(item.get("script", "")).strip()
            blob = "\n".join(x for x in (title, script) if x).strip()
            if blob:
                parts.append(blob)
        return "\n\n---\n\n".join(parts).strip()
    if isinstance(content, dict):
        script = str(content.get("script", "")).strip()
        title = str(content.get("title", "")).strip()
        return (script or title).strip()
    return ""


def _extract_analysis_text(analysis: Any) -> str:
    if analysis is None:
        return ""
    if isinstance(analysis, str):
        return analysis.strip()
    if isinstance(analysis, list):
        chunks = [_extract_analysis_text(item) for item in analysis]
        return "\n\n".join(c for c in chunks if c).strip()
    if isinstance(analysis, dict):
        suggestions = analysis.get("suggestions")
        if isinstance(suggestions, list) and suggestions:
            return "；".join(str(s) for s in suggestions if str(s).strip())
        summary = analysis.get("summary")
        if isinstance(summary, str) and summary.strip():
            return summary.strip()
        intent = analysis.get("intent")
        if isinstance(intent, str) and intent.strip():
            return f"intent: {intent.strip()}"
        return ""
    return ""


def build_standard_output(result: dict[str, Any], route: str) -> dict[str, Any]:
    """Standard presentation layer (keeps legacy fields on result untouched)."""
    route_key = str(route or "full").strip().lower()
    if route_key not in {"topic", "content", "analysis", "full"}:
        route_key = "full"

    content_text = _extract_content_text(result.get("content"))
    analysis_text = _extract_analysis_text(result.get("analysis"))

    profile = result.get("profile")
    if isinstance(profile, dict) and profile:
        bits: list[str] = []
        for key in ("intent", "core_audience", "preferred_platform"):
            val = profile.get(key)
            if isinstance(val, str) and val.strip():
                bits.append(f"{key}: {val.strip()}")
        if bits:
            prefix = "\n".join(bits)
            analysis_text = f"{prefix}\n{analysis_text}".strip() if analysis_text else prefix

    resolved = resolve_strategy_from_result(result)
    strategy_text = resolved["text"]

    warnings: list[str] = []
    if route_key in {"content", "full"} and not content_text.strip():
        warnings.append("NO_CONTENT_GENERATED")
    if route_key == "analysis" and not analysis_text.strip():
        warnings.append("NO_ANALYSIS_TEXT")

    raw_conf = result.get("confidence_score")
    if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
        confidence_score = max(0.0, min(1.0, float(raw_conf)))
    else:
        confidence_score = 0.7

    fe = result.get("final_evaluation") if isinstance(result.get("final_evaluation"), dict) else {}
    final_score = fe.get("final_score")
    final_score_scope = fe.get("score_scope")

    return {
        "mode": route_key,
        "content_text": content_text,
        "analysis_text": analysis_text,
        "strategy_text": strategy_text,
        "strategy_explainability": resolved["explainability"],
        "confidence_score": confidence_score,
        "warnings": warnings,
        "final_score": final_score,
        "score_scope": final_score_scope,
    }


def finalize_result_output(result: dict[str, Any], route: str) -> None:
    """(Re)build result['output'] from the current result body; safe to call after evolution merge."""
    if not isinstance(result, dict):
        return
    result["output"] = build_standard_output(result, route)


def _payload_has_topics(topic_payload: Any) -> bool:
    if isinstance(topic_payload, dict):
        topics = topic_payload.get("topics", [])
        return isinstance(topics, list) and len(topics) > 0
    if isinstance(topic_payload, list):
        return any(_payload_has_topics(item) for item in topic_payload)
    return False


def _payload_has_content_or_script(content_payload: Any) -> bool:
    if isinstance(content_payload, dict):
        script = str(content_payload.get("script", "")).strip()
        content = str(content_payload.get("content", "")).strip()
        return bool(script or content)
    if isinstance(content_payload, list):
        return any(_payload_has_content_or_script(item) for item in content_payload)
    if isinstance(content_payload, str):
        return bool(content_payload.strip())
    return False


def _has_user_usable_output(result: dict[str, Any]) -> bool:
    if not isinstance(result, dict):
        return False
    if _payload_has_topics(result.get("topic")):
        return True
    if _payload_has_content_or_script(result.get("content")):
        return True
    return False


def _execution_meta_for_eval(result: dict[str, Any]) -> dict[str, Any]:
    m = result.get("execution_meta") if isinstance(result.get("execution_meta"), dict) else {}
    return m


def _result_slice_topic(result: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """仅选题信号，避免混入正文维度。"""
    t = result.get("topic")
    lines: list[str] = []
    if isinstance(t, dict):
        pa = t.get("profile_analysis")
        if isinstance(pa, dict):
            lines.append(json.dumps(pa, ensure_ascii=False))
        for item in (t.get("topics") or [])[:5]:
            if isinstance(item, dict):
                lines.append(
                    " ".join(str(item.get(k, "")) for k in ("title", "reason", "hook", "content_angle"))
                )
        for item in (t.get("growth_strategies") or [])[:5]:
            if isinstance(item, dict):
                lines.append(" ".join(str(item.get(k, "")) for k in ("name", "action", "metric")))
    blob = "\n".join(x for x in lines if str(x).strip())
    return {
        "topic": t,
        "execution_meta": meta,
        "output": {"content_text": "", "analysis_text": blob, "warnings": []},
    }


def _result_slice_content(result: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """仅正文信号，避免选题/分析文本干扰 content 三维。"""
    ct = _extract_content_text(result.get("content"))
    return {
        "content": result.get("content"),
        "execution_meta": meta,
        "output": {"content_text": ct, "analysis_text": "", "warnings": []},
    }


def _result_slice_analysis(result: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """仅复盘信号。"""
    at = _extract_analysis_text(result.get("analysis"))
    return {
        "analysis": result.get("analysis"),
        "execution_meta": meta,
        "output": {"content_text": "", "analysis_text": at, "warnings": []},
    }


def _weighted_final_score(
    topic_score: float | None,
    content_score: float | None,
    analysis_score: float | None,
) -> float | None:
    pairs: list[tuple[float, float]] = []
    if topic_score is not None:
        pairs.append((float(topic_score), 0.30))
    if content_score is not None:
        pairs.append((float(content_score), 0.45))
    if analysis_score is not None:
        pairs.append((float(analysis_score), 0.25))
    if not pairs:
        return None
    wsum = sum(w for _, w in pairs)
    return round(sum(s * (w / wsum) for s, w in pairs), 4)


def compute_final_evaluation(result: dict[str, Any], route: str) -> dict[str, Any]:
    """分阶段独立评分（显式 stage），再加权 final_score；写入 state / result['final_evaluation']。"""
    if not isinstance(result, dict):
        return {
            "topic_score": None,
            "content_score": None,
            "analysis_score": None,
            "final_score": None,
            "score_scope": None,
        }
    meta = _execution_meta_for_eval(result)
    topic_score: float | None = None
    content_score: float | None = None
    analysis_score: float | None = None

    if _payload_has_topics(result.get("topic")):
        ev_t = evaluate_result(_result_slice_topic(result, meta), "topic", STAGE_TOPIC_GENERATION)
        topic_score = float(ev_t["score"]) if ev_t.get("score") is not None else None

    if _payload_has_content_or_script(result.get("content")):
        ev_c = evaluate_result(_result_slice_content(result, meta), "content", STAGE_CONTENT_GENERATION)
        content_score = float(ev_c["score"]) if ev_c.get("score") is not None else None

    slice_a = _result_slice_analysis(result, meta)
    if (slice_a["output"]["analysis_text"] or "").strip():
        ev_a = evaluate_result(slice_a, "analysis", STAGE_ANALYSIS)
        analysis_score = float(ev_a["score"]) if ev_a.get("score") is not None else None

    final_score = _weighted_final_score(topic_score, content_score, analysis_score)
    agg_scope = (
        "execution"
        if content_score is not None
        else ("exploration" if (topic_score is not None or analysis_score is not None) else None)
    )
    return {
        "topic_score": topic_score,
        "content_score": content_score,
        "analysis_score": analysis_score,
        "final_score": final_score,
        "score_scope": agg_scope,
    }


class WorkflowExecutor:
    def __init__(self, state: WorkflowState, event_handler: EventHandler | None = None):
        self.state = state
        self._event_handler = event_handler
        self._bus = get_message_bus()
        # 统一 Agent Registry（node.type -> Agent class）
        self.agent_registry = {
            "analysis": AnalysisAgent,
            "content": ContentAgent,
            "topic": TopicAgent,
        }
        self.agent_instances = {
            "analysis": AnalysisAgent(),
            "content": ContentAgent(),
            "topic": TopicAgent(),
        }
        self._dag_mode = False
        self._progress_total = 1
        self._progress_done = 0
        self._on_run_event: ExecutorRunEventCallback | None = None
        self._disable_fallback_generation = False

    def _generation_mode(self) -> str:
        graph = self.state.plan_graph if isinstance(self.state.plan_graph, dict) else {}
        mode = str(graph.get("generation_mode", "PREVIEW_ONLY")).strip().upper()
        if mode not in {"FORBIDDEN", "PREVIEW_ONLY", "ALLOW_GENERATION"}:
            mode = "PREVIEW_ONLY"
        return mode

    def _pipeline_stage_is_topic(self) -> bool:
        graph = self.state.plan_graph if isinstance(self.state.plan_graph, dict) else {}
        return str(graph.get("pipeline_stage") or "").strip().lower() == "topic"

    def _need_output(self) -> bool:
        if self._generation_mode() != "ALLOW_GENERATION":
            return False
        graph = self.state.plan_graph if isinstance(self.state.plan_graph, dict) else {}
        debug_trace = graph.get("debug_trace") if isinstance(graph.get("debug_trace"), dict) else {}
        reasoning = (
            debug_trace.get("reasoning_trace")
            if isinstance(debug_trace.get("reasoning_trace"), dict)
            else {}
        )
        execution_plan = graph.get("execution_plan") if isinstance(graph.get("execution_plan"), dict) else {}
        if bool(reasoning.get("need_output", False)) or bool(execution_plan.get("must_produce_output", False)):
            return True
        # 路由级兜底：topic/content/full 默认应产出可用结果
        return str(self.state.route or "").strip().lower() in {"topic", "content", "full"}

    def _generate_content_by_mode(self, topic_seed: str, user_id: str, node_mode: str = "full") -> dict[str, Any]:
        gm = self._generation_mode()
        nm = str(node_mode or "full").strip().lower()
        if gm == "FORBIDDEN":
            return {
                "title": topic_seed.strip() or "内容预览",
                "script_preview": "当前任务模式为 FORBIDDEN，执行层禁止生成最终内容。",
                "mode": "FORBIDDEN",
            }
        if gm == "PREVIEW_ONLY" or nm == "preview":
            return {
                "title": topic_seed.strip() or "内容预览",
                "script_preview": "当前任务为 PREVIEW_ONLY，返回结构化预览，不执行最终内容生成。",
                "tags": ["preview", "non_final"],
                "mode": "PREVIEW_ONLY",
            }
        generated = generate_content_by_topic(topic_seed, user_id)
        if isinstance(generated, dict):
            generated["mode"] = "ALLOW_GENERATION"
        return generated

    def _structured_preview(self, topic_seed: str, reason: str) -> dict[str, Any]:
        return {
            "title": topic_seed.strip() or "内容预览",
            "script_preview": f"预览模式：{reason}",
            "mode": "PREVIEW_ONLY",
        }

    def _fallback_generate_output(self, result: dict[str, Any]) -> dict[str, Any]:
        """当缺少可用输出时补齐 topics/content/script。"""
        merged = dict(result) if isinstance(result, dict) else {}
        route = str(self.state.route or "").strip().lower()
        topic_seed = self.state.query
        topic_payload = merged.get("topic")
        if isinstance(topic_payload, dict):
            topics = topic_payload.get("topics", [])
            if isinstance(topics, list) and topics:
                topic_seed = str(topics[0].get("title", "")).strip() or topic_seed

        # 根据用户需求补充生成可直接使用的结果
        if route == "topic":
            merged["topic"] = generate_topic_suggestions(self.state.query)
        elif route in {"content", "full"}:
            if not _payload_has_topics(merged.get("topic")):
                merged["topic"] = generate_topic_suggestions(self.state.query)
                tp = merged.get("topic")
                if isinstance(tp, dict):
                    topics = tp.get("topics", [])
                    if isinstance(topics, list) and topics:
                        topic_seed = str(topics[0].get("title", "")).strip() or topic_seed
            merged["content"] = self._generate_content_by_mode(topic_seed, self.state.user_id, "full")
        else:
            merged["content"] = self._generate_content_by_mode(topic_seed, self.state.user_id, "full")
        merged["fallback_generation"] = {
            "applied": True,
            "reason": "need_output=true but no user-usable topics/content/script",
            "message": "根据用户需求补充生成可直接使用的结果",
        }
        return merged

    def _set_progress_plan(self, total: int, done: int = 0) -> None:
        self._progress_total = max(1, int(total))
        self._progress_done = max(0, min(int(done), self._progress_total))

    async def _emit_execution_progress(
        self,
        active_step: str,
        *,
        message: str | None = None,
        progress_override: float | None = None,
    ) -> None:
        """execution 进度：优先走 run(on_event=...) 回调，否则回退到 _event_handler。"""
        if progress_override is not None:
            progress = max(0.0, min(1.0, float(progress_override)))
        else:
            progress = round(
                min(0.9999, self._progress_done / max(self._progress_total, 1)),
                4,
            )
        msg = (message or "").strip() or active_step
        if self._on_run_event is not None:
            await self._on_run_event(
                {
                    "type": "progress",
                    "message": msg,
                    "active_step": active_step,
                    "progress": progress,
                }
            )
            return
        if self._event_handler is None:
            return
        payload: dict[str, Any] = {
            "active_step": active_step,
            "progress": progress,
        }
        if message:
            payload["message"] = message
        await self._emit("execution", "running", payload)

    def _context_id(self) -> str:
        task_id = str((self.state.plan_graph or {}).get("task_id", "")).strip()
        return task_id or f"ctx_{abs(hash((self.state.user_id, self.state.query))) % 1000000}"

    def _publish_collaboration_message(
        self,
        from_agent: str,
        to_agent: str,
        message_type: str,
        payload: dict[str, Any],
    ) -> None:
        self._bus.send_message(
            from_agent=from_agent,
            to_agent=to_agent,
            message=payload,
            message_type=message_type,
            context_id=self._context_id(),
        )

    async def run(
        self,
        *,
        on_event: ExecutorRunEventCallback | None = None,
    ) -> dict[str, Any]:
        """执行工作流；可选 ``on_event`` 用于编排层（如 SSE）接收结构化进度，不依赖 MessageBus。

        回调载荷示例：``{"type": "progress", "message": "...", "active_step": "...", "progress": 0.4}``

        返回值：**单次执行** 的最终 ``result`` dict（latest_execution_result），非 history 数组；
        跨请求的多条记录不由 executor 持久化。
        """
        self._on_run_event = on_event
        self._disable_fallback_generation = False
        try:
            self._dag_mode = bool(self._has_executor_graph())
            result: dict[str, Any]
            if self._dag_mode:
                result = await self._run_from_execution_graph()
            else:
                route = self.state.route
                if route == "topic":
                    self._set_progress_plan(2, 0)
                    await self._emit_execution_progress(
                        "route_topic_only",
                        message="单路径：topic_agent + 收尾",
                        progress_override=0.0,
                    )
                    result = await self._run_topic_only()
                elif route == "content":
                    self._set_progress_plan(2, 0)
                    await self._emit_execution_progress(
                        "route_content_only",
                        message="单路径：content_agent + 收尾",
                        progress_override=0.0,
                    )
                    result = await self._run_content_only()
                elif route == "analysis":
                    self._set_progress_plan(2, 0)
                    await self._emit_execution_progress(
                        "route_analysis_only",
                        message="单路径：analysis_agent + 收尾",
                        progress_override=0.0,
                    )
                    result = await self._run_analysis_only()
                else:
                    self._set_progress_plan(5, 0)
                    await self._emit_execution_progress(
                        "route_full_flow",
                        message="全链路：profile/topic/content/analysis + 收尾",
                        progress_override=0.0,
                    )
                    result = await self._run_full_flow()

            await self._emit_execution_progress(
                "finalize_feedback",
                message="聚合结果、写入 feedback_collector（finalize + record_feedback）",
            )
            if (
                self._need_output()
                and not _has_user_usable_output(result)
                and not self._disable_fallback_generation
            ):
                await self._emit_execution_progress(
                    "fallback_generation",
                    message="缺少可用输出，自动补充生成 topics/content/script",
                )
                result = await asyncio.to_thread(self._fallback_generate_output, result)
            result["confidence_score"] = compute_confidence_score(self.state)
            fe = compute_final_evaluation(result, str(self.state.route))
            self.state.final_evaluation = fe
            result["final_evaluation"] = fe
            finalize_result_output(result, str(self.state.route))
            record_feedback(
                result=result,
                user_id=self.state.user_id,
                query=self.state.query,
                route=self.state.route,
                plan_graph=self.state.plan_graph if isinstance(self.state.plan_graph, dict) else {},
            )
            self._progress_done = self._progress_total
            return result
        finally:
            self._on_run_event = None

    def _has_executor_graph(self) -> bool:
        data = self.state.executor_input or {}
        execution_order = data.get("execution_order")
        nodes = data.get("nodes")
        return isinstance(execution_order, list) and isinstance(nodes, list) and bool(nodes)

    def _topological_levels_from_nodes(self, nodes_raw: list[dict[str, Any]]) -> list[list[str]]:
        node_map: dict[str, dict[str, Any]] = {}
        dep_map: dict[str, set[str]] = {}
        for node in nodes_raw:
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id", "")).strip()
            if not node_id:
                continue
            node_map[node_id] = node
        for node_id, node in node_map.items():
            deps = {
                str(dep).strip()
                for dep in node.get("depends_on", [])
                if str(dep).strip() in node_map
            }
            dep_map[node_id] = deps

        levels: list[list[str]] = []
        completed: set[str] = set()
        while len(completed) < len(node_map):
            ready = [
                node_id
                for node_id, deps in dep_map.items()
                if node_id not in completed and deps.issubset(completed)
            ]
            if not ready:
                remaining = sorted([node_id for node_id in node_map if node_id not in completed])
                levels.append(remaining)
                break
            ready_sorted = sorted(ready)
            levels.append(ready_sorted)
            completed.update(ready_sorted)
        return levels

    def _build_execution_graph(self, nodes_raw: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        graph: dict[str, dict[str, Any]] = {}
        for node in nodes_raw:
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id", "")).strip()
            if not node_id:
                continue
            depends_on = [
                str(dep).strip()
                for dep in node.get("depends_on", [])
                if str(dep).strip()
            ]
            graph[node_id] = {
                "depends_on": depends_on,
                "status": "pending",
                "result": "",
                "error": "",
                "retry_count": 0,
            }
        return graph

    async def _emit(self, step: str, status: str, data: Any | None = None) -> None:
        if self._event_handler is None:
            return
        payload: dict[str, Any] = {"step": step, "status": status, "data": data or {}}
        maybe_awaitable = self._event_handler(payload)
        if asyncio.iscoroutine(maybe_awaitable):
            await maybe_awaitable

    async def _emit_node(self, node_id: str, node_type: str, status: str, data: Any | None = None) -> None:
        timestamp = datetime.now(timezone.utc).isoformat()
        payload = {
            "node_id": node_id,
            "event": status,
            "step_type": node_type,
            "timestamp": timestamp,
            # backward-compatible aliases
            "event_type": node_type,
            "status": status,
            **(data or {}),
        }
        await self._emit("node", status, payload)

    async def _execute_step(
        self,
        step_name: str,
        func: Callable[..., Any],
        *args: Any,
        context_key: str | None = None,
        **kwargs: Any,
    ) -> Any:
        self.state.start_step(step_name)
        if not self._dag_mode:
            await self._emit_execution_progress(
                f"running {step_name}",
                message=f"invoke {step_name}",
            )
        # BUG：DAG 同层并行（如 topic + content）时，若用 execution.active_step 指向子 Agent，后启动的会覆盖先启动的；
        # topic 先结束时仍显示 topic_agent，而 content 仍在 call_llm，造成「卡在选题、用量不涨」假象。子进度请看各 *_agent 行。
        await self._emit(step_name, "running", {"context": self.state.context})
        result = await asyncio.to_thread(func, *args, **kwargs)
        self.state.complete_step(step_name, result)
        if context_key:
            self.state.merge_context({context_key: result})
        await self._emit(step_name, "completed", result)
        if not self._dag_mode:
            self._progress_done = min(self._progress_total, self._progress_done + 1)
        return result

    def _contains_keywords(self, *keywords: str) -> bool:
        plans = self.state.planned_steps or []
        if not plans:
            return True
        return any(any(k in step for k in keywords) for step in plans)

    async def _run_topic_only(self) -> dict[str, Any]:
        topic_result = await self._execute_step(
            "topic_agent",
            generate_topic_suggestions,
            self.state.query,
            context_key="topic",
        )
        return {"topic": topic_result}

    async def _run_content_only(self) -> dict[str, Any]:
        content_result = await self._execute_step(
            "content_agent",
            self._generate_content_by_mode,
            self.state.query,
            self.state.user_id,
            "full",
            context_key="content",
        )
        return {"content": content_result}

    async def _run_analysis_only(self) -> dict[str, Any]:
        analysis_result = await self._execute_step(
            "analysis_agent",
            analyze_content_performance,
            views=1000,
            likes=50,
            comments=10,
            context_key="analysis",
        )
        return {"analysis": analysis_result}

    def _derive_profile_from_query(self, query: str) -> dict[str, Any]:
        text = query.strip() or "泛内容创作者"
        return {
            "core_audience": text,
            "intent": "内容增长",
            "preferred_platform": "小红书",
        }

    def _build_optimization_payload(self, content_results: list[dict[str, Any]]) -> dict[str, Any]:
        scripts = [str(item.get("script", "")).strip() for item in content_results if isinstance(item, dict)]
        script_count = len([s for s in scripts if s])
        total_len = sum(len(s) for s in scripts)
        platform_result = run_tool(
            "platform_analysis",
            {"platform": "xiaohongshu", "user_id": self.state.user_id},
        )
        strategy_hints = []
        if platform_result.get("ok"):
            hints = platform_result.get("data", {}).get("interaction_tips", [])
            if isinstance(hints, list):
                strategy_hints = [str(item).strip() for item in hints if str(item).strip()]
        return {
            "analysis": [
                f"共生成 {script_count} 个内容变体，便于AB测试。",
                f"总脚本长度约 {total_len} 字，建议按平台节奏拆分发布。",
                "优先保留高冲突开头与明确行动指令。"
            ],
            "suggestions": [
                "在首屏加入结果前置句，提升3秒留存。",
                "结尾添加二选一提问，放大评论率。",
                "对标题做A/B测试，比较点击率差异。",
                *strategy_hints[:2],
            ][:3],
        }

    async def _run_analysis_node(self, node: dict[str, Any], _node_results: dict[str, Any]) -> Any:
        node_id = str(node.get("id", "")).strip()
        analysis_agent: AnalysisAgent = self.agent_instances["analysis"]
        if node_id.endswith("_1"):
            return await self._execute_step(
                "profile_agent",
                self._derive_profile_from_query,
                self.state.query,
                context_key="profile",
            )
        return await self._execute_step("analysis_agent", analysis_agent.analyze, 1200, 72, 18, context_key="analysis")

    async def _run_topic_node(self, _node: dict[str, Any], _node_results: dict[str, Any]) -> Any:
        topic_agent: TopicAgent = self.agent_instances["topic"]
        profile = self.state.context.get("profile")
        if isinstance(profile, dict) and profile:
            user_blob = json.dumps(profile, ensure_ascii=False)
        else:
            user_blob = self.state.query
        return await self._execute_step(
            "topic_agent",
            topic_agent.generate_topics,
            user_blob,
            context_key="topic",
        )

    async def _run_content_node(self, _node: dict[str, Any], _node_results: dict[str, Any]) -> Any:
        node_mode = str(_node.get("mode", "full")).strip().lower()
        title = ""
        context_id = self._context_id()
        incoming = self._bus.on_message(context_id=context_id, agent_name="content_agent", limit=20)
        if incoming:
            self.state.merge_context({"agent_messages_content": incoming})
        topic_data = self.state.context.get("topic")
        if isinstance(topic_data, dict):
            topics = topic_data.get("topics", [])
            if isinstance(topics, list) and topics:
                title = str(topics[0].get("title", "")).strip()
        if not title:
            title = self.state.query
        gm = self._generation_mode()
        if gm != "ALLOW_GENERATION" or node_mode == "preview":
            return await self._execute_step(
                "content_agent",
                self._structured_preview,
                title,
                f"generation_mode={gm}, node_mode={node_mode}",
                context_key="content",
            )
        return await self._execute_step(
            "content_agent",
            self._generate_content_by_mode,
            title,
            self.state.user_id,
            node_mode,
            context_key="content",
        )

    async def _run_preview_node(self, node: dict[str, Any], _node_results: dict[str, Any]) -> Any:
        title = self.state.query
        topic_data = self.state.context.get("topic")
        if isinstance(topic_data, dict):
            topics = topic_data.get("topics", [])
            if isinstance(topics, list) and topics:
                title = str(topics[0].get("title", "")).strip() or title
        return await self._execute_step(
            "preview_agent",
            self._structured_preview,
            title,
            f"preview node (generation_mode={self._generation_mode()})",
            context_key="content",
        )

    async def _run_optimization_node(self, _node: dict[str, Any], node_results: dict[str, Any]) -> Any:
        context_id = self._context_id()
        incoming = self._bus.on_message(context_id=context_id, agent_name="optimization_agent", limit=20)
        if incoming:
            self.state.merge_context({"agent_messages_optimization": incoming})
        content_results = [
            payload
            for _, payload in node_results.items()
            if isinstance(payload, dict) and ("script" in payload or "title" in payload)
        ]
        return await self._execute_step(
            "analysis_agent",
            self._build_optimization_payload,
            content_results,
            context_key="analysis",
        )

    def _agent_registry(self) -> dict[str, Callable[[dict[str, Any], dict[str, Any]], Awaitable[Any]]]:
        return {
            "analysis": self._run_analysis_node,
            "topic": self._run_topic_node,
            "content": self._run_content_node,
            "preview": self._run_preview_node,
            "optimization": self._run_optimization_node,
        }

    async def execute_node(
        self,
        node: dict[str, Any],
        node_results: dict[str, Any],
        execution_graph: dict[str, dict[str, Any]],
    ) -> tuple[str, str, Any]:
        node_id = str(node.get("id", "")).strip()
        node_type = str(node.get("type", "")).strip().lower()
        print(f"[EXECUTOR] start node {node_id}")
        registry = self._agent_registry()
        runner = registry.get(node_type)
        execution_graph.setdefault(
            node_id,
            {
                "depends_on": [],
                "status": "pending",
                "result": "",
                "error": "",
                "retry_count": 0,
            },
        )
        execution_graph[node_id]["status"] = "running"
        execution_graph[node_id]["error"] = ""
        try:
            await self._emit_node(node_id, node_type, "running")
            # MODIFIED: planner 下发 meta，避免 _need_output 触发正文 fallback（非路由决策）
            meta = node.get("meta")
            if isinstance(meta, dict) and meta.get("output_policy") == "topic_only":
                self._disable_fallback_generation = True
            if bool(node.get("skip")):
                execution_graph[node_id]["status"] = "completed"
                skipped = {"skipped": True, "reason": "FORBIDDEN generation_mode"}
                execution_graph[node_id]["result"] = skipped
                await self._emit_node(node_id, node_type, "completed", skipped)
                return node_id, node_type, skipped
            if self._pipeline_stage_is_topic() and node_type in {"analysis", "content", "preview", "optimization"}:
                execution_graph[node_id]["status"] = "completed"
                skipped = {"skipped": True, "reason": "pipeline_stage_topic"}
                execution_graph[node_id]["result"] = skipped
                await self._emit_node(node_id, node_type, "completed", skipped)
                return node_id, node_type, skipped
            if runner is None:
                execution_graph[node_id]["status"] = "failed"
                execution_graph[node_id]["error"] = f"unsupported node type: {node_type}"
                await self._emit_node(node_id, node_type, "failed", {"error": f"unsupported node type: {node_type}"})
                return node_id, node_type, {"error": f"unsupported node type: {node_type}"}
            try:
                result = await runner(node, node_results)
                execution_graph[node_id]["status"] = "completed"
                execution_graph[node_id]["result"] = result
                await self._emit_node(node_id, node_type, "completed")
                # Agent collaboration chain: Analysis -> Content -> Optimization
                if node_type == "analysis":
                    self._publish_collaboration_message(
                        from_agent="analysis_agent",
                        to_agent="content_agent",
                        message_type="insight",
                        payload={"node_id": node_id, "insight": result},
                    )
                elif node_type == "content":
                    self._publish_collaboration_message(
                        from_agent="content_agent",
                        to_agent="optimization_agent",
                        message_type="result",
                        payload={"node_id": node_id, "content_result": result},
                    )
                return node_id, node_type, result
            except Exception as exc:  # pragma: no cover
                execution_graph[node_id]["status"] = "failed"
                execution_graph[node_id]["error"] = str(exc)
                await self._emit_node(node_id, node_type, "failed", {"error": str(exc)})
                raise
        finally:
            print(f"[EXECUTOR] end node {node_id}")

    async def _run_node_with_recovery(
        self,
        node: dict[str, Any],
        node_results: dict[str, Any],
        execution_trace: list[dict[str, Any]],
        execution_graph: dict[str, dict[str, Any]],
        node_timings: dict[str, dict[str, float | str]],
    ) -> tuple[str, str, Any]:
        node_id = str(node.get("id", "")).strip()
        node_type = str(node.get("type", "content")).strip().lower()
        started_at = time.perf_counter()
        started_iso = datetime.now(timezone.utc).isoformat()
        node_timings[node_id] = {
            "started_at": started_iso,
            "ended_at": "",
            "duration_ms": 0.0,
        }

        attempt = 0
        last_error = ""
        while attempt <= MAX_NODE_RETRIES:
            try:
                result = await self.execute_node(node, node_results, execution_graph)
                execution_trace.append(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "status": "completed",
                        "attempt": attempt + 1,
                    }
                )
                ended = time.perf_counter()
                node_timings[node_id]["ended_at"] = datetime.now(timezone.utc).isoformat()
                node_timings[node_id]["duration_ms"] = round((ended - started_at) * 1000, 3)
                return result
            except Exception as exc:  # pragma: no cover
                last_error = str(exc)
                execution_trace.append(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "status": "retrying" if attempt < MAX_NODE_RETRIES else "failed",
                        "attempt": attempt + 1,
                        "error": last_error,
                    }
                )
                if attempt < MAX_NODE_RETRIES:
                    execution_graph[node_id]["status"] = "retrying"
                    execution_graph[node_id]["retry_count"] = attempt + 1
                    execution_graph[node_id]["error"] = last_error
                    await self._emit_node(node_id, node_type, "retrying", {"error": last_error})
                attempt += 1
                if attempt > MAX_NODE_RETRIES:
                    execution_graph[node_id]["status"] = "failed"
                    execution_graph[node_id]["retry_count"] = attempt - 1
                    execution_graph[node_id]["error"] = last_error
                    _fail_stage = {
                        "topic": "topic_generation",
                        "content": "content_generation",
                        "analysis": "analysis",
                    }.get(str(node_type or "").strip().lower(), "full")
                    write_memory(
                        user_id=self.state.user_id,
                        memory_type="short_term",
                        content=f"execution_failed node={node_id} error={last_error[:120]}",
                        tags=["failure", "execution_path"],
                        importance_score=build_importance_score(engagement=0.0, recency=1.0, success_rate=0.0),
                        context={"stage": _fail_stage},
                    )
                    ended = time.perf_counter()
                    node_timings[node_id]["ended_at"] = datetime.now(timezone.utc).isoformat()
                    node_timings[node_id]["duration_ms"] = round((ended - started_at) * 1000, 3)
                    return node_id, node_type, {"error": last_error}

    async def _run_from_execution_graph(self) -> dict[str, Any]:
        graph = self.state.executor_input or {}
        nodes_raw = graph.get("nodes", [])
        levels_raw = graph.get("execution_order", [])
        if not isinstance(nodes_raw, list) or not isinstance(levels_raw, list):
            return await self._run_full_flow()

        node_map: dict[str, dict[str, Any]] = {}
        for node in nodes_raw:
            if isinstance(node, dict):
                node_id = str(node.get("id", "")).strip()
                if node_id:
                    node_map[node_id] = node

        total_nodes = len(node_map)
        self._set_progress_plan(total_nodes + 1, 0)
        await self._emit_execution_progress(
            "dag_scheduled",
            message=f"DAG：{total_nodes} 个节点 + finalize",
            progress_override=0.0,
        )

        node_results: dict[str, Any] = {}
        type_buckets: dict[str, list[Any]] = {"analysis": [], "topic": [], "content": []}
        execution_trace: list[dict[str, Any]] = []
        failed_nodes: set[str] = set()
        completed_nodes: set[str] = set()
        node_timings: dict[str, dict[str, float | str]] = {}
        execution_graph = self._build_execution_graph(nodes_raw)
        topo_levels = self._topological_levels_from_nodes(nodes_raw)
        provided_levels = [level for level in levels_raw if isinstance(level, list)]
        levels_to_run = provided_levels or topo_levels

        # 初始化节点状态，便于上层实时展示
        for node_id, node in node_map.items():
            await self._emit_node(node_id, str(node.get("type", "content")), "pending")

        for level in levels_to_run:
            run_nodes: list[dict[str, Any]] = []
            for raw_node_id in level:
                node_id = str(raw_node_id)
                node = node_map.get(node_id, {})
                if not node:
                    continue
                deps = [str(dep) for dep in node.get("depends_on", [])]
                blocked = [dep for dep in deps if dep in failed_nodes]
                if blocked:
                    failed_nodes.add(node_id)
                    self._progress_done = min(self._progress_total, self._progress_done + 1)
                    execution_trace.append(
                        {
                            "node_id": node_id,
                            "node_type": str(node.get("type", "")),
                            "status": "skipped",
                            "reason": f"blocked by failed dependencies: {blocked}",
                        }
                    )
                    await self._emit_node(
                        node_id,
                        str(node.get("type", "content")),
                        "failed",
                        {"error": f"blocked by failed dependencies: {blocked}"},
                    )
                    node_timings[node_id] = {
                        "started_at": "",
                        "ended_at": datetime.now(timezone.utc).isoformat(),
                        "duration_ms": 0.0,
                    }
                    continue
                unmet = [dep for dep in deps if dep not in completed_nodes]
                if unmet:
                    failed_nodes.add(node_id)
                    self._progress_done = min(self._progress_total, self._progress_done + 1)
                    execution_trace.append(
                        {
                            "node_id": node_id,
                            "node_type": str(node.get("type", "")),
                            "status": "failed",
                            "reason": f"unmet dependencies: {unmet}",
                        }
                    )
                    await self._emit_node(
                        node_id,
                        str(node.get("type", "content")),
                        "failed",
                        {"error": f"unmet dependencies: {unmet}"},
                    )
                    node_timings[node_id] = {
                        "started_at": "",
                        "ended_at": datetime.now(timezone.utc).isoformat(),
                        "duration_ms": 0.0,
                    }
                    continue
                run_nodes.append(node)

            tasks = [
                self._run_node_with_recovery(
                    node,
                    node_results,
                    execution_trace,
                    execution_graph,
                    node_timings,
                )
                for node in run_nodes
                if node
            ]
            if not tasks:
                continue
            node_labels = "+".join(
                f"{str(n.get('id'))}:{str(n.get('type', '')).strip()}" for n in run_nodes if n
            )
            await self._emit_execution_progress(
                f"running nodes [{node_labels}]",
                message=f"本层并行执行 {len(tasks)} 个节点",
            )
            results = await asyncio.gather(*tasks)
            self._progress_done = min(self._progress_total, self._progress_done + len(results))
            for node_id, node_type, payload in results:
                node_results[node_id] = payload
                if isinstance(payload, dict) and payload.get("error"):
                    failed_nodes.add(node_id)
                else:
                    completed_nodes.add(node_id)
                if node_type in type_buckets:
                    type_buckets[node_type].append(payload)

        final: dict[str, Any] = {}
        if type_buckets["topic"]:
            final["topic"] = type_buckets["topic"][0] if len(type_buckets["topic"]) == 1 else type_buckets["topic"]
        if type_buckets["content"]:
            final["content"] = (
                type_buckets["content"][0] if len(type_buckets["content"]) == 1 else type_buckets["content"]
            )
        if type_buckets["analysis"]:
            final["analysis"] = (
                type_buckets["analysis"][0] if len(type_buckets["analysis"]) == 1 else type_buckets["analysis"]
            )
        # 高互动特征记忆沉淀（若分析阶段有建议）
        analysis_blob = final.get("analysis")
        if isinstance(analysis_blob, dict) and analysis_blob.get("suggestions"):
            write_memory(
                user_id=self.state.user_id,
                memory_type="long_term",
                content=f"high_interaction_features {str(analysis_blob.get('suggestions'))[:200]}",
                tags=["high_interaction", "strategy_pattern", "success"],
                importance_score=build_importance_score(engagement=0.9, recency=0.8, success_rate=0.9),
                context={"stage": "analysis"},
            )
        total_nodes = len(node_map)
        successful_nodes = len(completed_nodes)
        failed_node_list = sorted(failed_nodes)
        final["execution_trace"] = {
            "node_timings": node_timings,
            "success_rate": {
                "successful_nodes": successful_nodes,
                "total_nodes": total_nodes,
                "ratio": round((successful_nodes / total_nodes), 3) if total_nodes > 0 else 0.0,
            },
            "failure_nodes": failed_node_list,
        }
        final["execution_events"] = execution_trace
        final["execution_meta"] = {
            "failed_nodes": failed_node_list,
            "levels": len(levels_to_run),
            "mode": "dag_parallel",
            "topological_levels": topo_levels,
            "execution_graph": execution_graph,
        }
        log_execution_trace(
            {
                "user_id": self.state.user_id,
                "context_id": self._context_id(),
                "execution_trace": final["execution_trace"],
                "execution_meta": final["execution_meta"],
            }
        )
        return final

    async def _run_full_flow(self) -> dict[str, Any]:
        # 自动识别可并行步骤：用户画像分析 + 选题分析
        can_parallelize_profile = self._contains_keywords("画像", "人群")
        can_parallelize_topic = self._contains_keywords("选题", "topic")

        if can_parallelize_profile and can_parallelize_topic:
            profile_task = self._execute_step(
                "profile_agent",
                self._derive_profile_from_query,
                self.state.query,
                context_key="profile",
            )
            topic_task = self._execute_step(
                "topic_agent",
                generate_topic_suggestions,
                self.state.query,
                context_key="topic",
            )
            profile_result, topic_result = await asyncio.gather(profile_task, topic_task)
        else:
            profile_result = await self._execute_step(
                "profile_agent",
                self._derive_profile_from_query,
                self.state.query,
                context_key="profile",
            )
            topic_result = await self._execute_step(
                "topic_agent",
                generate_topic_suggestions,
                self.state.query,
                context_key="topic",
            )

        topics = topic_result.get("topics", [])
        first_title = ""
        if isinstance(topics, list) and topics:
            first_title = str(topics[0].get("title", "")).strip()
        if not first_title:
            first_title = "提升互动率的内容策略"

        content_result = await self._execute_step(
            "content_agent",
            self._generate_content_by_mode,
            first_title,
            self.state.user_id,
            "full",
            context_key="content",
        )

        script = str(content_result.get("script", ""))
        tags = content_result.get("tags", [])
        views = 1200 + len(script) * 2
        likes = max(20, (len(tags) if isinstance(tags, list) else 3) * 12)
        comments = max(8, int(likes * 0.25))

        analysis_result = await self._execute_step(
            "analysis_agent",
            analyze_content_performance,
            views=views,
            likes=likes,
            comments=comments,
            context_key="analysis",
        )

        return {
            "profile": profile_result,
            "topic": topic_result,
            "content": content_result,
            "analysis": analysis_result,
        }
