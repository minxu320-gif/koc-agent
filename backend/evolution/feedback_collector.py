"""Collect unified feedback from user/simulation/agent signals."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock
from typing import Any

from evolution.evaluator import infer_evaluation_stage, normalize_execution_stage, route_to_stage
from utils.workflow_context import get_expected_score_scope


class FeedbackCollector:
    def __init__(self) -> None:
        self._lock = Lock()
        self._store_file = Path(__file__).resolve().parent / "feedback_store.json"

    def _append(self, row: dict[str, Any]) -> None:
        with self._lock:
            data: list[dict[str, Any]] = []
            if self._store_file.exists():
                try:
                    parsed = json.loads(self._store_file.read_text(encoding="utf-8"))
                    if isinstance(parsed, list):
                        data = [item for item in parsed if isinstance(item, dict)]
                except Exception:
                    data = []
            data.append(row)
            self._store_file.parent.mkdir(parents=True, exist_ok=True)
            self._store_file.write_text(
                json.dumps(data[-1000:], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    @staticmethod
    def _safe_len(value: Any) -> int:
        if isinstance(value, list):
            return len(value)
        return 0

    @staticmethod
    def _clamp01(value: float) -> float:
        return max(0.0, min(1.0, float(value)))

    def _predict_click_rate(self, query: str, content: dict[str, Any], strategy: dict[str, Any]) -> float:
        title = str(content.get("title", "")).strip()
        script = str(content.get("script", "")).strip()
        strategy_name = str(strategy.get("selected_strategy", "")).strip().lower()

        query_len_score = min(1.0, len(query.strip()) / 30.0)
        title_len_score = min(1.0, len(title) / 24.0)
        hook_bonus = 0.12 if "?" in title or "？" in title else 0.0
        strategy_bonus = 0.08 if ("hook" in strategy_name or "opening" in strategy_name) else 0.0
        script_bonus = min(0.1, len(script) / 4000.0)
        pred = 0.25 + 0.25 * query_len_score + 0.2 * title_len_score + hook_bonus + strategy_bonus + script_bonus
        return self._clamp01(pred)

    def _estimate_completion_rate(self, script: str, success_ratio: float) -> float:
        length = len(script.strip())
        # 250~600 字默认视作较好完读长度
        if length <= 0:
            length_score = 0.2
        elif length < 250:
            length_score = 0.5 + (length / 250.0) * 0.3
        elif length <= 600:
            length_score = 0.85
        else:
            over = min(1.0, (length - 600) / 900.0)
            length_score = 0.85 - 0.35 * over
        value = 0.65 * self._clamp01(success_ratio) + 0.35 * self._clamp01(length_score)
        return self._clamp01(value)

    def collect(
        self,
        user_id: str,
        query: str,
        route: str,
        plan_graph: dict[str, Any],
        result: dict[str, Any],
        strategy: dict[str, Any],
        user_feedback: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        analysis = result.get("analysis") if isinstance(result, dict) else {}
        content = result.get("content") if isinstance(result, dict) else {}
        trace = result.get("execution_trace") if isinstance(result, dict) else {}

        success_ratio = float(
            ((trace or {}).get("success_rate", {}) or {}).get("ratio", 0.0)
            if isinstance(trace, dict)
            else 0.0
        )
        suggestion_count = self._safe_len((analysis or {}).get("suggestions", [])) if isinstance(analysis, dict) else 0
        topic_count = self._safe_len((result.get("topic", {}) or {}).get("topics", [])) if isinstance(result, dict) else 0
        script_length = len(str((content or {}).get("script", ""))) if isinstance(content, dict) else 0
        script = str((content or {}).get("script", "")) if isinstance(content, dict) else ""

        user_feedback_data = user_feedback if isinstance(user_feedback, dict) else {}
        likes = max(0.0, float(user_feedback_data.get("likes", 0.0) or 0.0))
        satisfaction = self._clamp01(float(user_feedback_data.get("satisfaction", 0.0) or 0.0))
        engagement = self._clamp01(0.5 * success_ratio + 0.3 * min(1.0, likes / 100.0) + 0.2 * satisfaction)
        we = result.get("workflow_evaluation") if isinstance(result.get("workflow_evaluation"), dict) else {}
        run_self = we.get("run_score")
        if run_self is not None:
            run_self_f = self._clamp01(float(run_self))
            engagement = self._clamp01(0.82 * engagement + 0.18 * run_self_f)
        click_rate = self._predict_click_rate(query=query, content=content if isinstance(content, dict) else {}, strategy=strategy)
        completion_rate = self._estimate_completion_rate(script=script, success_ratio=success_ratio)

        ev_blob = result.get("evaluation") if isinstance(result.get("evaluation"), dict) else {}
        rnorm = str(route or "full").strip().lower()
        inferred = (
            infer_evaluation_stage(result if isinstance(result, dict) else {}, route)
            if rnorm == "full"
            else route_to_stage(route)
        )
        exec_stage = normalize_execution_stage(ev_blob.get("stage") or inferred)

        strategy_payload = {
            "selected_strategy": str(strategy.get("selected_strategy", "")).strip(),
            "selection_mode": str(strategy.get("selection_mode", "")).strip(),
            "epsilon": float(strategy.get("epsilon", 0.0) or 0.0),
            "planner_hint": str(strategy.get("planner_hint", "")).strip(),
            "pattern": strategy.get("pattern", {}) if isinstance(strategy.get("pattern", {}), dict) else {},
            "stage": exec_stage,
        }
        content_id = str((plan_graph or {}).get("task_id", "")).strip() or f"content_{abs(hash((user_id, query, script_length))) % 1000000}"

        row: dict[str, Any] = {
            "content_id": content_id,
            "strategy": strategy_payload,
            "execution_stage": exec_stage,
            "metrics": {
                "engagement": engagement,
                "click_rate": click_rate,
                "completion_rate": completion_rate,
                **(
                    {"workflow_run_score": self._clamp01(float(we.get("run_score")))}
                    if isinstance(we, dict) and we.get("run_score") is not None
                    else {}
                ),
            },
            "timestamp": datetime.now(timezone.utc).isoformat(),
            # Extra context for debugging/training
            "user_id": user_id.strip() or "anonymous",
            "query": query.strip(),
            "route": route.strip(),
            "task_id": str((plan_graph or {}).get("task_id", "")).strip(),
            "sources": {
                "user_feedback": {
                    "likes": likes,
                    "satisfaction": satisfaction,
                },
                "simulation": {
                    "click_rate_prediction": click_rate,
                },
                "agent_result": {
                    "success_ratio": self._clamp01(success_ratio),
                },
                **(
                    {"workflow_evaluation": {"run_score": we.get("run_score"), "reasoning": we.get("reasoning")}}
                    if isinstance(we, dict) and we.get("run_score") is not None
                    else {}
                ),
            },
            "agent_features": {
                "suggestion_count": suggestion_count,
                "topic_count": topic_count,
                "script_length": script_length,
            },
        }
        if get_expected_score_scope() != "exploration":
            self._append(row)
        return row

    def record(
        self,
        result: dict[str, Any],
        user_id: str = "anonymous",
        query: str = "",
        route: str = "full",
        plan_graph: dict[str, Any] | None = None,
        strategy: dict[str, Any] | None = None,
        user_feedback: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compatibility API: feedback_collector.record(result)."""
        safe_result = result if isinstance(result, dict) else {}
        evolution_blob = safe_result.get("evolution", {}) if isinstance(safe_result.get("evolution", {}), dict) else {}
        selected_strategy = strategy if isinstance(strategy, dict) else {}
        if not selected_strategy:
            selected_strategy = (
                evolution_blob.get("policy_decision", {})
                if isinstance(evolution_blob.get("policy_decision", {}), dict)
                else {}
            )
        return self.collect(
            user_id=user_id,
            query=query,
            route=route,
            plan_graph=plan_graph or {},
            result=safe_result,
            strategy=selected_strategy,
            user_feedback=user_feedback,
        )


_COLLECTOR = FeedbackCollector()


def collect_feedback(
    user_id: str,
    query: str,
    route: str,
    plan_graph: dict[str, Any],
    result: dict[str, Any],
    strategy: dict[str, Any],
    user_feedback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _COLLECTOR.collect(
        user_id=user_id,
        query=query,
        route=route,
        plan_graph=plan_graph,
        result=result,
        strategy=strategy,
        user_feedback=user_feedback,
    )


def record_feedback(
    result: dict[str, Any],
    user_id: str = "anonymous",
    query: str = "",
    route: str = "full",
    plan_graph: dict[str, Any] | None = None,
    strategy: dict[str, Any] | None = None,
    user_feedback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _COLLECTOR.record(
        result=result,
        user_id=user_id,
        query=query,
        route=route,
        plan_graph=plan_graph,
        strategy=strategy,
        user_feedback=user_feedback,
    )
