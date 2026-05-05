"""API v1。"""
from fastapi import APIRouter

from api.v1 import agents, health, memory_jobs, publish, topic, trending, workflow

router = APIRouter()
router.include_router(health.router)
router.include_router(agents.router)
router.include_router(workflow.router)
router.include_router(topic.router)
router.include_router(publish.router)
router.include_router(trending.router)
router.include_router(memory_jobs.router)
