"""Persistent strategy memory for RL-lite updates."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class StrategyRecord:
    user_id: str
    strategy_id: str
    pattern: dict[str, str] = field(default_factory=dict)
    performance: dict[str, float] = field(default_factory=dict)
    value_estimate: float = 0.5
    avg_reward: float = 0.0
    trials: int = 0
    success_count: int = 0
    failure_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    last_updated: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        # Keep both the requested schema and RL-lite internal fields.
        perf = {
            "avg_score": round(float(self.performance.get("avg_score", self.avg_reward)), 6),
            "success_rate": round(float(self.performance.get("success_rate", 0.0)), 6),
        }
        return {
            "user_id": self.user_id,
            "strategy_id": self.strategy_id,
            "pattern": {
                "hook_type": str(self.pattern.get("hook_type", "")).strip(),
                "emotion": str(self.pattern.get("emotion", "")).strip(),
                "topic_category": str(self.pattern.get("topic_category", "")).strip(),
            },
            "performance": perf,
            "value_estimate": round(float(self.value_estimate), 6),
            "avg_reward": round(float(self.avg_reward), 6),
            "trials": int(self.trials),
            "success_count": int(self.success_count),
            "failure_count": int(self.failure_count),
            "metadata": self.metadata,
            "last_updated": self.last_updated,
        }


class StrategyMemory:
    """Thread-safe persistent strategy table."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._store_file = Path(__file__).resolve().parent / "strategy_store.json"
        self._records: dict[str, StrategyRecord] = {}
        self._load_from_disk()

    @staticmethod
    def _key(user_id: str, strategy_id: str) -> str:
        return f"{user_id}::{strategy_id}"

    @staticmethod
    def _normalize_pattern(pattern: dict[str, Any] | None = None) -> dict[str, str]:
        source = pattern if isinstance(pattern, dict) else {}
        return {
            "hook_type": str(source.get("hook_type", "")).strip(),
            "emotion": str(source.get("emotion", "")).strip(),
            "topic_category": str(source.get("topic_category", "")).strip(),
        }

    def _load_from_disk(self) -> None:
        with self._lock:
            if not self._store_file.exists():
                return
            try:
                data = json.loads(self._store_file.read_text(encoding="utf-8"))
                if not isinstance(data, list):
                    return
                restored: dict[str, StrategyRecord] = {}
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    user_id = str(item.get("user_id", "")).strip()
                    strategy_id = str(item.get("strategy_id", "")).strip()
                    if not user_id or not strategy_id:
                        continue
                    record = StrategyRecord(
                        user_id=user_id,
                        strategy_id=strategy_id,
                        pattern=self._normalize_pattern(item.get("pattern", {})),
                        performance={
                            "avg_score": float((item.get("performance", {}) or {}).get("avg_score", item.get("avg_reward", 0.0))),
                            "success_rate": float((item.get("performance", {}) or {}).get("success_rate", 0.0)),
                        },
                        value_estimate=float(item.get("value_estimate", 0.5)),
                        avg_reward=float(item.get("avg_reward", 0.0)),
                        trials=int(item.get("trials", 0)),
                        success_count=int(item.get("success_count", 0)),
                        failure_count=int(item.get("failure_count", 0)),
                        metadata=item.get("metadata", {}) if isinstance(item.get("metadata"), dict) else {},
                        last_updated=str(item.get("last_updated", "")).strip() or _now_iso(),
                    )
                    restored[self._key(user_id, strategy_id)] = record
                self._records = restored
            except Exception:
                self._records = {}

    def _persist_locked(self) -> None:
        payload = [record.to_dict() for record in self._records.values()]
        self._store_file.parent.mkdir(parents=True, exist_ok=True)
        self._store_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def ensure(
        self,
        user_id: str,
        strategy_id: str,
        metadata: dict[str, Any] | None = None,
        pattern: dict[str, Any] | None = None,
    ) -> StrategyRecord:
        uid = user_id.strip() or "anonymous"
        sid = strategy_id.strip()
        key = self._key(uid, sid)
        with self._lock:
            if key not in self._records:
                self._records[key] = StrategyRecord(
                    user_id=uid,
                    strategy_id=sid,
                    pattern=self._normalize_pattern(pattern),
                    performance={"avg_score": 0.0, "success_rate": 0.0},
                    metadata=metadata or {},
                )
                self._persist_locked()
            elif pattern:
                rec = self._records[key]
                rec.pattern = self._normalize_pattern(pattern)
                rec.last_updated = _now_iso()
                self._persist_locked()
            return self._records[key]

    def list_by_user(self, user_id: str) -> list[dict[str, Any]]:
        uid = user_id.strip() or "anonymous"
        with self._lock:
            rows = [rec.to_dict() for rec in self._records.values() if rec.user_id == uid]
        rows.sort(
            key=lambda x: (
                float((x.get("performance", {}) or {}).get("avg_score", 0.0)),
                float((x.get("performance", {}) or {}).get("success_rate", 0.0)),
                float(x.get("value_estimate", 0.0)),
            ),
            reverse=True,
        )
        return rows

    def update_with_reward(
        self,
        user_id: str,
        strategy_id: str,
        reward: float,
        success: bool,
        alpha: float = 0.2,
        pattern: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        uid = user_id.strip() or "anonymous"
        sid = strategy_id.strip()
        key = self._key(uid, sid)
        with self._lock:
            rec = self._records.get(key)
            if rec is None:
                rec = StrategyRecord(
                    user_id=uid,
                    strategy_id=sid,
                    pattern=self._normalize_pattern(pattern),
                    performance={"avg_score": 0.0, "success_rate": 0.0},
                )
                self._records[key] = rec
            elif pattern:
                rec.pattern = self._normalize_pattern(pattern)

            prev_trials = rec.trials
            rec.trials += 1
            rec.success_count += 1 if success else 0
            rec.failure_count += 0 if success else 1
            rec.avg_reward = ((rec.avg_reward * prev_trials) + reward) / max(1, rec.trials)
            lr = max(0.01, min(1.0, alpha))
            rec.value_estimate = rec.value_estimate + lr * (reward - rec.value_estimate)
            rec.value_estimate = max(0.0, min(1.0, rec.value_estimate))
            rec.performance = {
                "avg_score": rec.avg_reward,
                "success_rate": (rec.success_count / rec.trials) if rec.trials > 0 else 0.0,
            }
            rec.last_updated = _now_iso()

            self._persist_locked()
            return rec.to_dict()


_MEMORY = StrategyMemory()


def get_strategy_memory() -> StrategyMemory:
    return _MEMORY
