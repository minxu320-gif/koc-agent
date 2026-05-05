"""发布工作台相关 API（与工作流主链路解耦）。"""

from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter
from fastapi import HTTPException
from fastapi import Query
from pydantic import BaseModel, Field, field_validator
from starlette.responses import StreamingResponse

from services.publish_comment_reply import generate_comment_reply
from services.publish_comments_generate import generate_publish_comments

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workflow/publish", tags=["publish"])

SSE_KEEPALIVE_INTERVAL_S = 12.0


def _sse_event(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


class GeneratePublishCommentsBody(BaseModel):
    content: str = Field(..., min_length=1, description="待预演的发布正文")

    @field_validator("content")
    @classmethod
    def strip_content(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("content 不能为空")
        return s


class PublishCommentItem(BaseModel):
    id: str
    role: str
    content: str


class GeneratePublishCommentsResponse(BaseModel):
    comments: list[PublishCommentItem]


@router.post("/comments/generate", response_model=GeneratePublishCommentsResponse)
def post_generate_publish_comments(body: GeneratePublishCommentsBody) -> GeneratePublishCommentsResponse:
    """根据正文生成 10 条多视角模拟评论（LLM + JSON 解析）。"""
    try:
        rows = generate_publish_comments(body.content)
    except TimeoutError as e:
        raise HTTPException(
            status_code=504,
            detail="模拟评论生成超时，请稍后重试或检查网络与模型延迟。",
        ) from e
    except ValueError as e:
        msg = str(e)
        if "content 不能为空" in msg:
            raise HTTPException(status_code=422, detail=msg) from e
        raise HTTPException(status_code=503, detail=msg) from e
    except Exception:
        logger.exception("post_generate_publish_comments failed")
        raise HTTPException(status_code=500, detail="模拟评论生成失败") from None

    items: list[PublishCommentItem] = []
    for row in rows:
        try:
            items.append(
                PublishCommentItem(
                    id=str(row["id"]),
                    role=str(row["role"]),
                    content=str(row["content"]),
                )
            )
        except Exception:
            continue

    if len(items) != 10:
        raise HTTPException(status_code=503, detail="未解析到 10 条有效评论")

    return GeneratePublishCommentsResponse(comments=items)


@router.get("/comments/stream")
async def stream_publish_comments(
    content: str = Query(..., min_length=1, description="待预演的发布正文（URL 编码）"),
) -> StreamingResponse:
    """SSE：在单次 LLM 生成完成后，逐条推送评论（含生成过程 keepalive，便于长耗时模型）。"""
    stripped = (content or "").strip()
    if not stripped:
        async def empty_gen() -> str:
            yield _sse_event({"step": "error", "data": {"detail": "content 不能为空"}})

        return StreamingResponse(
            empty_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    async def event_gen() -> str:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.run_in_executor(None, generate_publish_comments, stripped)
        while not fut.done():
            await asyncio.wait([fut], timeout=SSE_KEEPALIVE_INTERVAL_S)
            if fut.done():
                break
            yield ": keepalive\n\n"
        try:
            rows = await fut
        except TimeoutError:
            yield _sse_event(
                {
                    "step": "error",
                    "data": {"detail": "模拟评论生成超时，请稍后重试或检查网络与模型延迟。"},
                }
            )
            return
        except ValueError as e:
            msg = str(e)
            yield _sse_event({"step": "error", "data": {"detail": msg}})
            return
        except Exception:
            logger.exception("stream_publish_comments: generate_publish_comments failed")
            yield _sse_event({"step": "error", "data": {"detail": "模拟评论生成失败"}})
            return

        for row in rows:
            payload = {
                "id": str(row.get("id", "")),
                "role": str(row.get("role", "")),
                "content": str(row.get("content", "")),
            }
            yield _sse_event({"step": "comment", "data": payload})
            await asyncio.sleep(0.04)

        yield _sse_event({"step": "done", "data": {}})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class CommentReplyBody(BaseModel):
    """与前端约定字段名：comment、postContent。"""

    comment: str = Field(..., min_length=1, description="当前评论正文")
    postContent: str = Field(..., min_length=1, description="发布/原帖内容")

    @field_validator("comment")
    @classmethod
    def strip_comment(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("comment 不能为空")
        return s

    @field_validator("postContent")
    @classmethod
    def strip_post_content(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("postContent 不能为空")
        return s


class CommentReplyResponse(BaseModel):
    reply: str


@router.post("/comments/reply", response_model=CommentReplyResponse)
def post_comment_reply(body: CommentReplyBody) -> CommentReplyResponse:
    """针对单条评论生成「评论区用户」式纯文本回复（LLM 直出文本，封装为 JSON reply）。"""
    try:
        text = generate_comment_reply(comment=body.comment, post_content=body.postContent)
    except TimeoutError as e:
        raise HTTPException(
            status_code=504,
            detail="评论回复生成超时，请稍后重试或检查网络与模型延迟。",
        ) from e
    except ValueError as e:
        msg = str(e)
        if "不能为空" in msg:
            raise HTTPException(status_code=422, detail=msg) from e
        raise HTTPException(status_code=503, detail=msg) from e
    except Exception:
        logger.exception("post_comment_reply failed")
        raise HTTPException(status_code=500, detail="评论回复生成失败") from None

    if not text.strip():
        raise HTTPException(status_code=503, detail="回复内容为空")

    return CommentReplyResponse(reply=text.strip())
