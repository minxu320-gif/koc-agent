"""应用配置（环境变量）。"""
import logging
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

# 与「当前工作目录」无关，始终读取 backend/.env（避免在仓库根目录起 uvicorn 时误用默认 mock）
BACKEND_ROOT = Path(__file__).resolve().parent
ENV_FILE_PATH = BACKEND_ROOT / ".env"

_LOG = logging.getLogger(__name__)

# 与 LLM / OpenAI 兼容网关相关；逐行写入，避免 dotenv_values 在个别环境下解析异常
_LLM_DOTENV_KEYS = frozenset(
    {
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_TIMEOUT_SECONDS",
        "LLM_FALLBACK_TO_MOCK",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENAI_BASE_URL",
    }
)


def _apply_llm_keys_line_by_line(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        _LOG.warning("无法读取 .env: %s", exc)
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if key not in _LLM_DOTENV_KEYS:
            continue
        os.environ[key] = val.strip()


def _apply_backend_dotenv() -> None:
    """把 backend/.env 写进 os.environ；不覆盖进程里已有键（与 load_dotenv(override=False) 一致，避免污染 Docker 注入）。"""
    path = ENV_FILE_PATH
    if not path.is_file():
        return
    path_str = str(path.resolve())
    # 先逐行灌入 LLM 相关键（最稳），再交给 dotenv 处理其余变量
    _apply_llm_keys_line_by_line(path)
    pairs = dotenv_values(path_str, encoding="utf-8-sig")
    if pairs:
        for key, val in pairs.items():
            if not key or val is None:
                continue
            k = key.strip()
            if k in os.environ:
                continue
            os.environ[k] = val.strip() if isinstance(val, str) else val
    load_dotenv(path_str, override=False, encoding="utf-8-sig")
    # load_dotenv 后再灌一次，避免与 Conda 注入顺序冲突
    _apply_llm_keys_line_by_line(path)
    _LOG.info(
        "backend .env 已注入: LLM_PROVIDER=%r OPENAI_MODEL=%r key非空=%s",
        os.environ.get("LLM_PROVIDER"),
        os.environ.get("OPENAI_MODEL"),
        bool((os.environ.get("OPENAI_API_KEY") or "").strip()),
    )


def _apply_docker_database_url_lock() -> None:
    """容器内强锁 DATABASE_URL，覆盖 .env / 默认值，避免误连 127.0.0.1。"""
    if os.getenv("KOC_IN_DOCKER") == "1":
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://koc:koc@postgres:5432/koc_agent"


def _mask_database_url_for_log(url: str) -> str:
    """日志脱敏：保留 scheme 与用户占位，隐藏密码。"""
    if not url:
        return ""
    try:
        if "://" not in url:
            return url
        scheme, rest = url.split("://", 1)
        if "@" not in rest:
            return f"{scheme}://{rest}"
        auth, hostpart = rest.rsplit("@", 1)
        if ":" in auth:
            user, _pw = auth.split(":", 1)
            return f"{scheme}://{user}:***@{hostpart}"
        return f"{scheme}://***@{hostpart}"
    except Exception:
        return "<unparseable>"


_apply_backend_dotenv()
_apply_docker_database_url_lock()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # 显式 str，避免个别环境下 Path 未被正确交给 dotenv 解析
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8-sig",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # 须与 pydantic-settings 默认一致：init → env → dotenv → secrets。
        # 合并规则为「已累积 state 会盖过后续 source」，故 env 必须在 dotenv 之前，
        # 否则 .env 里的 DATABASE_URL 会盖过 Docker / shell 注入的进程环境变量。
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            file_secret_settings,
        )

    # 本机开发：127.0.0.1；Docker 内由 compose 注入 postgres/redis 主机名（勿在容器 .env 写 localhost 指代宿主机 DB）
    database_url: str = "postgresql+asyncpg://koc:koc@127.0.0.1:5432/koc_agent"
    redis_url: str = "redis://127.0.0.1:6379/0"
    llm_provider: str = "mock"
    llm_model: str = "mock-default"
    llm_timeout_seconds: int = 30
    # 为 True 时：初始化失败或请求失败会静默用 mock（易误以为 API 已生效）
    llm_fallback_to_mock: bool = False

    hunyuan_api_key: str = ""
    hunyuan_model: str = "hunyuan-pro"
    hunyuan_base_url: str = "https://api.hunyuan.tencent.com/v1/chat/completions"

    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1/chat/completions"

    dashscope_api_key: str = ""
    dashscope_model: str = "qwen-turbo"

    # 逗号分隔；公网部署时须包含浏览器实际打开前端的 Origin（协议+主机+端口），例如 http://82.156.5.250:3000
    cors_allow_origins: str = ""

    # SSE /workflow/stream：为 True 时打印 strategy_update 各子步耗时，并在事件 data 中附带 duration_ms（仅增强字段，不替换原 schema）
    debug_workflow: bool = False

    # Unified layered timeout controls (seconds)
    timeout_workflow_seconds: int = 75
    timeout_step_strategy_update_seconds: int = 30
    timeout_substep_memory_seconds: int = 8


settings = Settings()

_LOG.info("[ENV DEBUG] DATABASE_URL = %s", _mask_database_url_for_log(settings.database_url))


def log_database_url_runtime_hint() -> None:
    """启动时打一条非密钥提示，减少 localhost / postgres 主机混用排查成本。"""
    u = (settings.database_url or "").lower()
    if "@postgres:" in u or "://postgres:" in u:
        _LOG.info("DATABASE_URL 使用 Docker 内主机 postgres（compose 默认）。")
    elif "127.0.0.1" in u or "localhost" in u:
        _LOG.info("DATABASE_URL 使用本机回环地址（本机裸跑 / 端口映射调试）。")


def _peek_env_file_value(path: Path, key: str) -> str | None:
    prefix = f"{key}="
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(prefix):
            return line[len(prefix) :].strip() or None
    return None


def llm_config_diagnostics() -> dict[str, object]:
    """供 /health/llm 使用：不返回任何密钥，只用于排查为何仍落在 mock。"""
    key = settings.openai_api_key or ""
    oaik_env = os.environ.get("OPENAI_API_KEY")
    return {
        "env_file": str(ENV_FILE_PATH),
        "env_file_exists": ENV_FILE_PATH.is_file(),
        # pydantic-settings：进程环境变量优先于 .env，会覆盖 LLM_PROVIDER 等
        "process_env_LLM_PROVIDER": os.environ.get("LLM_PROVIDER"),
        "process_env_has_OPENAI_API_KEY": "OPENAI_API_KEY" in os.environ,
        "process_env_OPENAI_API_KEY_is_empty": bool(
            "OPENAI_API_KEY" in os.environ and not (oaik_env or "").strip()
        ),
        "resolved_llm_provider": settings.llm_provider,
        "resolved_openai_model": settings.openai_model,
        "resolved_openai_base_url": settings.openai_base_url,
        "openai_api_key_configured": bool(key.strip()),
        "llm_fallback_to_mock": settings.llm_fallback_to_mock,
        # 从磁盘直接解析一行，用于对比「文件里是 openai 但进程仍是 mock」
        "file_line_LLM_PROVIDER": _peek_env_file_value(ENV_FILE_PATH, "LLM_PROVIDER"),
    }
