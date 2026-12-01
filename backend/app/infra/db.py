"""数据访问基础设施：异步引擎、会话、事务边界、死锁重试。"""

from __future__ import annotations

import asyncio
import functools
import logging
import random
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any, TypeVar

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

T = TypeVar("T")

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_engine(url: str | None = None, **kwargs: Any) -> AsyncEngine:
    url = url or settings.database_url
    engine_kwargs: dict[str, Any] = {"echo": settings.db_echo, "future": True}
    if url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"timeout": 30}
    else:
        engine_kwargs.update(pool_size=settings.db_pool_size, pool_recycle=settings.db_pool_recycle,
                             pool_pre_ping=True)
    engine = create_async_engine(url, **engine_kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragma(dbapi_conn, _record):  # pragma: no cover
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    return engine


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False, autoflush=False)
    return _session_factory


def configure_engine(engine: AsyncEngine) -> None:
    """测试注入。"""
    global _engine, _session_factory
    _engine = engine
    _session_factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def dispose_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖：每请求一个会话。"""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


@asynccontextmanager
async def session_scope() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


# --------------------------------------------------------------------------- 事务
def is_deadlock(exc: BaseException) -> bool:
    code = getattr(exc, "args", [None])[0]
    if isinstance(code, int):
        return code in (1205, 1213)
    text = str(exc).lower()
    return "deadlock" in text or "lock wait timeout" in text


async def run_in_transaction(
    fn: Callable[..., Awaitable[T]],
    *args: Any,
    retries: int = 3,
    **kwargs: Any,
) -> T:
    """单服务方法 = 单事务；死锁自动重试（50/150/400ms）。"""
    backoff = [0.05, 0.15, 0.4]
    last_exc: BaseException | None = None
    for attempt in range(retries):
        try:
            return await fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if isinstance(exc, AppError) or not is_deadlock(exc) or attempt == retries - 1:
                raise
            await asyncio.sleep(backoff[attempt] + random.random() * 0.02)
    raise AppError(ErrorCode.DB_ERROR) from last_exc  # pragma: no cover


def transactional(func: Callable[..., Awaitable[T]]) -> Callable[..., Awaitable[T]]:
    """为 service 方法提供事务边界。

    约定：被装饰方法签名的第一个业务参数为 ``AsyncSession``（``self.session``）。
    有装饰器时由它提交/回滚；service 内部禁止手工 ``commit()``。
    """

    @functools.wraps(func)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> T:
        session: AsyncSession = self.session

        async def _call() -> T:
            try:
                result = await func(self, *args, **kwargs)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise

        return await run_in_transaction(_call)

    return wrapper
