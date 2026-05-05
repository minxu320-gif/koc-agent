"""v1 Agent 接口。"""

from fastapi import APIRouter
from pydantic import BaseModel, Field

from agents.analysis_agent import analyze_content_performance
from agents.content_agent import generate_content_by_topic
from agents.topic_agent import generate_topic_suggestions

router = APIRouter(tags=["agents"])


class TopicRequest(BaseModel):
    profile: str = Field(..., min_length=1, description="用户画像")


class ContentRequest(BaseModel):
    title: str = Field(..., min_length=1, description="选题标题")


class AnalysisRequest(BaseModel):
    views: int = Field(..., ge=0, description="播放量")
    likes: int = Field(..., ge=0, description="点赞数")
    comments: int = Field(..., ge=0, description="评论数")


class ProfileAnalysisResponse(BaseModel):
    core_audience: str
    primary_pain_points: list[str]
    content_tone: str
    growth_goal: str


class TopicItemResponse(BaseModel):
    title: str
    reason: str
    hook: str
    content_angle: str | None = None
    distribution_tip: str | None = None


class GrowthStrategyResponse(BaseModel):
    name: str
    action: str
    metric: str


class TopicResponse(BaseModel):
    profile_analysis: ProfileAnalysisResponse
    topics: list[TopicItemResponse]
    growth_strategies: list[GrowthStrategyResponse]


@router.post("/topic", response_model=TopicResponse)
async def create_topics(payload: TopicRequest):
    return generate_topic_suggestions(payload.profile)


@router.post("/content")
async def create_content(payload: ContentRequest):
    return generate_content_by_topic(payload.title)


@router.post("/analysis")
async def create_analysis(payload: AnalysisRequest):
    return analyze_content_performance(
        views=payload.views,
        likes=payload.likes,
        comments=payload.comments,
    )

