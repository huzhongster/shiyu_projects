# -*- coding: utf-8 -*-
"""db_schema — MySQL 建表 DDL 的统一真相源。

与 deepagent_plc/db_schema 的定位相同（DDL 单一真相源 + ``get_table_ddl(name)`` API），
但实现大幅简化：源项目走 ``skills/mysql-skill/schema/*.json → generated/*.sql`` 的
代码生成链；本项目 **DDL 直接手写在 ``db_schema/sql/*.sql``**，不经生成器，
理由是本项目只有 7 张表且无跨产线 schema 变体。

目录约定（相对本文件解析）::

    db_schema/sql/conversation.sql     conversation_archive
    db_schema/sql/usage.sql            llm_usage_log / llm_usage_daily
    db_schema/sql/ai_efficiency.sql    ai_efficiency_record / ai_efficiency_daily
    db_schema/sql/quality.sql          cc_capability_index / cc_spc_limits
    db_schema/sql/attachment.sql       cc_chat_attachment

用法::

    from db_schema import get_table_ddl, init_all_tables

    ddl = get_table_ddl("conversation_archive")   # 单条 CREATE TABLE 语句
    init_all_tables(conn)                         # 幂等建全部表
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("changcheng_plc.db_schema")

DB_SCHEMA_DIR = Path(__file__).resolve().parent
SQL_DIR = DB_SCHEMA_DIR / "sql"

# 表名 → 所属 SQL 文件（避免全目录扫描）
_TABLE_FILES: dict[str, str] = {
    "conversation_archive": "conversation.sql",
    "llm_usage_log": "usage.sql",
    "llm_usage_daily": "usage.sql",
    "ai_efficiency_record": "ai_efficiency.sql",
    "ai_efficiency_daily": "ai_efficiency.sql",
    "cc_capability_index": "quality.sql",
    "cc_spc_limits": "quality.sql",
    "cc_chat_attachment": "attachment.sql",
}

# 建表顺序（被引用的表在前；当前无外键，仅保持稳定顺序便于排查）
TABLE_ORDER: tuple[str, ...] = (
    "conversation_archive",
    "llm_usage_log",
    "llm_usage_daily",
    "ai_efficiency_record",
    "ai_efficiency_daily",
    "cc_capability_index",
    "cc_spc_limits",
    "cc_chat_attachment",
)

_cache: dict[str, str] = {}

_CREATE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\(",
    re.IGNORECASE,
)


def _split_statements(text: str) -> list[str]:
    """按分号切分 SQL 语句，忽略 ``-- `` 注释行。"""
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("--")]
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def _load_file_sql(filename: str) -> str:
    path = SQL_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"DDL 文件不存在: {path}")
    return path.read_text(encoding="utf-8")


def get_table_ddl(table_name: str) -> str:
    """返回单张表的 ``CREATE TABLE`` 语句（含结尾分号）。

    与源项目同签名：``db_archive`` 等模块在导入期调用本函数。
    """
    if table_name in _cache:
        return _cache[table_name]

    filename = _TABLE_FILES.get(table_name)
    if filename is None:
        # 兜底：未知表名时全目录扫描，便于新增表无需改本文件
        candidates = sorted(SQL_DIR.glob("*.sql"))
    else:
        candidates = [SQL_DIR / filename]

    for path in candidates:
        if not path.exists():
            continue
        for stmt in _split_statements(path.read_text(encoding="utf-8")):
            m = _CREATE_RE.search(stmt)
            if m and m.group(1).lower() == table_name.lower():
                ddl = stmt + ";"
                _cache[table_name] = ddl
                return ddl

    raise KeyError(
        f"未找到表 '{table_name}' 的 DDL。已知表: {', '.join(TABLE_ORDER)}；"
        f"DDL 目录: {SQL_DIR}"
    )


def list_tables() -> list[str]:
    """返回已知表名列表（按建表顺序）。"""
    return list(TABLE_ORDER)


def all_statements() -> list[tuple[str, str]]:
    """返回 [(表名, DDL), ...]，按建表顺序。"""
    return [(t, get_table_ddl(t)) for t in TABLE_ORDER]


def init_all_tables(conn: Any) -> dict[str, Any]:
    """在给定连接上幂等执行全部 DDL（不 commit，由调用方决定）。"""
    executed: list[str] = []
    failed: dict[str, str] = {}
    with conn.cursor() as cur:
        for table, ddl in all_statements():
            try:
                cur.execute(ddl)
                executed.append(table)
            except Exception as exc:  # noqa: BLE001
                failed[table] = f"{type(exc).__name__}: {exc}"
                logger.error("建表失败 | table=%s error=%s", table, exc)
    return {"executed": executed, "failed": failed}


# 建表后需要显式清理的结构性冗余：(表, 索引名, 理由)
# ``CREATE TABLE IF NOT EXISTS`` 只对**新建**表生效，已有表上的冗余索引不会
# 自己消失；不清理就多维护一棵没人用的索引树（写入放大 + 误导 EXPLAIN）。
_REDUNDANT_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("llm_usage_daily", "uk_date_user",
     "主键 (stat_date, user_id) 已经是同一个唯一约束，再建唯一索引重复"),
)


def prune_redundant_indexes(conn: Any) -> list[str]:
    """删除历史遗留的冗余索引（幂等，不 commit）。

    Returns:
        本次真正删掉的 ``"表名.索引名"`` 列表（已不存在则不计入）。
    """
    dropped: list[str] = []
    for table, index, reason in _REDUNDANT_INDEXES:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM information_schema.statistics "
                    "WHERE table_schema = DATABASE() "
                    "AND table_name = %s AND index_name = %s",
                    (table, index),
                )
                row = cur.fetchone()
                if not row or not row[0]:
                    continue
                cur.execute(f"ALTER TABLE `{table}` DROP INDEX `{index}`")
            dropped.append(f"{table}.{index}")
            logger.info("已删除冗余索引 %s.%s（%s）", table, index, reason)
        except Exception as exc:  # noqa: BLE001 —— 索引清理失败不应阻断启动
            logger.warning("删除冗余索引 %s.%s 失败（忽略）| %s: %s",
                           table, index, type(exc).__name__, exc)
    return dropped


def clear_cache() -> None:
    """清空 DDL 缓存（改 SQL 文件后热重载用）。"""
    _cache.clear()


__all__ = [
    "DB_SCHEMA_DIR",
    "SQL_DIR",
    "TABLE_ORDER",
    "get_table_ddl",
    "list_tables",
    "all_statements",
    "init_all_tables",
    "prune_redundant_indexes",
    "clear_cache",
]
__version__ = "1.0.0"
