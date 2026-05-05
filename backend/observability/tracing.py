"""Tracing helpers for workflow-level structured logs."""

from __future__ import annotations

import contextvars
import json
import logging
import time
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="")
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
workflow_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("workflow_id", default="")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def set_request_trace_context(
    *,
    trace_id: str | None = None,
    request_id: str | None = None,
    workflow_id: str | None = None,
) -> dict[str, contextvars.Token[str]]:
    rid = request_id or _new_id("req")
    tid = trace_id or rid
    wid = workflow_id or workflow_id_var.get() or ""
    return {
        "trace_id": trace_id_var.set(tid),
        "request_id": request_id_var.set(rid),
        "workflow_id": workflow_id_var.set(wid),
    }


def set_workflow_id(workflow_id: str | None = None) -> str:
    wid = workflow_id or _new_id("wf")
    workflow_id_var.set(wid)
    return wid


def reset_context(tokens: dict[str, contextvars.Token[str]]) -> None:
    workflow_id_var.reset(tokens["workflow_id"])
    request_id_var.reset(tokens["request_id"])
    trace_id_var.reset(tokens["trace_id"])


def get_trace_context() -> dict[str, str]:
    return {
        "trace_id": trace_id_var.get(),
        "request_id": request_id_var.get(),
        "workflow_id": workflow_id_var.get(),
    }


def log_step_event(
    logger: logging.Logger,
    *,
    step: str,
    status: str,
    duration_ms: float | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    payload: dict[str, Any] = {
        **get_trace_context(),
        "step": step,
        "status": status,
        "duration_ms": round(duration_ms, 3) if duration_ms is not None else 0,
    }
    if error:
        payload["error"] = error
    if extra:
        payload.update(extra)
    level = logging.ERROR if status == "error" else logging.INFO
    logger.log(level, json.dumps(payload, ensure_ascii=False))


def log_timeout_event(
    logger: logging.Logger,
    *,
    step: str,
    timeout_ms: float,
    duration_ms: float,
    backend: str,
    error: str = "timeout",
    extra: dict[str, Any] | None = None,
) -> None:
    payload: dict[str, Any] = {
        "timeout_ms": round(float(timeout_ms), 3),
        "backend": backend,
    }
    if extra:
        payload.update(extra)
    log_step_event(
        logger,
        step=step,
        status="error",
        duration_ms=duration_ms,
        error=error,
        extra=payload,
    )


@contextmanager
def trace_step(
    logger: logging.Logger,
    *,
    step: str,
    extra: dict[str, Any] | None = None,
):
    t0 = time.perf_counter()
    log_step_event(logger, step=step, status="start", extra=extra)
    try:
        yield
    except Exception as exc:
        log_step_event(
            logger,
            step=step,
            status="error",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            error=str(exc),
            extra=extra,
        )
        raise
    else:
        log_step_event(
            logger,
            step=step,
            status="end",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            extra=extra,
        )
