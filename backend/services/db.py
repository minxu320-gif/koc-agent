"""异步 PostgreSQL（SQLAlchemy）。"""
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from config import settings
from models.base import Base
from models import Analysis, Content, Topic, User  # noqa: F401

_LOG = logging.getLogger(__name__)

engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
)
SessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)

# create_all 是否成功（与 TCP 连通不同；降级启动时可能为 False）
schema_initialized: bool = False


async def init_db() -> None:
    """建表；失败时记录告警且不向外抛，便于进程以降级模式继续跑。"""
    global schema_initialized
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        schema_initialized = True
        _LOG.info("[BOOT] SQLAlchemy metadata.create_all completed")
    except Exception as exc:
        schema_initialized = False
        _LOG.warning("[BOOT] init_db failed — degraded mode (no schema init): %s", exc, exc_info=True)


async def close_db():
    await engine.dispose()


async def ping_db() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def is_schema_initialized() -> bool:
    return schema_initialized
