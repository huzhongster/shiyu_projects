"""数据库引擎与会话。

SQLite 需要显式打开外键约束与 WAL，否则级联删除和外键完整性不生效。

连接池选型（这里踩过一个会段错误的坑）
--------------------------------------
FastAPI 的同步端点跑在线程池里，所以连 sqlite3 连接必须是「一线程一连接」：

* 文件库 -> NullPool：每个会话新建、用完即关，彻底杜绝跨线程复用。
* 内存库 -> StaticPool：内存库必须共享同一个连接，否则每个连接看到的是
  各自独立的空库（表都看不到）。

为什么不能用 StaticPool 跑文件库：StaticPool 会把**同一个
sqlite3.Connection 交给所有线程**，而 check_same_thread=False 又关掉了
Python 层的保护。两个并发请求同时在一个连接上 execute 时，SQLite 原生层
会直接踩内存 —— 表现是随机的错误响应（莫名的 401/404），严重时整进程
段错误退出。这是并发下最难查的一类故障，宁可多几次建连也不要共享。
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from app.core.config import settings

_connect_args: dict[str, object] = {}
_engine_kwargs: dict[str, object] = {
    "pool_pre_ping": True,
    "echo": settings.db_echo,
    "future": True,
}

if settings.is_sqlite:
    # SQLite 默认禁止跨线程复用连接，FastAPI 线程池需要放开
    _connect_args["check_same_thread"] = False
    _connect_args["timeout"] = 15

    _url = settings.sqlalchemy_url()
    # ":memory:" 或共享内存 URI 的情况必须共用一条连接
    _is_memory = ":memory:" in _url or "mode=memory" in _url
    _engine_kwargs["poolclass"] = StaticPool if _is_memory else NullPool
else:
    _engine_kwargs.update({"pool_size": 10, "max_overflow": 20, "pool_recycle": 1800})

engine: Engine = create_engine(
    settings.sqlalchemy_url(), connect_args=_connect_args, **_engine_kwargs
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record) -> None:  # pragma: no cover - 驱动回调
    if not settings.is_sqlite:
        return
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=15000")
    cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：每请求一个会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """脚本/后台任务用的上下文管理器，异常自动回滚。"""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except BaseException:
        # 用 BaseException 而非 Exception：连 SystemExit / KeyboardInterrupt
        # 也要先把事务回滚掉，避免留下半截写入
        db.rollback()
        raise
    finally:
        db.close()
