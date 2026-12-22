"""数据库引擎、会话与声明式基类。"""
from __future__ import annotations

import os
from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


def _build_engine():
    settings = get_settings()
    url = settings.database_url

    if url.startswith("sqlite"):
        # 确保 SQLite 文件所在目录存在
        prefix = "sqlite+pysqlite:///"
        if url.startswith(prefix):
            path = url[len(prefix):]
            if path and path != ":memory:":
                directory = os.path.dirname(os.path.abspath(path))
                os.makedirs(directory, exist_ok=True)
        engine = create_engine(
            url,
            echo=False,
            future=True,
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _record):  # noqa: ANN001
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        return engine

    return create_engine(
        url,
        echo=False,
        future=True,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
    )


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：每请求一个会话，异常回滚、结束关闭。"""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def session_scope() -> Session:
    """脚本/后台任务使用：调用方负责 commit/rollback。"""
    return SessionLocal()


# 轻量迁移：为既有库补齐后续新增的列，避免引入 Alembic 的额外依赖。
# 仅做「列不存在则 ALTER TABLE ADD COLUMN」这一种最安全的变更。
_ADDITIVE_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "tasks": [
        ("is_deleted", "BOOLEAN NOT NULL DEFAULT 0"),
        ("deleted_at", "DATETIME"),
        ("deleted_by", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ],
    "launch_tasks": [
        ("is_deleted", "BOOLEAN NOT NULL DEFAULT 0"),
        ("deleted_at", "DATETIME"),
        ("deleted_by", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ],
    "deliverables": [
        ("is_deleted", "BOOLEAN NOT NULL DEFAULT 0"),
        ("deleted_at", "DATETIME"),
        ("deleted_by", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ],
    "meetings": [
        ("is_deleted", "BOOLEAN NOT NULL DEFAULT 0"),
        ("deleted_at", "DATETIME"),
        ("deleted_by", "VARCHAR(64) NOT NULL DEFAULT ''"),
    ],
    "commercial_milestones": [
        ("due_date", "DATE"),
    ],
    # 告警扫描引擎字段（v1.1）。历史行的新列一律留空，由扫描服务在首次扫描时回填。
    "alert_items": [
        ("fingerprint", "VARCHAR(160)"),
        ("rule_code", "VARCHAR(32)"),
        ("source_type", "VARCHAR(24)"),
        ("source_ref", "VARCHAR(32)"),
        ("node_date", "DATE"),
        ("days_delta", "INTEGER"),
        ("owner_role", "VARCHAR(16)"),
        ("severity", "VARCHAR(8) NOT NULL DEFAULT '中'"),
        ("status", "VARCHAR(16) NOT NULL DEFAULT '未处理'"),
        ("first_seen_at", "DATETIME"),
        ("last_seen_at", "DATETIME"),
        ("resolved_at", "DATETIME"),
        ("title_en", "VARCHAR(160)"),
        ("detail_en", "VARCHAR(255)"),
    ],
}

# 一次性数据修复：老库中 alert_items.level 沿用「红/黄」口径，与前端只认「高/中/低」
# 的渲染逻辑不匹配（全部落到灰色徽章），此处按新口径原地规范化。
_DATA_FIXES: list[tuple[str, str, dict[str, str]]] = [
    ("alert_items", "level", {"红": "高", "黄": "中"}),
]

# 一次性 SQL 数据修复（幂等：每条都带 WHERE 守卫，重复执行不产生副作用）。
# (表名, 说明, SQL)
_DATA_SQL_FIXES: list[tuple[str, str, str]] = [
    (
        "commercial_milestones",
        "backfill-due-date",
        "UPDATE commercial_milestones SET due_date = CASE code "
        "WHEN 'S1' THEN '2026-01-05' WHEN 'S2' THEN '2026-08-31' WHEN 'S3' THEN '2026-11-23' "
        "WHEN 'S4' THEN '2026-12-28' WHEN 'S5' THEN '2027-02-22' END "
        "WHERE due_date IS NULL",
    ),
    (
        "alert_items",
        "sync-legacy-severity",
        "UPDATE alert_items SET severity = level WHERE rule_code IS NULL",
    ),
]


def run_additive_migrations() -> list[str]:
    """补齐缺失列并执行一次性数据修复，返回实际执行的变更描述。幂等，可重复调用。"""
    from sqlalchemy import inspect, text

    applied: list[str] = []
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        for table, columns in _ADDITIVE_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns:
                if name in present:
                    continue
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                applied.append(f"{table}.{name}")

        for table, column, mapping in _DATA_FIXES:
            if table not in existing_tables:
                continue
            for old, new in mapping.items():
                result = conn.execute(
                    text(f"UPDATE {table} SET {column} = :new WHERE {column} = :old"),
                    {"new": new, "old": old},
                )
                if result.rowcount:
                    applied.append(f"data:{table}.{column} {old}->{new} ({result.rowcount})")

        for table, label, sql in _DATA_SQL_FIXES:
            if table not in existing_tables:
                continue
            result = conn.execute(text(sql))
            if result.rowcount:
                applied.append(f"data:{table}.{label} ({result.rowcount})")
    return applied

