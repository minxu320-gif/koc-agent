"""选题辅助 API（与工作流 POST /workflow/run 解耦）。"""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi import HTTPException
from pydantic import BaseModel, Field

from services.hot_topic_generate import HotTopicLLMTimeoutError, generate_hot_topics

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/topic", tags=["topic"])


class HotTopicItem(BaseModel):
    title: str
    score: int = Field(ge=0, le=100)
    tags: list[str] = Field(default_factory=list)
    angle: str = ""


class GenerateTopicsResponse(BaseModel):
    topics: list[HotTopicItem]


@router.post("/generate", response_model=GenerateTopicsResponse)
def post_generate_topics() -> GenerateTopicsResponse:
    """同步生成热点选题（无 SSE）；依赖单次 call_llm 短超时。"""
    try:
        raw_list = generate_hot_topics()
    except HotTopicLLMTimeoutError as e:
        raise HTTPException(
            status_code=504,
            detail="热点选题生成超时，请稍后重试或检查网络与模型延迟。",
        ) from e
    except ValueError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception:
        logger.exception("post_generate_topics failed")
        raise HTTPException(status_code=500, detail="热点选题生成失败") from None

    items: list[HotTopicItem] = []
    for row in raw_list:
        try:
            items.append(
                HotTopicItem(
                    title=row["title"],
                    score=int(row["score"]),
                    tags=list(row.get("tags") or []),
                    angle=str(row.get("angle") or ""),
                )
            )
        except Exception:
            continue

    if not items:
        raise HTTPException(status_code=503, detail="未解析到有效选题")

    return GenerateTopicsResponse(topics=items)
