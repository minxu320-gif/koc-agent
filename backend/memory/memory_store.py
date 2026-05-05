"""Memory system for cross-request agent context."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
import json
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

MemoryType = str  # short_term | long_term | semantic


@dataclass
class MemoryRecord:
    user_id: str
    memory_type: MemoryType
    content: str
    embedding: list[float] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    importance_score: dict[str, float] = field(
        default_factory=lambda: {"engagement": 0.0, "recency": 0.0, "success_rate": 0.0}
    )
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    memory_id: str = field(default_factory=lambda: f"mem_{uuid4().hex[:12]}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "memory_id": self.memory_id,
            "user_id": self.user_id,
            "memory_type": self.memory_type,
            "content": self.content,
            "embedding": self.embedding,
            "tags": self.tags,
            "importance_score": self.importance_score,
            "created_at": self.created_at,
        }


class MemoryStore:
    """Thread-safe in-memory store for short/long/semantic memory."""

    def __init__(self) -> None:
        self._records: list[MemoryRecord] = []
        self._lock = Lock()
        self._store_file = Path(__file__).resolve().parent / "memory_store.json"
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        with self._lock:
            if not self._store_file.exists():
                return
            try:
                raw = self._store_file.read_text(encoding="utf-8")
                data = json.loads(raw)
                if not isinstance(data, list):
                    return
                restored: list[MemoryRecord] = []
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    restored.append(
                        MemoryRecord(
                            user_id=str(item.get("user_id", "")).strip(),
                            memory_type=str(item.get("memory_type", "")).strip(),
                            content=str(item.get("content", "")).strip(),
                            embedding=[float(x) for x in item.get("embedding", []) if isinstance(x, (int, float))],
                            tags=[str(t).strip() for t in item.get("tags", []) if str(t).strip()],
                            importance_score={
                                "engagement": float(item.get("importance_score", {}).get("engagement", 0.0)),
                                "recency": float(item.get("importance_score", {}).get("recency", 0.0)),
                                "success_rate": float(item.get("importance_score", {}).get("success_rate", 0.0)),
                            },
                            created_at=str(item.get("created_at", "")).strip() or datetime.now(timezone.utc).isoformat(),
                            memory_id=str(item.get("memory_id", "")).strip() or f"mem_{uuid4().hex[:12]}",
                        )
                    )
                self._records = restored
            except Exception:
                # keep service available even if disk file is malformed
                self._records = []

    def _persist_to_disk_locked(self) -> None:
        payload = [record.to_dict() for record in self._records]
        self._store_file.parent.mkdir(parents=True, exist_ok=True)
        self._store_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def add_memory(
        self,
        user_id: str,
        memory_type: MemoryType,
        content: str,
        embedding: list[float] | None = None,
        tags: list[str] | None = None,
        importance_score: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        score = importance_score or {"engagement": 0.0, "recency": 0.0, "success_rate": 0.0}
        record = MemoryRecord(
            user_id=user_id.strip(),
            memory_type=memory_type.strip(),
            content=content.strip(),
            embedding=embedding or [],
            tags=[t.strip() for t in (tags or []) if t.strip()],
            importance_score={
                "engagement": float(max(0.0, min(1.0, score.get("engagement", 0.0)))),
                "recency": float(max(0.0, min(1.0, score.get("recency", 0.0)))),
                "success_rate": float(max(0.0, min(1.0, score.get("success_rate", 0.0)))),
            },
        )
        with self._lock:
            self._records.append(record)
            self._persist_to_disk_locked()
        return record.to_dict()

    def list_by_user(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        uid = user_id.strip()
        with self._lock:
            matched = [r.to_dict() for r in self._records if r.user_id == uid]
        return matched[-max(1, limit) :]

    def list_by_type(
        self,
        user_id: str,
        memory_type: MemoryType,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        uid = user_id.strip()
        mtype = memory_type.strip()
        with self._lock:
            matched = [r.to_dict() for r in self._records if r.user_id == uid and r.memory_type == mtype]
        return matched[-max(1, limit) :]

    def search_by_tags(
        self,
        user_id: str,
        tags: list[str],
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        uid = user_id.strip()
        wanted = {t.strip() for t in tags if t.strip()}
        if not wanted:
            return []
        with self._lock:
            matched = [
                r.to_dict()
                for r in self._records
                if r.user_id == uid and wanted.intersection(set(r.tags))
            ]
        return matched[-max(1, limit) :]

    def semantic_search(
        self,
        user_id: str,
        query_embedding: list[float],
        limit: int = 10,
        min_similarity: float = 0.2,
    ) -> list[dict[str, Any]]:
        uid = user_id.strip()
        if not query_embedding:
            return []

        with self._lock:
            candidates = [r for r in self._records if r.user_id == uid and r.embedding]

        scored: list[tuple[float, MemoryRecord]] = []
        for record in candidates:
            similarity = _cosine_similarity(query_embedding, record.embedding)
            if similarity >= min_similarity:
                scored.append((similarity, record))

        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[: max(1, limit)]
        return [
            {**record.to_dict(), "similarity": round(score, 4)}
            for score, record in top
        ]

    def clear_user_memory(self, user_id: str) -> int:
        uid = user_id.strip()
        with self._lock:
            before = len(self._records)
            self._records = [r for r in self._records if r.user_id != uid]
            self._persist_to_disk_locked()
            return before - len(self._records)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)

