"""Centralized debug observability store."""

from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from typing import Any

SYSTEM_OBSERVABILITY: dict[str, list[dict[str, Any]]] = {
    "memory_hits": [],
    "tool_calls": [],
    "agent_messages": [],
    "execution_trace": [],
}

_LOCK = Lock()
_MAX_ITEMS_PER_BUCKET = 500


def _push(bucket: str, payload: dict[str, Any]) -> None:
    if bucket not in SYSTEM_OBSERVABILITY:
        return
    item = {
        **payload,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _LOCK:
        SYSTEM_OBSERVABILITY[bucket].append(item)
        if len(SYSTEM_OBSERVABILITY[bucket]) > _MAX_ITEMS_PER_BUCKET:
            SYSTEM_OBSERVABILITY[bucket] = SYSTEM_OBSERVABILITY[bucket][-_MAX_ITEMS_PER_BUCKET:]


def log_memory_hit(payload: dict[str, Any]) -> None:
    _push("memory_hits", payload)


def log_tool_call(payload: dict[str, Any]) -> None:
    _push("tool_calls", payload)


def log_agent_message(payload: dict[str, Any]) -> None:
    _push("agent_messages", payload)


def log_execution_trace(payload: dict[str, Any]) -> None:
    _push("execution_trace", payload)


def snapshot_observability() -> dict[str, list[dict[str, Any]]]:
    with _LOCK:
        return {key: list(value) for key, value in SYSTEM_OBSERVABILITY.items()}

