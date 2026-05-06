"""KOC Agent — FastAPI 应用入口。"""
import asyncio
import logging
from contextlib import asynccontextmanager

# 须最先加载：注入 backend/.env，避免 api → agents → llm.factory 抢先 import settings 时环境未就绪
import config  # noqa: F401

from fastapi import FastAPI
from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.router import api_router
from config import log_database_url_runtime_hint, settings
from memory.job_queue import memory_worker_loop
from observability.tracing import reset_context, set_request_trace_context
from services.db import close_db, init_db, is_schema_initialized, ping_db
from services.redis_client import close_redis, get_redis, init_redis, ping_redis
from utils.db_health import wait_for_postgres_ready, wait_for_redis_ready


def _cors_explicit_origins() -> list[str]:
    raw = (settings.cors_allow_origins or "").strip()
    if not raw:
        return []
    return [p.strip() for p in raw.split(",") if p.strip()]

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s [%(name)s] %(message)s",
)
_boot_log = logging.getLogger("boot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_connect_ok = False
    app.state.db_schema_ok = False
    app.state.redis_ok = False

    _boot_log.info("[BOOT] starting lifespan")
    log_database_url_runtime_hint()

    if await wait_for_postgres_ready(settings.database_url):
        app.state.db_connect_ok = True
        _boot_log.info("[BOOT] DB READY (TCP)")
        await init_db()
        app.state.db_schema_ok = is_schema_initialized()
    else:
        _boot_log.warning("[BOOT] DB NOT READY — skipping init_db (degraded mode)")

    if await wait_for_redis_ready(settings.redis_url):
        _boot_log.info("[BOOT] REDIS READY (TCP)")
        await init_redis()
    else:
        _boot_log.warning("[BOOT] REDIS NOT READY — skipping init_redis (degraded mode)")
    app.state.redis_ok = get_redis() is not None

    stop_event = asyncio.Event()
    worker_task = asyncio.create_task(memory_worker_loop(stop_event))
    _boot_log.info("[BOOT] SYSTEM READY")
    yield
    stop_event.set()
    worker_task.cancel()
    try:
        await worker_task
    except asyncio.CancelledError:
        pass
    await close_redis()
    await close_db()


app = FastAPI(
    title="KOC Agent API",
    description="AI Agent 后端服务",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_explicit_origins(),
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api")


@app.middleware("http")
async def tracing_context_middleware(request: Request, call_next):
    tokens = set_request_trace_context(
        trace_id=request.headers.get("x-trace-id"),
        request_id=request.headers.get("x-request-id"),
        workflow_id=request.headers.get("x-workflow-id"),
    )
    try:
        response = await call_next(request)
        return response
    finally:
        reset_context(tokens)


@app.get("/health")
async def health():
    """进程存活探针（不依赖 DB，供 Docker / LB 在启动早期探测）。"""
    return {"status": "ok"}


@app.get("/health/db")
async def health_db():
    """PostgreSQL 连通性与 schema 初始化标记。"""
    ping = await ping_db()
    schema = is_schema_initialized()
    body = {
        "postgres": {
            "ping": ping,
            "schema_initialized": schema,
        }
    }
    if not ping or not schema:
        return JSONResponse(status_code=503, content=body)
    return body


@app.get("/health/full")
async def health_full():
    """DB + Redis + LLM 最小探测（用于联调；LLM 失败时整体 503）。"""
    import asyncio

    from api.v1.health import _llm_config_hint, _llm_ping_sync, llm_config_diagnostics

    db_ping = await ping_db()
    redis_ping = await ping_redis()
    diag = llm_config_diagnostics()
    hint = _llm_config_hint(diag)
    llm_block: dict = {"status": "unknown"}
    try:
        payload = await asyncio.to_thread(_llm_ping_sync)
        llm_block = {"status": "ok", **payload}
    except Exception as exc:
        llm_block = {"status": "error", "detail": str(exc)}
    if hint:
        llm_block["hint"] = hint

    body = {
        "postgres": {"ping": db_ping, "schema_initialized": is_schema_initialized()},
        "redis": {"ping": redis_ping},
        "llm": llm_block,
    }
    ok = db_ping and redis_ping and llm_block.get("status") == "ok"
    if ok:
        return body
    return JSONResponse(status_code=503, content=body)
