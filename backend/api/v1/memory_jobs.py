"""Memory job queue APIs."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from memory.job_queue import enqueue_memory_job

router = APIRouter(prefix="/memory-jobs", tags=["memory-jobs"])


class MemoryJobEnqueueRequest(BaseModel):
    workflow_id: str = Field(default="", description="Workflow id for tracing and dedup")
    user_id: str = Field(default="anonymous")
    memory_type: str = Field(default="long_term")
    content: str = Field(..., min_length=1)
    tags: list[str] = Field(default_factory=list)
    embedding: list[float] | None = None
    importance_score: dict[str, float] | None = None
    idempotency_key: str = Field(default="", description="Optional custom dedup key")


@router.post("/enqueue")
async def enqueue_memory_job_api(payload: MemoryJobEnqueueRequest) -> dict[str, Any]:
    try:
        return await enqueue_memory_job(payload.model_dump())
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"enqueue memory job failed: {exc}") from exc
