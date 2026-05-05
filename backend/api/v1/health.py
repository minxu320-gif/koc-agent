"""v1 健康与依赖探测。"""
import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from config import llm_config_diagnostics
from services.db import ping_db
from services.llm.factory import get_llm_provider
from services.redis_client import ping_redis

router = APIRouter(prefix="/health", tags=["health"])


@router.get("")
async def health_v1():
    db_ok = await ping_db()
    redis_ok = await ping_redis()
    return {
        "api": "ok",
        "postgres": "ok" if db_ok else "unavailable",
        "redis": "ok" if redis_ok else "unavailable",
    }


def _llm_ping_sync() -> dict:
    prov = get_llm_provider()
    result = prov.generate(
        "Reply with exactly one word: pong",
        system="Output only the requested word, no punctuation.",
    )
    model = getattr(prov, "model", "")
    return {
        "provider": prov.provider_name,
        "model": model,
        "preview": (result.text or "")[:120],
    }


def _llm_config_hint(diag: dict[str, object]) -> str | None:
    resolved = str(diag.get("resolved_llm_provider") or "").strip().lower()
    proc = diag.get("process_env_LLM_PROVIDER")
    proc_l = str(proc).strip().lower() if proc is not None else None

    if not diag.get("env_file_exists"):
        return f"未找到 env 文件: {diag.get('env_file')}"

    # 常见原因：系统/用户/终端里设置了 LLM_PROVIDER=mock，优先级高于 .env
    if proc is not None and proc_l == "mock" and resolved == "mock":
        return (
            "检测到进程环境变量 LLM_PROVIDER=mock，会覆盖 backend/.env 中的 openai。"
            "请在本机「环境变量」或启动前终端里删除 LLM_PROVIDER，然后重启 uvicorn。"
        )

    if proc is not None and proc_l != resolved:
        return (
            "进程环境变量 LLM_PROVIDER 与当前解析结果不一致，请检查是否多处配置了 LLM_PROVIDER。"
        )

    if resolved == "mock" and not diag.get("openai_api_key_configured"):
        if diag.get("process_env_OPENAI_API_KEY_is_empty"):
            return (
                "进程里存在空的 OPENAI_API_KEY，会盖掉 .env。"
                "请在系统/Anaconda 环境变量中删除 OPENAI_API_KEY，或改为 load_dotenv 后已修复请重启 uvicorn。"
            )
        return (
            "当前仍为 mock：请确认 backend/.env 中 LLM_PROVIDER=openai 且已配置 OPENAI_API_KEY。"
        )

    return None


@router.get("/llm")
async def health_llm():
    """对当前 LLM 配置做一次最小请求，用于确认 Key / 网络 / 模型是否可用。"""
    diag = llm_config_diagnostics()
    hint = _llm_config_hint(diag)
    try:
        payload = await asyncio.to_thread(_llm_ping_sync)
        body: dict = {"llm": "ok", **payload, "diagnostics": diag}
        if hint:
            body["hint"] = hint
        return body
    except Exception as exc:
        err_body: dict = {
            "llm": "error",
            "detail": str(exc),
            "diagnostics": diag,
        }
        if hint:
            err_body["hint"] = hint
        return JSONResponse(status_code=503, content=err_body)
