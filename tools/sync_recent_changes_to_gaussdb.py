#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把近期预警工单/报警/巡检/拧紧根因/供应商画像相关表从 MySQL dump 后同步到 GaussDB。

适用范围
--------
只处理最近一次数据库变更涉及的业务表（默认清单见 ``DEFAULT_TABLES``），
不是整库迁移。流程分两段，也可以一条命令完成：

1. **dump**：从 MySQL 归档库读取指定表的 ``SHOW CREATE TABLE`` 与数据，
   生成与 ``tools/migrate_to_gaussdb.py`` 兼容的产物目录：
   ``manifest.json`` + ``SHA256SUMS`` + ``<schema>/<table>.jsonl.gz`` + ``_schema.sql``；
2. **load**：把产物导入 GaussDB(M 兼容)：
   - 目标表不存在时按翻译后的 DDL 建表、补索引/注释；
   - 目标表已存在时按源表结构补齐**新增列**、**新增索引**，已存在列类型不一致只告警不改表；
   - 默认使用 ``INSERT ... ON DUPLICATE KEY UPDATE`` 幂等 upsert，支持重复执行；
     若 GaussDB 对多唯一键冲突报 23505，自动回滚该表并改走逐行匹配
     （先唯一索引、再主键）的 UPDATE/INSERT 合并；
   - ``--truncate`` 可改为先清空选中表再普通 INSERT；
   - 写入后按真实自增列重置 ``AUTO_INCREMENT`` 计数器；
   - ``--verify`` 按 manifest 行数核对目标 ``COUNT(*)``。

用法
----
::

    # 只看 MySQL 行数和计划（不写文件、不连 GaussDB、不询问目标密码）
    python tools/sync_recent_changes_to_gaussdb.py --dump-only --dry-run

    # MySQL 侧先打包，之后可把 dump 目录拷到 GaussDB 侧再 load
    python tools/sync_recent_changes_to_gaussdb.py --dump-only --dump-dir db_dump/recent_changes
    python tools/sync_recent_changes_to_gaussdb.py --load-only --dump-dir db_dump/recent_changes --dry-run
    python tools/sync_recent_changes_to_gaussdb.py --load-only --dump-dir db_dump/recent_changes

    # 一条命令 dump + load（默认）
    python tools/sync_recent_changes_to_gaussdb.py \
        --host 10.120.35.2 --port 8000 --user root --db jac_paint_agent

    # 只迁移指定表；GaussDB 目标已存在旧表时自动补列/补索引
    python tools/sync_recent_changes_to_gaussdb.py --tables jac_warning_ticket,jac_warning_action

    # 精确镜像（会清空选中表，慎用）
    python tools/sync_recent_changes_to_gaussdb.py --load-only --dump-dir db_dump/recent_changes --truncate

    # 只读 schema 检查（不写数据/DDL，发现缺口返回非 0）
    python tools/sync_recent_changes_to_gaussdb.py --load-only --check-schema --dump-dir db_dump/recent_changes

注意事项
--------
* **目标库名默认是 ``jac_paint_agent``**；需要旧库时显式传 ``--db jac_paint``。
* 目标 GaussDB 默认连接已写死在脚本顶部（生产库 ``10.120.35.2:8000`` / root /
  ``jac_paint_agent`` / schema ``jac_paint_agent``），命令行参数显式传入时可覆盖。
* 本脚本是**独立单文件工具**：不导入、也不读取项目内其他文件（不依赖
  ``core.db_driver`` / ``migrate_to_gaussdb.py`` / ``db_schema`` / ``gaussdb_sql_compat.py``），
  运行只需要 Python 标准库；真正连接数据库时再使用 ``pymysql``（源 MySQL）或
  ``psycopg2``（目标 GaussDB）。
* 源 MySQL 默认连接本机 ``127.0.0.1:3306`` 的 ``jac_paint_agent``，
  可用 ``--src-host/--src-port/--src-user/--src-password`` 覆盖。
* 数据写入默认是 upsert，**不会删除**目标表中源库没有的行；需要完全一致快照请加
  ``--truncate``。执行前建议停止源库写入或至少避开业务写入窗口。
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import math
import os
import re
import sys
import types
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]


SOURCE_KEY = "archive_mysql"
SOURCE_DB = "jac_paint_agent"
# 生产 GaussDB 连接配置（按需修改此处即可；CLI 参数仍可临时覆盖）
DEFAULT_GAUSS_HOST = "10.120.35.2"
DEFAULT_GAUSS_PORT = 8000
DEFAULT_GAUSS_USER = "root"
DEFAULT_GAUSS_PASSWORD = "Jqjt@2024"
DEFAULT_TARGET_DB = "jac_paint_agent"
DEFAULT_TARGET_SCHEMA = "jac_paint_agent"
DEFAULT_ADMIN_DB = os.environ.get("JAC_GAUSSDB_ADMIN_DB", "postgres")

# 源 MySQL 默认连接本机开发库（独立运行时不读取 config/db_config.json）
DEFAULT_SOURCE_HOST = "127.0.0.1"
DEFAULT_SOURCE_PORT = 3306
DEFAULT_SOURCE_USER = "root"
DEFAULT_SOURCE_PASSWORD = "123456"

DUMP_FORMAT = 1
MANIFEST_FORMAT = DUMP_FORMAT
MANIFEST_NAME = "manifest.json"
PLACEHOLDER = "%s"
_SQLSTATE_UNKNOWN = "unknown"

#: 软删表「仅活跃行唯一」索引：(表名, 业务键列, 新部分唯一索引名, 旧严格唯一索引名)
ACTIVE_UNIQUE_INDEXES: tuple[tuple[str, str, str, str], ...] = (
    ("jac_conversation", "thread_id",
     "jac_conversation_uk_thread_active", "jac_conversation_uk_thread_id"),
    ("jac_pfmea_record", "fm_id",
     "jac_pfmea_record_uk_fm_active", "jac_pfmea_record_uk_fm_id"),
)

#: 软删表「仅活跃行唯一」索引：(表名 → (业务键列, 新部分唯一索引名, 旧严格唯一索引名))
_ACTIVE_UNIQUE_BY_TABLE: dict[str, tuple[str, str, str]] = {
    table: (key_col, active_name, legacy_name)
    for table, key_col, active_name, legacy_name in ACTIVE_UNIQUE_INDEXES
}

#: 近期变更涉及的归档表（按依赖顺序；写数据时按此顺序处理）。
DEFAULT_TABLES: tuple[str, ...] = (
    # 责任人/通知需要的用户信息
    "jac_user",
    # 巡检计划/批次/报警实例（涂装真实告警范围依赖 run_id 关联）
    "jac_inspect_task",
    "jac_inspect_run",
    "jac_alarm_event",
    # 派单目标与整改闭环校验依赖
    "jac_rectify_ticket",
    "jac_rectify_event",
    # 责任人规则与区域静默
    "jac_warning_owner_rule",
    "jac_area_silence",
    # PF-01 非生产窗口与生产日历手动覆盖
    "jac_equipment_nonprod_window",
    "jac_production_calendar_override",
    # 涂装预警工单/流水
    "jac_warning_ticket",
    "jac_warning_action",
    # 其他业务域预警工单/流水
    "jac_tightening_warning_ticket",
    "jac_tightening_warning_action",
    "jac_supplier_warning_ticket",
    "jac_supplier_warning_action",
    "jac_rectify_warning_ticket",
    "jac_rectify_warning_action",
    # 统一通知发件箱
    "jac_notify_outbox",
    # 全量供应商五维画像快照（upstream_etl 预计算落库）
    "jac_supplier_profile_snapshot",
    # 拧紧感知/同步/结果/查询预算/异常关联/根因分析
    "jac_tightening_identity_snapshot",
    "jac_tightening_sync_state",
    "jac_tightening_result_snapshot",
    "jac_tightening_program_limit_snapshot",
    "jac_tightening_query_audit",
    "jac_toolsnet_budget",
    "jac_tightening_anomaly",
    "jac_tightening_correlation",
    "jac_tightening_rootcause_analysis",
)

_CREATE_COL_RE = re.compile(r"^`([^`]+)`\s+(.+)$")
_CREATE_INDEX_RE = re.compile(
    r"(?is)^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:`([^`]+)`|([A-Za-z0-9_]+))\s+ON\s+"
)


def _split_tables(raw: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for token in str(raw or "").split(","):
        name = token.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def resolve_tables(raw: str = "") -> list[str]:
    """解析 ``--tables``；为空时使用默认清单（去重、保持顺序）。"""
    names = _split_tables(raw) if str(raw or "").strip() else list(DEFAULT_TABLES)
    if not names:
        raise SystemExit("--tables 不能为空")
    return names


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="近期预警/拧紧/供应商画像变更表 MySQL → GaussDB 同步（dump 后幂等导入）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("注意事项")[0],
    )
    m = p.add_argument_group("动作")
    m.add_argument("--dump-only", action="store_true", help="只从 MySQL 导出，不连 GaussDB")
    m.add_argument("--load-only", action="store_true", help="只把已有 dump 目录导入 GaussDB")
    m.add_argument("--dump-dir", default="", metavar="DIR",
                   help="dump 产物目录；未指定且执行 dump 时使用 db_dump/recent_changes_<时间戳>")
    m.add_argument("--dry-run", action="store_true",
                   help="只检查/打印计划，不写文件、不写 GaussDB、不询问目标密码")
    m.add_argument("--truncate", action="store_true",
                   help="写入前清空选中的目标表（目标表其他行会被删除）")
    m.add_argument("--verify", action="store_true",
                   help="写入后按 manifest 行数核对目标 COUNT(*)")
    m.add_argument("--check-schema", action="store_true",
                   help="只读检查目标 GaussDB 缺表/缺列/缺索引（不写数据、不执行 DDL），"
                        "需配合 --load-only --dump-dir ")

    g = p.add_argument_group("目标库（GaussDB）")
    g.add_argument("--host", default=DEFAULT_GAUSS_HOST,
                   help=f"目标 GaussDB 地址；默认写死 {DEFAULT_GAUSS_HOST}")
    g.add_argument("--port", type=int, default=DEFAULT_GAUSS_PORT,
                   help=f"目标 GaussDB 端口；默认写死 {DEFAULT_GAUSS_PORT}")
    g.add_argument("--user", default=DEFAULT_GAUSS_USER,
                   help=f"目标 GaussDB 用户；默认写死 {DEFAULT_GAUSS_USER}")
    g.add_argument("--password", default=DEFAULT_GAUSS_PASSWORD,
                   help="目标 GaussDB 口令；默认使用脚本内写死的生产口令")
    g.add_argument("--db", default=DEFAULT_TARGET_DB,
                   help=f"目标数据库名；默认写死 {DEFAULT_TARGET_DB}")
    g.add_argument("--schema", default=DEFAULT_TARGET_SCHEMA,
                   help=f"归档表目标 schema；默认写死 {DEFAULT_TARGET_SCHEMA}")
    g.add_argument("--admin-db", default=DEFAULT_ADMIN_DB)
    g.add_argument("--timeout-ms", type=int,
                   default=int(os.environ.get("JAC_GAUSSDB_TIMEOUT_MS", "600000")))

    s = p.add_argument_group("源库（MySQL）")
    s.add_argument("--src-host", default="")
    s.add_argument("--src-port", type=int, default=0)
    s.add_argument("--src-user", default="")
    s.add_argument("--src-password", default=None)

    e = p.add_argument_group("执行选项")
    e.add_argument("--tables", default="",
                   help="逗号分隔表名；覆盖默认近期变更表清单")
    e.add_argument("--batch", type=int, default=1000, help="读写每批行数（默认 1000）")
    e.add_argument("--keep-going", action="store_true", help="单表失败继续处理其他表")
    e.add_argument("--verbose", "-v", action="store_true")
    return p.parse_args(argv)


# ===========================================================================
# 内联基础能力（不依赖项目内其他模块；仅真正连库时懒加载 pymysql/psycopg2）
# ===========================================================================
_GAUSS_COLUMNS_SQL = (
    "SELECT a.attname AS name, "
    "format_type(a.atttypid, a.atttypmod) AS type, "
    "CASE WHEN a.attnotnull THEN 'NO' ELSE 'YES' END AS nullable, "
    "pg_get_expr(d.adbin, d.adrelid) AS default_value, "
    "COALESCE(col_description(c.oid, a.attnum), '') AS comment, "
    "CASE WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index pki "
    "                    WHERE pki.indrelid = c.oid AND pki.indisprimary "
    "                      AND a.attnum = ANY(pki.indkey)) THEN 'PRI' "
    "     WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index uki "
    "                    WHERE uki.indrelid = c.oid AND uki.indisunique "
    "                      AND a.attnum = uki.indkey[0]) THEN 'UNI' "
    "     WHEN EXISTS (SELECT 1 FROM pg_catalog.pg_index mki "
    "                    WHERE mki.indrelid = c.oid "
    "                      AND a.attnum = mki.indkey[0]) THEN 'MUL' "
    "     ELSE '' END AS col_key "
    "FROM pg_catalog.pg_attribute a "
    "JOIN pg_catalog.pg_class c ON c.oid = a.attrelid "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "LEFT JOIN pg_catalog.pg_attrdef d "
    "       ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
    "WHERE n.nspname = %s AND c.relname = %s "
    "  AND a.attnum > 0 AND NOT a.attisdropped "
    "ORDER BY a.attnum"
)
_MYSQL_COLUMNS_SQL = (
    "SELECT COLUMN_NAME AS name, COLUMN_TYPE AS type, IS_NULLABLE AS nullable, "
    "COLUMN_DEFAULT AS default_value, COLUMN_COMMENT AS comment, "
    "COLUMN_KEY AS col_key "
    "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
    "ORDER BY ORDINAL_POSITION"
)
_GAUSS_TABLE_EXISTS_SQL = (
    "SELECT COUNT(*) AS n FROM information_schema.tables "
    "WHERE table_schema = %s AND table_name = %s"
)
_GAUSS_INDEX_NAMES_SQL = (
    "SELECT i.relname AS name FROM pg_catalog.pg_index x "
    "JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid "
    "JOIN pg_catalog.pg_class t ON t.oid = x.indrelid "
    "JOIN pg_catalog.pg_namespace n ON n.oid = t.relnamespace "
    "WHERE n.nspname = %s AND t.relname = %s"
)


def error_info(exc: BaseException) -> dict[str, Any]:
    """把驱动异常拆成 ``{kind, code, sqlstate, message}``（永不抛）。"""
    code = getattr(exc, "pgcode", None)
    sqlstate = code
    errno = None
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        errno = args[0]
    if code is None:
        code = errno
    return {
        "kind": _SQLSTATE_UNKNOWN,
        "code": code,
        "sqlstate": sqlstate,
        "errno": errno,
        "message": str(exc),
        "type": type(exc).__name__,
    }


def source_config(key: str, args: argparse.Namespace) -> dict[str, Any]:
    """MySQL 源库连接配置：优先 CLI，其次环境变量，最后内置本地默认值。"""
    env = os.environ
    database = "jac_paint_agent" if key == "archive_mysql" else "jac_paint_mes"
    return {
        "dialect": "mysql",
        "host": (
            getattr(args, "src_host", "")
            or env.get("JAC_SRC_MYSQL_HOST")
            or DEFAULT_SOURCE_HOST
        ),
        "port": int(
            getattr(args, "src_port", 0)
            or env.get("JAC_SRC_MYSQL_PORT")
            or DEFAULT_SOURCE_PORT
        ),
        "user": (
            getattr(args, "src_user", "")
            or env.get("JAC_SRC_MYSQL_USER")
            or DEFAULT_SOURCE_USER
        ),
        "password": (
            args.src_password
            if getattr(args, "src_password", None) is not None
            else env.get("JAC_SRC_MYSQL_PASSWORD", DEFAULT_SOURCE_PASSWORD)
        ),
        "database": (
            getattr(args, "src_database", "")
            or env.get("JAC_SRC_MYSQL_DATABASE")
            or database
        ),
        "charset": "utf8mb4",
        "connect_timeout": 10,
        "read_timeout": 600,
    }


def ensure_target_password(args: argparse.Namespace) -> str:
    if not getattr(args, "password", ""):
        import getpass

        args.password = getpass.getpass(f"{args.user}@{args.host} 口令：")
    return args.password


def target_config(args: argparse.Namespace, database: str | None = None) -> dict[str, Any]:
    return {
        "dialect": "gaussdb",
        "host": args.host,
        "port": int(args.port),
        "user": args.user,
        "password": ensure_target_password(args),
        "database": database or args.db,
        "connect_timeout": 15,
        "read_timeout": 600,
        "statement_timeout_ms": int(getattr(args, "timeout_ms", 0) or 0),
    }


def connect_source(cfg: dict[str, Any], autocommit: bool = True):
    try:
        import pymysql
    except ImportError as exc:  # pragma: no cover - 环境缺驱动时给出明确提示
        raise RuntimeError("导出源 MySQL 需要安装 pymysql：pip install pymysql") from exc
    return pymysql.connect(
        host=str(cfg.get("host") or DEFAULT_SOURCE_HOST),
        port=int(cfg.get("port") or DEFAULT_SOURCE_PORT),
        user=str(cfg.get("user") or DEFAULT_SOURCE_USER),
        password=str(cfg.get("password") or ""),
        database=str(cfg.get("database") or "") or None,
        charset=str(cfg.get("charset") or "utf8mb4"),
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=int(cfg.get("connect_timeout") or 10),
        read_timeout=int(cfg.get("read_timeout") or 600),
        autocommit=bool(autocommit),
    )


def _connect_gauss(cfg: dict[str, Any], *, autocommit: bool = False):
    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
    except ImportError as exc:  # pragma: no cover - 环境缺驱动时给出明确提示
        raise RuntimeError(
            "连接目标 GaussDB 需要安装 psycopg2：pip install psycopg2-binary"
        ) from exc

    schema = str(cfg.get("schema") or "").strip()
    search_path = str(cfg.get("search_path") or "").strip()
    if not search_path and schema:
        search_path = f"{schema},public"
    if search_path:
        parts = [
            p.strip()
            for p in search_path.replace(" ", ",").split(",")
            if p.strip()
        ]
        for part in parts:
            if not re.fullmatch(r"[A-Za-z0-9_]+", part):
                raise ValueError(f"非法的 search_path 项 {part!r}")
        search_path = ",".join(parts)

    options: list[str] = []
    if search_path:
        options.append(f"-c search_path={search_path}")
    timeout_ms = int(cfg.get("statement_timeout_ms") or 0)
    if timeout_ms > 0:
        options.append(f"-c statement_timeout={timeout_ms}")

    kwargs: dict[str, Any] = {
        "host": str(cfg.get("host") or DEFAULT_GAUSS_HOST),
        "port": int(cfg.get("port") or DEFAULT_GAUSS_PORT),
        "user": str(cfg.get("user") or DEFAULT_GAUSS_USER),
        "password": str(cfg.get("password") or ""),
        "dbname": str(cfg.get("database") or "postgres"),
        "connect_timeout": int(cfg.get("connect_timeout") or 15),
        "application_name": "jac_paint_agent",
        "client_encoding": "UTF8",
        "cursor_factory": RealDictCursor,
    }
    if options:
        kwargs["options"] = " ".join(options)
    conn = psycopg2.connect(**kwargs)
    try:
        conn.autocommit = bool(autocommit)
    except Exception:  # noqa: BLE001 - 老版本驱动可能不支持
        pass
    return conn


def connect_target(
    args: argparse.Namespace, *, schema: str = "", database: str | None = None,
):
    cfg = target_config(args, database)
    if schema:
        cfg["search_path"] = f"{schema},public"
        cfg["schema"] = schema
    return _connect_gauss(cfg, autocommit=True)


def ensure_database(conn, dbname: str, args: argparse.Namespace) -> None:
    """目标库不存在则创建；存在则校验兼容模式必须是 M。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT datcompatibility AS c FROM pg_database WHERE datname = %s",
        (dbname,),
    )
    row = cur.fetchone()
    if row:
        compat = str(next(iter(row.values())) or "").upper()
        print(f"  目标库已存在：{dbname}（DBCOMPATIBILITY={compat}）")
        if compat and compat != "M":
            raise SystemExit(
                f"目标库 {dbname} 的兼容模式是 {compat}，本项目要求 M（MySQL 语义）。\n"
                "反引号、IF()、LIMIT 子句、ON DUPLICATE KEY 都依赖 M 兼容。\n"
                f"请换一个库名，或 DROP 后重建：\n"
                f"  CREATE DATABASE {dbname} DBCOMPATIBILITY='M' TEMPLATE=templatem;"
            )
        return

    last: Exception | None = None
    for stmt in (
        f"CREATE DATABASE {dbname} DBCOMPATIBILITY='M' TEMPLATE=templatem",
        f"CREATE DATABASE {dbname} DBCOMPATIBILITY='M'",
    ):
        try:
            cur.execute(stmt)
            print(f"  ✓ 已创建目标库 {dbname}（M 兼容）：{stmt}")
            return
        except Exception as exc:  # noqa: BLE001 - 依次降级，最后一条必须报错
            last = exc
            print(f"    · 建库语句失败，降级重试：{stmt.split('TEMPLATE')[0]}")
    raise SystemExit(f"创建目标库 {dbname} 失败：{last}")


def list_source_tables(cur, dbname: str) -> list[str]:
    cur.execute(
        "SELECT table_name AS t FROM information_schema.tables "
        "WHERE table_schema = %s AND table_type = 'BASE TABLE' ORDER BY table_name",
        (dbname,),
    )
    return [str(r["t"]) for r in cur.fetchall()]


def source_columns(cur, dbname: str, table: str) -> list[dict[str, Any]]:
    cur.execute(_MYSQL_COLUMNS_SQL, (dbname, table))
    return list(cur.fetchall())


def source_create_table(cur, dbname: str, table: str) -> str:
    cur.execute(f"SHOW CREATE TABLE `{table}`")
    row = cur.fetchone()
    if not row:
        raise RuntimeError(f"取不到 {dbname}.{table} 的建表语句")
    for key in ("Create Table", "Create View"):
        if key in row:
            return str(row[key])
    return str(next(v for k, v in row.items() if str(k).lower().startswith("create")))


def target_table_exists(cur, schema: str, table: str) -> bool:
    cur.execute(_GAUSS_TABLE_EXISTS_SQL, (schema, table))
    row = cur.fetchone()
    return bool(next(iter(row.values())) if row else 0)


def target_index_names(cur, schema: str, table: str) -> set[str]:
    cur.execute(_GAUSS_INDEX_NAMES_SQL, (schema, table))
    return {str(next(iter(r.values()))) for r in cur.fetchall() if r}


def source_table_comment(cur, dbname: str, table: str) -> str:
    cur.execute(
        "SELECT table_comment AS c FROM information_schema.tables "
        "WHERE table_schema = %s AND table_name = %s",
        (dbname, table),
    )
    row = cur.fetchone()
    return str(next(iter(row.values())) or "") if row else ""


def portable_index_name(table: str, index: str) -> str:
    """索引名加表名前缀 —— PG 的索引名以 schema 为单位唯一。"""
    prefix = f"{table}_"
    if index.lower().startswith(prefix.lower()):
        return index
    return f"{prefix}{index}"


# ── 内联 MySQL DDL → GaussDB(M) DDL 翻译 ─────────────────────────────────
_GAUSS_TYPE_MAP: tuple[tuple[str, str], ...] = (
    (r"\bDATETIME\s*\(\s*3\s*\)", "TIMESTAMP(3)"),
    (r"\bDATETIME\b", "TIMESTAMP"),
    (r"\bTINYINT\s*\(\s*1\s*\)", "SMALLINT"),
    (r"\bTINYINT\b", "SMALLINT"),
    (r"\b(?:MEDIUMTEXT|LONGTEXT|TINYTEXT)\b", "TEXT"),
    (r"\b(?:TINYBLOB|MEDIUMBLOB|LONGBLOB|BLOB)\b", "BYTEA"),
    (r"\bDOUBLE\b(?!\s+PRECISION)", "DOUBLE PRECISION"),
)
_MYSQL_INLINE_INDEX_RE = re.compile(
    r"^(?:(UNIQUE|FULLTEXT|SPATIAL)\s+)?(?:KEY|INDEX)\s+"
    r"`?([A-Za-z0-9_]+)`?\s*\((.*)\)\s*(?:USING\s+[A-Za-z0-9_]+\s*)?$",
    re.IGNORECASE | re.DOTALL,
)
_MYSQL_COLUMN_ITEM_RE = re.compile(
    r"^`?([A-Za-z0-9_]+)`?\s+(.+)$", re.DOTALL,
)


def normalize_mysql_ddl(create_sql: str) -> str:
    """整理真实 ``SHOW CREATE TABLE`` 输出，去掉 COLLATE、索引名去反引号。"""
    s = re.sub(r"\bCOLLATE\s*=?\s*[A-Za-z0-9_]+", "", create_sql, flags=re.I)
    s = re.sub(
        r"(?i)\b(UNIQUE\s+|FULLTEXT\s+|SPATIAL\s+)?(KEY|INDEX)\s+`([^`]+)`",
        lambda m: f"{m.group(1) or ''}{m.group(2)} {m.group(3)}",
        s,
    )
    return s


def _find_matching_paren(text: str, open_idx: int) -> int:
    if open_idx < 0 or open_idx >= len(text) or text[open_idx] != "(":
        return -1
    depth = 0
    quote = ""
    i = open_idx
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                if i + 1 < len(text) and text[i + 1] == quote:
                    i += 2
                    continue
                quote = ""
            elif ch == "\\" and quote in ("'", '"'):
                i += 2
                continue
        elif ch in ("'", '"', "`"):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _split_top_level(text: str) -> list[str]:
    items: list[str] = []
    buf: list[str] = []
    depth = 0
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                if i + 1 < len(text) and text[i + 1] == quote:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                quote = ""
            elif ch == "\\" and quote in ("'", '"') and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
        else:
            if ch in ("'", '"', "`"):
                quote = ch
                buf.append(ch)
            elif ch == "(":
                depth += 1
                buf.append(ch)
            elif ch == ")":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif ch == "," and depth == 0:
                items.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _map_gauss_types(fragment: str) -> str:
    out = fragment or ""
    for pattern, repl in _GAUSS_TYPE_MAP:
        out = re.sub(pattern, repl, out, flags=re.IGNORECASE)
    return out


def _clean_column_definition(definition: str) -> str:
    s = str(definition or "")
    s = re.sub(
        r"\s+COMMENT\s+'(?:[^']|'')*'\s*$", "", s, flags=re.IGNORECASE,
    )
    s = _map_gauss_types(s)
    s = re.sub(r"\bUNSIGNED\b", "", s, flags=re.IGNORECASE)
    s = re.sub(
        r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP\s*(\(\s*\d+\s*\))?",
        "", s, flags=re.IGNORECASE,
    )
    s = re.sub(r"\bCHARACTER\s+SET\s+[A-Za-z0-9_]+", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\bCOLLATE\s+[A-Za-z0-9_]+", "", s, flags=re.IGNORECASE)
    return " ".join(s.split()).strip()


def _parse_index_columns(inner: str) -> list[str] | None:
    raw = str(inner or "").strip()
    if not raw or raw.startswith("("):
        return None
    if re.search(r"(?i)\b(?:CASE|WHEN|WHERE)\b", raw):
        return None
    cols: list[str] = []
    for part in _split_top_level(raw):
        col = str(part).strip()
        col = re.sub(r"\(\s*\d+\s*\)\s*$", "", col).strip()
        col = re.sub(r"\s+(?:ASC|DESC)\s*$", "", col, flags=re.I).strip()
        col = col.strip("`\"")
        if not col or not re.fullmatch(r"[A-Za-z0-9_]+", col):
            return None
        cols.append(col)
    return cols or None


def _parse_mysql_create(
    create_sql: str, schema: str, table: str, quote: str = "`",
) -> tuple[str, list[tuple[bool, str, list[str]]]]:
    """把 MySQL ``SHOW CREATE TABLE`` 解析并翻译成建表 DDL + 索引规格。"""
    s = normalize_mysql_ddl(str(create_sql or "")).strip().rstrip(";")
    m_tbl = re.search(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?[A-Za-z0-9_.]+`?\s*\(",
        s, re.IGNORECASE,
    )
    open_idx = s.find("(", m_tbl.end() - 1 if m_tbl else 0)
    close_idx = _find_matching_paren(s, open_idx)
    if open_idx < 0 or close_idx < 0:
        raise RuntimeError(f"无法解析 {schema}.{table} 的 MySQL 建表语句")
    body = s[open_idx + 1:close_idx]

    columns_sql: list[str] = []
    primary_sql: str | None = None
    indexes: list[tuple[bool, str, list[str]]] = []

    for raw_item in _split_top_level(body):
        item = raw_item.strip()
        if not item:
            continue
        if re.match(r"(?i)^PRIMARY\s+KEY\b", item):
            pk = re.sub(r"\s+USING\s+\w+\s*$", "", item, flags=re.IGNORECASE)
            primary_sql = " ".join(pk.split())
            continue
        m_idx = _MYSQL_INLINE_INDEX_RE.match(item)
        if m_idx:
            kind = str(m_idx.group(1) or "").upper()
            if kind in {"FULLTEXT", "SPATIAL"}:
                continue
            name = str(m_idx.group(2) or "")
            cols = _parse_index_columns(m_idx.group(3))
            if cols:
                indexes.append((kind == "UNIQUE", name, cols))
            continue
        if re.match(
            r"(?i)^(?:(?:UNIQUE|FULLTEXT|SPATIAL)\s+)?(?:KEY|INDEX|CONSTRAINT)\b",
            item,
        ):
            # 无法解析的函数/约束索引不落成列定义
            continue
        m_col = _MYSQL_COLUMN_ITEM_RE.match(item)
        if m_col:
            col_name = m_col.group(1)
            definition = _clean_column_definition(m_col.group(2))
            columns_sql.append(
                f"{quote}{col_name}{quote} {definition}"
            )

    lines = list(columns_sql)
    if primary_sql:
        lines.append(primary_sql)
    create_ddl = (
        f"CREATE TABLE {quote}{schema}{quote}.{quote}{table}{quote} (\n"
        + ",\n".join(f" {line}" for line in lines)
        + "\n)"
    )
    return create_ddl, indexes


def build_table_ddl(
    compat: Any, create_sql: str, schema: str, quote: str = "`",
) -> str:
    create_ddl, _indexes = _parse_mysql_create(
        create_sql, schema, table=_table_name_from_create(create_sql), quote=quote,
    )
    return create_ddl


def _table_name_from_create(create_sql: str) -> str:
    m = re.search(
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([A-Za-z0-9_.]+)`?",
        str(create_sql or ""), re.IGNORECASE,
    )
    return str(m.group(1)).split(".")[-1].strip("`") if m else "unknown"


def build_index_ddl(
    compat: Any, create_sql: str, schema: str, table: str, quote: str = "`",
) -> list[str]:
    _create_ddl, indexes = _parse_mysql_create(create_sql, schema, table, quote=quote)
    managed_names = {
        name.lower()
        for _t, _key, active_name, legacy_name in ACTIVE_UNIQUE_INDEXES
        for name in (active_name, legacy_name)
    }
    out: list[str] = []
    emitted: set[str] = set()
    for unique, name, cols in indexes:
        if not cols or name.lower() in managed_names:
            continue
        idx = portable_index_name(table, name)
        if idx.lower() in emitted:
            continue
        kind = "UNIQUE INDEX" if unique else "INDEX"
        col_sql = ", ".join(f"{quote}{c}{quote}" for c in cols)
        out.append(
            f"CREATE {kind} {quote}{idx}{quote} ON "
            f"{quote}{schema}{quote}.{quote}{table}{quote} ({col_sql})"
        )
        emitted.add(idx.lower())
    for spec_table, key_col, active_name, _legacy_name in ACTIVE_UNIQUE_INDEXES:
        if spec_table != table:
            continue
        idx = portable_index_name(table, active_name)
        if idx.lower() in emitted:
            continue
        out.append(
            f"CREATE UNIQUE INDEX {quote}{idx}{quote} ON "
            f"{quote}{schema}{quote}.{quote}{table}{quote} "
            f"({quote}{key_col}{quote}) WHERE is_deleted = 0"
        )
        emitted.add(idx.lower())
    return out


def build_comment_ddl(
    schema: str, table: str, table_comment: str,
    cols: Sequence[dict[str, Any]], quote: str = "`",
) -> list[str]:
    out: list[str] = []

    def q(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"

    if table_comment:
        out.append(
            f"COMMENT ON TABLE {quote}{schema}{quote}.{quote}{table}{quote} "
            f"IS {q(table_comment)}"
        )
    for c in cols:
        comment = str(c.get("comment") or "")
        if comment:
            out.append(
                f"COMMENT ON COLUMN {quote}{schema}{quote}.{quote}{table}{quote}."
                f"{quote}{c['name']}{quote} IS {q(comment)}"
            )
    return out


def iter_source_rows(
    cur, dbname: str, table: str, cols: Sequence[str], batch: int,
    pk: Sequence[str] | list[str],
):
    """按主键游标（或 LIMIT/OFFSET）分批读源表。"""
    sel = ", ".join(f"`{c}`" for c in cols)
    if pk:
        key = pk[0]
        last = None
        while True:
            if last is None:
                cur.execute(
                    f"SELECT {sel} FROM `{table}` ORDER BY `{key}` LIMIT %s",
                    (batch,),
                )
            else:
                cur.execute(
                    f"SELECT {sel} FROM `{table}` WHERE `{key}` > %s "
                    f"ORDER BY `{key}` LIMIT %s",
                    (last, batch),
                )
            rows = cur.fetchall()
            if not rows:
                return
            yield rows
            last = rows[-1][key]
            if len(rows) < batch:
                return
    offset = 0
    while True:
        cur.execute(
            f"SELECT {sel} FROM `{table}` LIMIT %s OFFSET %s", (batch, offset),
        )
        rows = cur.fetchall()
        if not rows:
            return
        yield rows
        offset += len(rows)
        if len(rows) < batch:
            return


def _encode_value(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool) or isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, time):
        return v.isoformat()
    if isinstance(v, timedelta):
        total = int(v.total_seconds())
        sign = "-" if total < 0 else ""
        total = abs(total)
        return f"{sign}{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"
    if isinstance(v, (bytes, bytearray, memoryview)):
        return {"$b64": base64.b64encode(bytes(v)).decode("ascii")}
    return str(v)


def _decode_value(v: Any) -> Any:
    if isinstance(v, dict) and "$b64" in v:
        return base64.b64decode(v["$b64"])
    return v


def write_checksums(out_dir: Path, manifest: dict[str, Any]) -> None:
    lines: list[str] = []
    for rel in sorted([MANIFEST_NAME] + [t["file"] for t in manifest["tables"]]):
        h = hashlib.sha256()
        with (out_dir / rel).open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        lines.append(f"{h.hexdigest()}  {rel}")
    (out_dir / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify_checksums(dump_dir: Path) -> int:
    sums = dump_dir / "SHA256SUMS"
    if not sums.is_file():
        print("  · 无 SHA256SUMS，跳过完整性校验（旧产物）")
        return 0
    bad = 0
    checked = 0
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, rel = line.partition("  ")
        path = dump_dir / rel.strip()
        if not path.is_file():
            print(f"  ✗ 缺文件：{rel}")
            bad += 1
            continue
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        checked += 1
        if h.hexdigest() != digest:
            print(f"  ✗ 校验和不符（文件可能被截断）：{rel}")
            bad += 1
    print(f"  完整性校验：{checked} 个文件通过" + (f"，{bad} 个失败" if bad else ""))
    if bad:
        raise SystemExit("产物已损坏或不完整，请重新导出后再导入（不要手改文件）")
    return 0


def _quote_qualified(name: str) -> str:
    text = str(name or "").strip().strip("`")
    if not text:
        return ""
    return ".".join(f"`{p.strip('`')}`" for p in text.split(".") if p.strip())


def find_autoinc_sequence(cur, schema: str, table: str, col: str) -> str | None:
    probes: tuple[tuple[str, tuple[Any, ...]], ...] = (
        ("SELECT pg_get_serial_sequence(%s, %s) AS seq", (f"{schema}.{table}", col)),
        (
            "SELECT column_default AS seq FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s AND column_name = %s",
            (schema, table, col),
        ),
        (
            "SELECT c.relname AS seq FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind = 'S' AND n.nspname = %s "
            "  AND (c.relname = %s OR c.relname = %s OR c.relname LIKE %s) "
            "ORDER BY c.relname LIMIT 1",
            (schema, f"{table}_{col}_seq", f"{table}_seq", f"{table}%"),
        ),
    )
    for sql, params in probes:
        try:
            cur.execute(sql, params)
            row = cur.fetchone() or {}
        except Exception:  # noqa: BLE001 - 某个探针不支持就算了
            continue
        raw = str(next(iter(row.values()), "") or "")
        m = re.search(r"nextval\(\s*'([^']+)'", raw)
        seq = (m.group(1) if m else raw).strip().strip("`").split("::")[0].strip()
        if not seq or seq.lower() in ("none", "null"):
            continue
        if "." not in seq:
            seq = f"{schema}.{seq}"
        return seq
    return None


def reset_autoinc_column(
    cur, schema: str, table: str, col: str, nxt: int,
) -> tuple[bool, str]:
    """把自增计数器推到 ``nxt``；不抛异常，按 M 兼容能力顺序降级尝试。"""
    seq = find_autoinc_sequence(cur, schema, table, col)
    qt = _quote_qualified(f"{schema}.{table}")
    attempts: list[tuple[str, str, tuple[Any, ...]]] = [
        (
            "ALTER TABLE … AUTO_INCREMENT =",
            f"ALTER TABLE {qt} AUTO_INCREMENT = {int(nxt)}",
            (),
        ),
    ]
    if seq:
        attempts.append((
            "ALTER SEQUENCE … RESTART WITH",
            f"ALTER SEQUENCE {_quote_qualified(seq)} RESTART WITH {int(nxt)}",
            (),
        ))
        attempts.append(("setval", "SELECT setval(%s, %s, false)", (seq, int(nxt))))
    attempts.append((
        "ALTER COLUMN … RESTART WITH",
        f"ALTER TABLE {qt} ALTER COLUMN `{col}` RESTART WITH {int(nxt)}",
        (),
    ))
    errors: list[str] = []
    for label, sql, params in attempts:
        try:
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            return (True, f"{label} → {int(nxt)}")
        except Exception as exc:  # noqa: BLE001
            info = error_info(exc)
            errors.append(f"{label}: {info.get('code')} {info.get('message')}")
    return (False, " | ".join(errors) if errors else "无可用重置手段")


# 保留 mtg 命名空间：供本脚本内部及现有单测 monkeypatch 使用（全部为本地函数）
mtg = types.SimpleNamespace(
    DUMP_FORMAT=DUMP_FORMAT,
    MANIFEST_NAME=MANIFEST_NAME,
    DEFAULT_ADMIN_DB=DEFAULT_ADMIN_DB,
    ACTIVE_UNIQUE_INDEXES=ACTIVE_UNIQUE_INDEXES,
    source_config=source_config,
    target_config=target_config,
    ensure_target_password=ensure_target_password,
    connect_source=connect_source,
    connect_target=connect_target,
    ensure_database=ensure_database,
    list_source_tables=list_source_tables,
    source_columns=source_columns,
    source_create_table=source_create_table,
    target_table_exists=target_table_exists,
    target_index_names=target_index_names,
    portable_index_name=portable_index_name,
    normalize_mysql_ddl=normalize_mysql_ddl,
    build_table_ddl=build_table_ddl,
    build_index_ddl=build_index_ddl,
    build_comment_ddl=build_comment_ddl,
    source_table_comment=source_table_comment,
    iter_source_rows=iter_source_rows,
    _encode_value=_encode_value,
    _decode_value=_decode_value,
    write_checksums=write_checksums,
    verify_checksums=verify_checksums,
    reset_autoinc_column=reset_autoinc_column,
)


# ===========================================================================
# 源表元数据与 dump
# ===========================================================================
def source_primary_keys(cols_meta: Sequence[dict[str, Any]]) -> list[str]:
    return [str(c["name"]) for c in cols_meta if str(c.get("col_key") or "") == "PRI"]


def source_single_int_pk(cols_meta: Sequence[dict[str, Any]]) -> list[str]:
    pks = [c for c in cols_meta if str(c.get("col_key") or "") == "PRI"]
    if len(pks) != 1:
        return []
    typ = str(pks[0].get("type") or "").lower()
    if not any(k in typ for k in ("int", "serial")):
        return []
    return [str(pks[0]["name"])]


def source_autoinc_columns(cur, dbname: str, table: str) -> list[str]:
    """真实自增列（MySQL ``EXTRA`` 里带 auto_increment 的列）。"""
    cur.execute(
        "SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND EXTRA LIKE %s "
        "ORDER BY ORDINAL_POSITION",
        (dbname, table, "%auto_increment%"),
    )
    return [str(r["name"]) for r in cur.fetchall() if r and r.get("name")]


def _iter_source_rows(cur, table: str, cols: Sequence[str], batch: int,
                      legacy_pk: list[str], primary_keys: Sequence[str]):
    """单整数主键用 keyset 分页，其他情况用主键列稳定排序的 LIMIT/OFFSET。"""
    if legacy_pk:
        yield from mtg.iter_source_rows(cur, SOURCE_DB, table, cols, batch, legacy_pk)
        return
    sel = ", ".join(f"`{c}`" for c in cols)
    order_cols = list(primary_keys) or list(cols[:1])
    order_sql = ", ".join(f"`{c}`" for c in order_cols)
    offset = 0
    while True:
        cur.execute(
            f"SELECT {sel} FROM `{table}` ORDER BY {order_sql} LIMIT %s OFFSET %s",
            (batch, offset),
        )
        rows = cur.fetchall()
        if not rows:
            return
        yield rows
        offset += len(rows)
        if len(rows) < batch:
            return


_MOCK_PROFILE_TABLE = "jac_supplier_profile_snapshot"
_MOCK_PROFILE_DIRECT_SQL = (
    "UPPER(TRIM(COALESCE(supplier_code, ''))) LIKE 'MOCK-SUP-%' "
    "OR UPPER(TRIM(COALESCE(supplier_code, ''))) LIKE 'SUP-T1-%' "
    "OR COALESCE(supplier_name, '') LIKE '%模拟%'"
)


def _mock_profile_snapshot_dates(cur, table: str) -> set[str]:
    """返回被 mock 画像污染的 snapshot_date 集合（整日视为 mock 快照）。

    本地 MySQL 保留 mock 数据用于演示；导出给 GaussDB 时要把这些日期整日
    排除（包括同一快照日里的 HW0005/SUP-T1 等 mock 行），避免 mock 进入生产。
    """
    if table != _MOCK_PROFILE_TABLE:
        return set()
    cur.execute(
        f"SELECT DISTINCT snapshot_date FROM `{table}` "
        f"WHERE {_MOCK_PROFILE_DIRECT_SQL}"
    )
    dates: set[str] = set()
    for row in cur.fetchall() or []:
        if isinstance(row, dict):
            raw = next(iter(row.values()), None)
        elif isinstance(row, (list, tuple)) and row:
            raw = row[0]
        else:
            raw = row
        if raw is not None:
            text = str(raw).strip()[:10]
            if text:
                dates.add(text)
    return dates


def _is_mock_profile_row(row: dict[str, Any], mock_dates: set[str] | None = None) -> bool:
    code = str(row.get("supplier_code") or "").strip().upper()
    name = str(row.get("supplier_name") or "")
    if code.startswith(("MOCK-SUP-", "SUP-T1-")) or "模拟" in name:
        return True
    if mock_dates:
        day = str(row.get("snapshot_date") or "").strip()[:10]
        if day and day in mock_dates:
            return True
    return False


def _read_profile_rows_filtered(path: Path, cols: Sequence[str]) -> tuple[list[tuple[int, tuple[Any, ...]]], int]:
    """读取 JSONL.gz 并过滤本地 mock 画像行；返回 ``(保留行, 跳过行数)``。"""
    raw: list[tuple[int, tuple[Any, ...]]] = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if len(row) != len(cols):
                raise RuntimeError(
                    f"{Path(path).name} 第 {line_no} 行列数 {len(row)} 与清单列数 {len(cols)} 不一致"
                )
            raw.append((line_no, tuple(mtg._decode_value(v) for v in row)))
    dates: set[str] = set()
    for _line_no, vals in raw:
        row_map = dict(zip(cols, vals))
        if _is_mock_profile_row(row_map, None):
            day = str(row_map.get("snapshot_date") or "").strip()[:10]
            if day:
                dates.add(day)
    kept = [
        (line_no, vals) for line_no, vals in raw
        if not _is_mock_profile_row(dict(zip(cols, vals)), dates)
    ]
    return kept, len(raw) - len(kept)


def _effective_manifest_rows(dump_dir: Path, entry: dict[str, Any]) -> int:
    if str(entry.get("table")) != _MOCK_PROFILE_TABLE:
        return int(entry.get("rows") or 0)
    cols = [str(c) for c in entry.get("columns") or []]
    path = Path(dump_dir).expanduser() / str(entry["file"])
    kept, _skipped = _read_profile_rows_filtered(path, cols)
    return len(kept)


def _count_source_rows(cur, table: str) -> int:
    if table == _MOCK_PROFILE_TABLE:
        mock_dates = _mock_profile_snapshot_dates(cur, table)
        cur.execute(
            "SELECT snapshot_date, supplier_code, supplier_name "
            f"FROM `{table}`"
        )
        rows = cur.fetchall() or []
        return sum(
            0 if _is_mock_profile_row(
                r if isinstance(r, dict) else dict(zip(
                    ("snapshot_date", "supplier_code", "supplier_name"), r,
                )),
                mock_dates,
            ) else 1
            for r in rows
        )
    cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
    row = cur.fetchone() or {}
    return int(next(iter(row.values()), 0) or 0)


_STATIC_INDEX_CACHE: dict[str, list[tuple[str, bool, list[str], str]]] = {}

# 项目 DDL 真相源里声明的最新索引（内嵌到脚本中，运行时不读取 db_schema/sql/*.sql）。
# 这样 MySQL 旧库缺少的二级索引（如 jac_notify_outbox 的 idx_biz/idx_recipient）
# 也会在同步目标库时补齐；已经通过源库 SHOW CREATE TABLE 带过来的索引由
# _merge_static_indexes 按「唯一性+列+谓词」指纹去重。
_STATIC_INDEX_SPECS: dict[str, tuple[tuple[str, bool, tuple[str, ...], str], ...]] = {
    "jac_user": (
        ("jac_user_uk_username_norm", True, ("username_norm",), ""),
        ("jac_user_uk_user_uid", True, ("user_uid",), ""),
        ("jac_user_idx_role", False, ("role",), ""),
        ("jac_user_idx_created", False, ("created_at",), ""),
    ),
    "jac_inspect_task": (
        ("jac_inspect_task_uk_task_id", True, ("task_id",), ""),
        ("jac_inspect_task_idx_enabled", False, ("enabled",), ""),
        ("jac_inspect_task_idx_kind", False, ("kind",), ""),
    ),
    "jac_inspect_run": (
        ("jac_inspect_run_uk_task_slot", True, ("task_id", "scheduled_at"), ""),
        ("jac_inspect_run_idx_started", False, ("started_at",), ""),
        ("jac_inspect_run_idx_task_started", False, ("task_id", "started_at"), ""),
        ("jac_inspect_run_idx_status", False, ("status",), ""),
    ),
    "jac_alarm_event": (
        ("jac_alarm_event_uk_alarm_id", True, ("alarm_id",), ""),
        ("jac_alarm_event_uk_fingerprint", True, ("fingerprint",), ""),
        ("jac_alarm_event_idx_status_level", False, ("status", "level", "last_seen_at"), ""),
        ("jac_alarm_event_idx_subject", False, ("subject",), ""),
        ("jac_alarm_event_idx_kind_seen", False, ("kind", "last_seen_at"), ""),
        ("jac_alarm_event_idx_mute", False, ("mute_until",), ""),
    ),
    "jac_rectify_ticket": (
        ("jac_rectify_ticket_uk_rw_no", True, ("rw_no",), ""),
        ("jac_rectify_ticket_idx_status", False, ("status",), ""),
        ("jac_rectify_ticket_idx_created", False, ("create_time",), ""),
        ("jac_rectify_ticket_idx_thread", False, ("thread_id",), ""),
        ("jac_rectify_ticket_idx_link", False, ("link_type", "link_ref"), ""),
        ("jac_rectify_ticket_idx_supplier", False, ("supplier_code",), ""),
        ("jac_rectify_ticket_idx_d8", False, ("d8_stage",), ""),
    ),
    "jac_rectify_event": (
        ("jac_rectify_event_idx_rw_at", False, ("rw_no", "at"), ""),
        ("jac_rectify_event_idx_action", False, ("action",), ""),
    ),
    "jac_warning_owner_rule": (
        ("jac_warning_owner_rule_idx_scope", False,
         ("enabled", "area_name", "device_code", "kind", "level"), ""),
        ("jac_warning_owner_rule_idx_priority", False, ("priority",), ""),
    ),
    "jac_area_silence": (
        ("jac_area_silence_uk_request", True, ("request_id",), ""),
        ("jac_area_silence_idx_area", False,
         ("area_name", "status", "start_at", "end_at"), ""),
    ),
    "jac_equipment_nonprod_window": (
        ("jac_equipment_nonprod_window_uk_window", True,
         ("scope", "equipment_id", "window_start_at", "window_end_at", "source"), ""),
        ("jac_equipment_nonprod_window_idx_status_start", False,
         ("status", "window_start_at"), ""),
        ("jac_equipment_nonprod_window_idx_equip_status", False,
         ("equipment_id", "status"), ""),
    ),
    "jac_production_calendar_override": (
        ("jac_production_calendar_override_uk_day_scope_target", True,
         ("day", "scope", "target_key"), ""),
        ("jac_production_calendar_override_idx_day_status", False,
         ("day", "status"), ""),
        ("jac_production_calendar_override_idx_scope_target_status", False,
         ("scope", "target_key", "status"), ""),
        ("jac_production_calendar_override_idx_request", False, ("request_id",), ""),
    ),
    "jac_warning_ticket": (
        ("jac_warning_ticket_uk_no", True, ("ticket_no",), ""),
        ("jac_warning_ticket_uk_alarm", True, ("alarm_id",), ""),
        ("jac_warning_ticket_idx_due", False, ("status", "handle_due_at"), ""),
        ("jac_warning_ticket_idx_area", False, ("area_name", "status"), ""),
        ("jac_warning_ticket_idx_assignee", False, ("assignee_uid", "status"), ""),
        ("jac_warning_ticket_idx_device", False, ("device_code", "occurred_at"), ""),
    ),
    "jac_warning_action": (
        ("jac_warning_action_uk_request", True, ("ticket_id", "request_id"), ""),
        ("jac_warning_action_idx_ticket_at", False, ("ticket_id", "at"), ""),
        ("jac_warning_action_idx_action", False, ("action",), ""),
    ),
    "jac_tightening_warning_ticket": (
        ("jac_tightening_warning_ticket_uk_no", True, ("ticket_no",), ""),
        ("jac_tightening_warning_ticket_uk_alarm", True, ("alarm_id",), ""),
        ("jac_tightening_warning_ticket_idx_due", False, ("status", "handle_due_at"), ""),
        ("jac_tightening_warning_ticket_idx_area", False, ("area_name", "status"), ""),
        ("jac_tightening_warning_ticket_idx_assignee", False,
         ("assignee_uid", "status"), ""),
        ("jac_tightening_warning_ticket_idx_device", False,
         ("device_code", "occurred_at"), ""),
    ),
    "jac_tightening_warning_action": (
        ("jac_tightening_warning_action_uk_request", True,
         ("ticket_id", "request_id"), ""),
        ("jac_tightening_warning_action_idx_ticket_at", False,
         ("ticket_id", "at"), ""),
        ("jac_tightening_warning_action_idx_action", False, ("action",), ""),
    ),
    "jac_supplier_warning_ticket": (
        ("jac_supplier_warning_ticket_uk_no", True, ("ticket_no",), ""),
        ("jac_supplier_warning_ticket_uk_alarm", True, ("alarm_id",), ""),
        ("jac_supplier_warning_ticket_idx_due", False, ("status", "handle_due_at"), ""),
        ("jac_supplier_warning_ticket_idx_area", False, ("area_name", "status"), ""),
        ("jac_supplier_warning_ticket_idx_assignee", False,
         ("assignee_uid", "status"), ""),
        ("jac_supplier_warning_ticket_idx_device", False,
         ("device_code", "occurred_at"), ""),
    ),
    "jac_supplier_warning_action": (
        ("jac_supplier_warning_action_uk_request", True,
         ("ticket_id", "request_id"), ""),
        ("jac_supplier_warning_action_idx_ticket_at", False,
         ("ticket_id", "at"), ""),
        ("jac_supplier_warning_action_idx_action", False, ("action",), ""),
    ),
    "jac_rectify_warning_ticket": (
        ("jac_rectify_warning_ticket_uk_no", True, ("ticket_no",), ""),
        ("jac_rectify_warning_ticket_uk_alarm", True, ("alarm_id",), ""),
        ("jac_rectify_warning_ticket_idx_due", False, ("status", "handle_due_at"), ""),
        ("jac_rectify_warning_ticket_idx_area", False, ("area_name", "status"), ""),
        ("jac_rectify_warning_ticket_idx_assignee", False,
         ("assignee_uid", "status"), ""),
        ("jac_rectify_warning_ticket_idx_device", False,
         ("device_code", "occurred_at"), ""),
    ),
    "jac_rectify_warning_action": (
        ("jac_rectify_warning_action_uk_request", True,
         ("ticket_id", "request_id"), ""),
        ("jac_rectify_warning_action_idx_ticket_at", False,
         ("ticket_id", "at"), ""),
        ("jac_rectify_warning_action_idx_action", False, ("action",), ""),
    ),
    "jac_notify_outbox": (
        ("jac_notify_outbox_uk_dedupe", True, ("dedupe_key",), ""),
        ("jac_notify_outbox_idx_status", False, ("status", "next_retry_at"), ""),
        ("jac_notify_outbox_idx_biz", False, ("biz_type", "biz_id"), ""),
        ("jac_notify_outbox_idx_recipient", False, ("recipient_uid", "status"), ""),
    ),
    "jac_supplier_profile_snapshot": (
        ("jac_supplier_profile_snapshot_uk_snapshot_supplier", True,
         ("snapshot_date", "supplier_code"), ""),
        ("jac_supplier_profile_snapshot_idx_name", False, ("supplier_name",), ""),
        ("jac_supplier_profile_snapshot_idx_code", False, ("supplier_code",), ""),
        ("jac_supplier_profile_snapshot_idx_risk", False,
         ("risk_level", "total_score"), ""),
    ),
    "jac_tightening_result_snapshot": (
        ("jac_tightening_result_snapshot_idx_serial_ts", False,
         ("serial", "result_ts"), ""),
        ("jac_tightening_result_snapshot_idx_ts", False, ("result_ts",), ""),
    ),
    "jac_tightening_query_audit": (
        ("jac_tightening_query_audit_idx_at", False, ("at",), ""),
        ("jac_tightening_query_audit_idx_outcome", False, ("outcome", "at"), ""),
    ),
    "jac_tightening_anomaly": (
        ("jac_tightening_anomaly_idx_dedupe", False, ("dedupe_key",), ""),
        ("jac_tightening_anomaly_idx_serial", False,
         ("serial", "status", "start_ts"), ""),
        ("jac_tightening_anomaly_idx_ticket", False, ("ticket_no",), ""),
    ),
    "jac_tightening_correlation": (
        ("jac_tightening_correlation_uk_pair", True, ("anomaly_id", "case_id"), ""),
        ("jac_tightening_correlation_idx_case", False, ("case_id",), ""),
        ("jac_tightening_correlation_idx_anomaly", False, ("anomaly_id",), ""),
    ),
    "jac_tightening_rootcause_analysis": (
        ("jac_tightening_rootcause_analysis_idx_status", False,
         ("status", "next_retry_at"), ""),
        ("jac_tightening_rootcause_analysis_idx_serial", False,
         ("serial", "status"), ""),
        ("jac_tightening_rootcause_analysis_idx_updated", False, ("updated_at",), ""),
    ),
}


def _active_index_sql(schema: str, table: str,
                      spec: tuple[str, str, str] | None = None) -> str | None:
    """软删表的 GaussDB 部分唯一索引 DDL（幂等语义由调用方先查目录保证）。"""
    active_spec = spec or _ACTIVE_UNIQUE_BY_TABLE.get(table)
    if not active_spec:
        return None
    key_col, active_name, _legacy_name = active_spec
    return (
        f"CREATE UNIQUE INDEX `{active_name}` ON `{schema}`.`{table}` "
        f"(`{key_col}`) WHERE is_deleted = 0"
    )


def _normalize_predicate(predicate: str | None) -> str:
    return " ".join(str(predicate or "").replace("`", "").lower().split())


def _index_stmt_name(stmt: str) -> str:
    m = _CREATE_INDEX_RE.match(str(stmt or "").strip())
    if not m:
        return ""
    return str(m.group(1) or m.group(2) or "").lower()


def _is_stale_active_index_stmt(stmt: str, table: str) -> bool:
    """是否需要丢弃的旧索引语句：旧严格唯一键、函数表达式索引或待替换的同名项。"""
    text = str(stmt or "")
    if re.search(r"(?is)\bCASE\s+WHEN\b.*\bis_deleted\b", text):
        return True
    spec = _ACTIVE_UNIQUE_BY_TABLE.get(table)
    if not spec:
        return False
    name = _index_stmt_name(text)
    return name in {spec[1].lower(), spec[2].lower()}


def _static_table_indexes(table: str) -> list[tuple[str, bool, list[str], str]]:
    """返回该表内嵌的最新索引规格（含软删表的活跃部分唯一索引）。

    这些规格对应项目 DDL 真相源里声明的最新索引（内嵌在脚本中，不读取
    外部文件），用于补齐 MySQL 旧库没有的二级索引（如 ``jac_notify_outbox``
    的 ``idx_biz``/``idx_recipient``、``jac_rectify_ticket`` 的
    ``idx_supplier``/``idx_d8``）。
    """
    if table in _STATIC_INDEX_CACHE:
        return _STATIC_INDEX_CACHE[table]
    out: list[tuple[str, bool, list[str], str]] = []
    seen: set[str] = set()
    for name, unique, cols, predicate in _STATIC_INDEX_SPECS.get(table, ()):
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append((name, bool(unique), list(cols), predicate))
    active_spec = _ACTIVE_UNIQUE_BY_TABLE.get(table)
    if active_spec:
        key_col, active_name, legacy_name = active_spec
        out = [
            item for item in out
            if item[0].lower() not in {active_name.lower(), legacy_name.lower()}
        ]
        out.append((active_name, True, [key_col], "is_deleted = 0"))
    _STATIC_INDEX_CACHE[table] = out
    return out


def _index_footprint(stmt: str) -> tuple[bool, tuple[str, ...], str] | None:
    """索引去重指纹：(是否唯一, 列名序列, 归一化谓词)。"""
    unique = bool(re.search(r"CREATE\s+UNIQUE\s+INDEX\b", stmt, re.I))
    m = re.search(
        r"\(([^()]*)\)\s*(?:WHERE\s+(.+?))?\s*$",
        stmt.strip(), re.I,
    )
    if not m:
        return None
    cols: list[str] = []
    for part in m.group(1).split(","):
        col = part.strip().strip("`").strip().lower()
        if col:
            cols.append(col)
    if not cols:
        return None
    predicate = _normalize_predicate(m.group(2))
    return (unique, tuple(cols), predicate)


def _merge_static_indexes(
    ddl: list[str], table: str, schema: str, columns: Sequence[str] | None = None,
) -> list[str]:
    # 旧 manifest/DDL 里可能还带着严格唯一索引或 MySQL 8 函数表达式索引：先剔除，
    # 统一由 _static_table_indexes() 的活跃部分唯一索引规格补回。
    out = [
        stmt for stmt in ddl
        if not _is_stale_active_index_stmt(str(stmt or ""), table)
    ]
    parsed = parse_translated_schema(out)
    existing = {n.lower() for n in parsed["indexes"]}
    existing_footprints = {
        fp for stmt in parsed["indexes"].values()
        if (fp := _index_footprint(stmt)) is not None
    }
    allowed_cols = {str(c).lower() for c in (columns or [])}
    for raw_name, unique, cols, predicate in _static_table_indexes(table):
        if allowed_cols and any(c.lower() not in allowed_cols for c in cols):
            continue
        name = mtg.portable_index_name(table, raw_name)
        if name.lower() in existing:
            continue
        footprint = (
            bool(unique), tuple(c.lower() for c in cols),
            _normalize_predicate(predicate),
        )
        if footprint in existing_footprints:
            continue
        kind = "UNIQUE INDEX" if unique else "INDEX"
        col_sql = ", ".join(f"`{c}`" for c in cols)
        suffix = f" WHERE {predicate}" if str(predicate or "").strip() else ""
        out.append(
            f"CREATE {kind} `{name}` ON `{schema}`.`{table}` ({col_sql}){suffix}"
        )
        existing.add(name.lower())
        existing_footprints.add(footprint)
    return out


def _validate_source_tables(cur, dbname: str, tables: Sequence[str]) -> None:
    existing = set(mtg.list_source_tables(cur, dbname))
    missing = [t for t in tables if t not in existing]
    if missing:
        raise SystemExit(
            f"MySQL 源库 {dbname} 缺少表：{', '.join(missing)}。"
            "请确认源库已执行最新 db_schema/DDL，或通过 --tables 指定存在的表。"
        )


def dump_dry_run(args: argparse.Namespace) -> int:
    """只读 MySQL 统计行数，不写任何文件、不连 GaussDB。"""
    tables = resolve_tables(args.tables)
    cfg = mtg.source_config(SOURCE_KEY, args)
    conn = mtg.connect_source(cfg)
    total = 0
    try:
        cur = conn.cursor()
        _validate_source_tables(cur, cfg["database"], tables)
        print(f"源库：MySQL {cfg['host']}:{cfg['port']}/{cfg['database']}")
        for table in tables:
            n = _count_source_rows(cur, table)
            total += n
            print(f"  · {table}: {n} 行")
    finally:
        conn.close()
    print(f"[dry-run] 将导出 {len(tables)} 张表、{total} 行；未写文件，未连接目标库")
    return 0


def dump_to_dir(args: argparse.Namespace, tables: Sequence[str], dump_dir: Path) -> dict[str, Any]:
    """从 MySQL 导出选中表到目录（manifest/JSONL.gz/SHA256SUMS/_schema.sql）。"""
    cfg = mtg.source_config(SOURCE_KEY, args)
    out_dir = Path(dump_dir).expanduser()
    schema = str(args.schema or "").strip() or DEFAULT_TARGET_SCHEMA
    manifest: dict[str, Any] = {
        "format": MANIFEST_FORMAT,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "generator": "sync_recent_changes_to_gaussdb.py",
        "source": {
            "host": cfg["host"],
            "port": cfg["port"],
            "databases": {"archive": cfg["database"]},
        },
        "target": {
            "db": args.db,
            "schema": schema,
            "admin_db": args.admin_db,
        },
        "tables": [],
    }
    conn = mtg.connect_source(cfg)
    total_rows = 0
    try:
        cur = conn.cursor()
        _validate_source_tables(cur, cfg["database"], tables)
        print(f"源库：MySQL {cfg['host']}:{cfg['port']}/{cfg['database']}")
        print(f"目标：GaussDB {args.host}:{args.port}/{args.db} · schema={schema}")
        sdir = out_dir / schema
        sdir.mkdir(parents=True, exist_ok=True)
        ddl_all: list[str] = [
            f"-- schema: {schema}（源库 {cfg['database']}）",
            f"CREATE SCHEMA IF NOT EXISTS `{schema}`;",
        ]

        for table in tables:
            cols_meta = mtg.source_columns(cur, cfg["database"], table)
            cols = [str(c["name"]) for c in cols_meta]
            if not cols:
                raise RuntimeError(f"源表 {cfg['database']}.{table} 没有列")
            create_sql = mtg.source_create_table(cur, cfg["database"], table)
            ddl = [mtg.build_table_ddl(None, create_sql, schema)]
            ddl += mtg.build_index_ddl(None, create_sql, schema, table)
            ddl += mtg.build_comment_ddl(
                schema, table, mtg.source_table_comment(cur, cfg["database"], table), cols_meta,
            )
            ddl = _merge_static_indexes(ddl, table, schema, cols)

            primary_keys = source_primary_keys(cols_meta)
            legacy_pk = source_single_int_pk(cols_meta)
            autoinc = source_autoinc_columns(cur, cfg["database"], table)
            rel = f"{schema}/{table}.jsonl.gz"
            path = out_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            mock_dates = _mock_profile_snapshot_dates(cur, table)
            rows = 0
            skipped_mock = 0
            with gzip.open(path, "wt", encoding="utf-8") as fh:
                for batch in _iter_source_rows(
                    cur, table, cols, args.batch, legacy_pk, primary_keys,
                ):
                    batch_written = 0
                    for r in batch:
                        if table == _MOCK_PROFILE_TABLE and _is_mock_profile_row(r, mock_dates):
                            skipped_mock += 1
                            continue
                        fh.write(json.dumps(
                            [mtg._encode_value(r[c]) for c in cols],
                            ensure_ascii=False, separators=(",", ":"),
                        ))
                        fh.write("\n")
                        batch_written += 1
                    rows += batch_written
                    if args.verbose:
                        print(f"    … {table} {rows}", flush=True)

            total_rows += rows
            manifest["tables"].append({
                "schema": schema,
                "table": table,
                "source_db": cfg["database"],
                "columns": cols,
                "types": [str(c.get("type") or "") for c in cols_meta],
                "pk": legacy_pk,
                "primary_keys": primary_keys,
                "autoinc": autoinc,
                "rows": rows,
                "file": rel,
                "bytes": path.stat().st_size,
                "ddl": ddl,
            })
            ddl_all += [s.rstrip(";") + ";" for s in ddl]
            note = f"（已过滤 mock {skipped_mock} 行）" if skipped_mock else ""
            print(f"  ✓ {schema}.{table}: {rows} 行 → {rel}{note}")

        (sdir / "_schema.sql").write_text("\n\n".join(ddl_all) + "\n", encoding="utf-8")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / mtg.MANIFEST_NAME).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        mtg.write_checksums(out_dir, manifest)
    finally:
        conn.close()

    size = sum(int(t.get("bytes") or 0) for t in manifest["tables"])
    print(
        f"\n导出完成：{len(manifest['tables'])} 张表，{total_rows} 行，"
        f"压缩后 {size / 1048576:.2f} MB\n  目录：{out_dir.resolve()}"
    )
    return manifest


def load_manifest_dir(dump_dir: Path) -> dict[str, Any]:
    path = Path(dump_dir).expanduser() / mtg.MANIFEST_NAME
    if not path.is_file():
        raise SystemExit(f"{path} 不存在 —— 这不是 dump 产物目录")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if int(manifest.get("format") or 0) != MANIFEST_FORMAT:
        raise SystemExit(
            f"产物格式版本 {manifest.get('format')} 与本工具（{MANIFEST_FORMAT}）不一致，"
            "请用同一版工具重新导出"
        )
    mtg.verify_checksums(Path(dump_dir).expanduser())
    return manifest


def _select_manifest_tables(
    manifest: dict[str, Any], raw_tables: str = "",
) -> list[dict[str, Any]]:
    entries = list(manifest.get("tables") or [])
    by_name = {str(t.get("table")): t for t in entries}
    if str(raw_tables or "").strip():
        requested = _split_tables(raw_tables)
        missing = [t for t in requested if t not in by_name]
        if missing:
            raise SystemExit(
                f"--tables 中有不在 dump 清单里的表：{', '.join(missing)}"
            )
        return [by_name[t] for t in requested]
    return entries


# ===========================================================================
# GaussDB schema 补齐
# ===========================================================================
def parse_translated_schema(ddl: Sequence[str]) -> dict[str, Any]:
    """解析迁移工具的翻译后 DDL，得到列定义/索引/注释语句。"""
    create_sql = ""
    for raw in ddl:
        stmt = str(raw or "").strip()
        if re.match(r"(?is)^CREATE\s+TABLE\b", stmt):
            create_sql = stmt.rstrip(";").strip()
            break

    column_defs: dict[str, str] = {}
    if create_sql:
        start = create_sql.find("(")
        end = create_sql.rfind(")")
        body = create_sql[start + 1:end] if start >= 0 and end > start else ""
        for raw_line in body.splitlines():
            line = raw_line.strip().rstrip(",").strip()
            if not line:
                continue
            m = _CREATE_COL_RE.match(line)
            if m:
                column_defs[m.group(1)] = m.group(2).strip()

    indexes: dict[str, str] = {}
    comments: list[str] = []
    column_comments: dict[str, str] = {}
    table_comment: str | None = None
    for raw in ddl:
        stmt = str(raw or "").strip().rstrip(";").strip()
        if not stmt:
            continue
        upper = stmt.upper()
        if upper.startswith("CREATE TABLE"):
            continue
        m_idx = _CREATE_INDEX_RE.match(stmt)
        if m_idx:
            idx_name = m_idx.group(1) or m_idx.group(2)
            if idx_name:
                indexes[str(idx_name)] = stmt
            continue
        if upper.startswith("COMMENT ON TABLE"):
            table_comment = stmt
            comments.append(stmt)
            continue
        if upper.startswith("COMMENT ON COLUMN"):
            ids = re.findall(r"`([^`]+)`", stmt)
            if ids:
                column_comments[ids[-1]] = stmt
            comments.append(stmt)
            continue
        comments.append(stmt)
    return {
        "create_sql": create_sql,
        "column_defs": column_defs,
        "indexes": indexes,
        "comments": comments,
        "column_comments": column_comments,
        "table_comment": table_comment,
    }


def _decl_type_family(text: str) -> str:
    """把列定义/目标 column type 归一成类型族，用于保守的类型差异提示。"""
    t = re.sub(r"\([^)]*\)", " ", str(text or "").lower())
    t = " ".join(t.split())
    t = re.split(
        r"\b(?:not|null|default|auto_increment|primary|unique|comment|"
        r"character\s+set|collate|generated|on\s+update)\b",
        t,
        maxsplit=1,
    )[0].strip()
    aliases = {
        "character varying": "varchar",
        "varchar": "varchar",
        "nvarchar": "varchar",
        "char": "char",
        "character": "char",
        "integer": "integer",
        "int": "integer",
        "bigint": "bigint",
        "smallint": "smallint",
        "tinyint": "smallint",
        "numeric": "numeric",
        "decimal": "numeric",
        "double": "double precision",
        "double precision": "double precision",
        "real": "double precision",
        "float": "double precision",
        "datetime": "timestamp",
        "timestamp": "timestamp",
        "timestamp without time zone": "timestamp",
        "timestamp with time zone": "timestamptz",
        "text": "text",
        "mediumtext": "text",
        "longtext": "text",
        "tinytext": "text",
        "json": "json",
        "date": "date",
        "time": "time",
        "boolean": "boolean",
        "bit": "boolean",
    }
    return aliases.get(t, t)


def plan_schema_patch(
    entry: dict[str, Any],
    target_cols: dict[str, dict[str, Any]],
    target_indexes: set[str],
) -> dict[str, Any]:
    """计算已有目标表的补列/补索引/类型差异（纯函数，便于单测）。"""
    parsed = parse_translated_schema(entry.get("ddl") or [])
    schema = str(entry.get("schema") or "")
    table = str(entry.get("table") or "")
    effective_indexes = dict(parsed["indexes"])
    stale_legacy_indexes: list[str] = []
    active_spec = _ACTIVE_UNIQUE_BY_TABLE.get(table)
    target_lower = {str(x).lower() for x in target_indexes}
    if active_spec:
        key_col, active_name, legacy_name = active_spec
        # 旧严格唯一索引与旧的函数/同名写法都不再作为期望索引；统一以
        # 「仅活跃行唯一」的部分唯一索引为准。
        for idx_name in list(effective_indexes):
            if idx_name.lower() in {active_name.lower(), legacy_name.lower()}:
                effective_indexes.pop(idx_name, None)
        canonical = _active_index_sql(schema, table, active_spec)
        if canonical:
            effective_indexes[active_name] = canonical
        stale_legacy_indexes = [
            str(name) for name in target_indexes
            if str(name).lower() == legacy_name.lower()
        ]
    parsed_view = {**parsed, "indexes": effective_indexes}
    source_cols = [str(c) for c in (entry.get("columns") or [])]
    missing_columns: list[dict[str, Any]] = []
    for col in source_cols:
        if col in target_cols:
            continue
        missing_columns.append({
            "name": col,
            "definition": parsed["column_defs"].get(col),
            "comment": parsed["column_comments"].get(col),
        })
    missing_indexes = [
        {"name": name, "sql": sql}
        for name, sql in effective_indexes.items()
        if name.lower() not in target_lower
    ]
    type_warnings: list[dict[str, str]] = []
    for col in source_cols:
        row = target_cols.get(col)
        if not row:
            continue
        definition = parsed["column_defs"].get(col)
        if not definition:
            continue
        src_type = _decl_type_family(definition)
        tgt_type = _decl_type_family(str(row.get("type") or ""))
        if src_type and tgt_type and src_type != tgt_type:
            type_warnings.append({
                "name": col,
                "source": src_type,
                "target": tgt_type,
                "target_raw": str(row.get("type") or ""),
            })
    return {
        "parsed": parsed_view,
        "missing_columns": missing_columns,
        "missing_indexes": missing_indexes,
        "stale_legacy_indexes": stale_legacy_indexes,
        "type_warnings": type_warnings,
    }


def _target_columns(cur, schema: str, table: str) -> dict[str, dict[str, Any]]:
    cur.execute(_GAUSS_COLUMNS_SQL, (schema, table))
    return {
        str(r.get("name")): dict(r)
        for r in cur.fetchall()
        if r and r.get("name")
    }


def _is_already_exists(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "already exists" in msg
        or "duplicate key name" in msg
        or "duplicate index name" in msg
    )


def apply_schema_patch(
    cur, schema: str, table: str, entry: dict[str, Any], *,
    verbose: bool = False,
) -> dict[str, Any]:
    """让目标表结构跟上源表：缺表建表，旧表补缺列/缺索引/注释。"""
    parsed = parse_translated_schema(entry.get("ddl") or [])
    exists = mtg.target_table_exists(cur, schema, table)
    result: dict[str, Any] = {
        "created": False,
        "added_columns": [],
        "added_indexes": [],
        "dropped_indexes": [],
        "type_warnings": [],
        "warnings": [],
    }
    if not exists:
        create_sql = parsed["create_sql"]
        if not create_sql:
            raise RuntimeError(f"{schema}.{table} 缺少翻译后的 CREATE TABLE DDL")
        cur.execute(create_sql)
        result["created"] = True
        active_spec = _ACTIVE_UNIQUE_BY_TABLE.get(table)
        for raw in (entry.get("ddl") or []):
            stmt = str(raw or "").strip()
            if not stmt or re.match(r"(?is)^CREATE\s+TABLE\b", stmt):
                continue
            # 软删表的旧严格唯一索引/MySQL 8 函数索引不直接执行，稍后统一
            # 创建规范的 WHERE is_deleted = 0 部分唯一索引。
            if active_spec and _is_stale_active_index_stmt(stmt, table):
                continue
            try:
                cur.execute(stmt)
            except Exception as exc:  # noqa: BLE001 - 索引/注释失败只告警
                if _is_already_exists(exc):
                    continue
                result["warnings"].append(f"{stmt}: {exc}")
                print(f"    ! 目标对象创建告警 {schema}.{table}: {exc}")
        if active_spec:
            active_sql = _active_index_sql(schema, table, active_spec)
            if active_sql:
                try:
                    cur.execute(active_sql)
                    result["added_indexes"].append(active_spec[1])
                except Exception as exc:  # noqa: BLE001
                    if not _is_already_exists(exc):
                        result["warnings"].append(f"{active_sql}: {exc}")
                        print(f"    ! 活跃唯一索引创建失败 {schema}.{table}: {exc}")
        print(f"  + 建表 {schema}.{table}")
        return result

    target_cols = _target_columns(cur, schema, table)
    target_indexes = mtg.target_index_names(cur, schema, table)
    plan = plan_schema_patch(entry, target_cols, target_indexes)
    result["type_warnings"] = plan["type_warnings"]
    for warn in plan["type_warnings"]:
        print(
            f"    ! 已存在列类型差异（不自动改列）{schema}.{table}.{warn['name']}: "
            f"源={warn['source']} 目标={warn['target_raw']}"
        )

    for item in plan["missing_columns"]:
        col = item["name"]
        definition = item.get("definition")
        if not definition:
            result["warnings"].append(f"缺少列定义，跳过 {schema}.{table}.{col}")
            print(f"    ! 无法从 DDL 解析列定义，跳过补列 {schema}.{table}.{col}")
            continue
        try:
            cur.execute(
                f"ALTER TABLE `{schema}`.`{table}` "
                f"ADD COLUMN `{col}` {definition}"
            )
            comment = item.get("comment")
            if comment:
                try:
                    cur.execute(comment)
                except Exception as exc:  # noqa: BLE001 - 注释失败不影响列
                    result["warnings"].append(f"{comment}: {exc}")
            result["added_columns"].append(col)
            print(f"    + 补列 {schema}.{table}.{col}")
        except Exception as exc:  # noqa: BLE001
            if _is_already_exists(exc):
                continue
            result["warnings"].append(f"补列失败 {col}: {exc}")
            print(f"    ! 补列失败 {schema}.{table}.{col}: {exc}")

    for item in plan["missing_indexes"]:
        try:
            cur.execute(item["sql"])
            result["added_indexes"].append(item["name"])
            print(f"    + 补索引 {schema}.{table}.{item['name']}")
        except Exception as exc:  # noqa: BLE001
            if _is_already_exists(exc):
                continue
            result["warnings"].append(f"补索引失败 {item['name']}: {exc}")
            print(f"    ! 补索引失败 {schema}.{table}.{item['name']}: {exc}")

    active_spec = _ACTIVE_UNIQUE_BY_TABLE.get(table)
    if active_spec:
        _key_col, active_name, legacy_name = active_spec
        target_lower = {str(x).lower() for x in target_indexes}
        if legacy_name.lower() in target_lower:
            # 必须确认新部分唯一索引已存在，才允许清理旧严格唯一索引；
            # 确认失败时宁可保留旧索引，避免出现「活跃业务键不再唯一」的窗口。
            refreshed: set[str] | None = None
            try:
                refreshed = set(mtg.target_index_names(cur, schema, table) or set())
            except Exception as exc:  # noqa: BLE001
                result["warnings"].append(
                    f"确认活跃唯一索引失败 {active_name}: {exc}"
                )
                print(f"    ! 确认活跃唯一索引失败 {schema}.{table}: {exc}")
            refreshed_lower = {str(x).lower() for x in (refreshed or set())}
            active_confirmed = (
                active_name.lower() in refreshed_lower
                or active_name.lower() in target_lower
            )
            if active_confirmed:
                actual_legacy = next(
                    (
                        str(x) for x in (refreshed or set()) | set(target_indexes)
                        if str(x).lower() == legacy_name.lower()
                    ),
                    legacy_name,
                )
                try:
                    cur.execute(
                        f"DROP INDEX IF EXISTS `{schema}`.`{actual_legacy}`"
                    )
                    result["dropped_indexes"].append(actual_legacy)
                    print(
                        f"    - 删除旧严格唯一索引 {schema}.{table}.{actual_legacy}"
                    )
                except Exception as exc:  # noqa: BLE001
                    result["warnings"].append(
                        f"删除旧严格唯一索引失败 {actual_legacy}: {exc}"
                    )
                    print(
                        f"    ! 删除旧严格唯一索引失败 {schema}.{table}."
                        f"{actual_legacy}: {exc}"
                    )
            else:
                msg = (
                    f"活跃唯一索引 {active_name} 尚未确认存在，"
                    f"保留旧严格唯一索引 {legacy_name}"
                )
                result["warnings"].append(msg)
                print(f"    ! {schema}.{table}: {msg}")

    # 注释语句幂等：更新已有表/新列的表注释与列注释
    for stmt in parsed["comments"]:
        try:
            cur.execute(stmt)
        except Exception as exc:  # noqa: BLE001
            if verbose:
                print(f"    ! 注释更新跳过 {schema}.{table}: {exc}")
    return result


# ===========================================================================
# 数据写入与校验
# ===========================================================================
def build_upsert_sql(
    schema: str, table: str, columns: Sequence[str], key_columns: Sequence[str],
) -> str:
    ph = PLACEHOLDER
    col_sql = ", ".join(f"`{c}`" for c in columns)
    values_sql = ", ".join([ph] * len(columns))
    base = f"INSERT INTO `{schema}`.`{table}` ({col_sql}) VALUES ({values_sql})"
    key_set = {str(c).lower() for c in key_columns}
    updates = [c for c in columns if str(c).lower() not in key_set]
    if not updates:
        return base
    update_sql = ", ".join(f"`{c}`=VALUES(`{c}`)" for c in updates)
    return f"{base} ON DUPLICATE KEY UPDATE {update_sql}"


def write_manifest_rows(
    t_cur,
    dump_dir: Path,
    entry: dict[str, Any],
    batch: int,
    *,
    upsert: bool = True,
    verbose: bool = False,
) -> int:
    """把单表 gzip JSONL 写入目标表；默认执行 M 兼容 upsert。"""
    schema = str(entry["schema"])
    table = str(entry["table"])
    cols = [str(c) for c in entry["columns"]]
    key_cols = entry.get("primary_keys") or entry.get("pk") or []
    if upsert:
        sql = build_upsert_sql(schema, table, cols, key_cols)
    else:
        ph = PLACEHOLDER
        col_sql = ", ".join(f"`{c}`" for c in cols)
        values_sql = ", ".join([ph] * len(cols))
        sql = f"INSERT INTO `{schema}`.`{table}` ({col_sql}) VALUES ({values_sql})"

    path = Path(dump_dir).expanduser() / str(entry["file"])
    if table == _MOCK_PROFILE_TABLE:
        kept, skipped = _read_profile_rows_filtered(path, cols)
        expected = int(entry.get("rows") or 0)
        if len(kept) + skipped != expected:
            raise RuntimeError(
                f"{schema}.{table} 实际读取 {len(kept) + skipped} 行，"
                f"与清单 rows={expected} 不一致"
            )
        written = 0
        for i in range(0, len(kept), max(1, int(batch or 1))):
            chunk = [vals for _line_no, vals in kept[i:i + max(1, int(batch or 1))]]
            t_cur.executemany(sql, chunk)
            written += len(chunk)
            if verbose:
                print(f"    … {table} {written}", flush=True)
        if skipped:
            print(f"    · {schema}.{table} 已跳过本地 mock 行 {skipped} 行（不写入 GaussDB）")
        return written
    written = 0
    buf: list[tuple[Any, ...]] = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if len(row) != len(cols):
                raise RuntimeError(
                    f"{path.name} 第 {line_no} 行列数 {len(row)} 与清单列数 {len(cols)} 不一致"
                )
            buf.append(tuple(mtg._decode_value(v) for v in row))
            if len(buf) >= batch:
                t_cur.executemany(sql, buf)
                written += len(buf)
                buf.clear()
                if verbose:
                    print(f"    … {table} {written}", flush=True)
    if buf:
        t_cur.executemany(sql, buf)
        written += len(buf)
    expected = int(entry.get("rows") or 0)
    if written != expected:
        raise RuntimeError(
            f"{schema}.{table} 实际读取 {written} 行，与清单 rows={expected} 不一致"
        )
    return written


def _entry_unique_specs(entry: dict[str, Any]) -> list[tuple[list[str], str]]:
    """从清单 DDL 提取唯一索引列集合（用于 upsert 冲突后的逐行回退合并）。"""
    parsed = parse_translated_schema(entry.get("ddl") or [])
    out: list[tuple[list[str], str]] = []
    seen: set[tuple[str, ...]] = set()
    for stmt in parsed.get("indexes", {}).values():
        if not re.search(r"CREATE\s+UNIQUE\s+INDEX\b", str(stmt), re.I):
            continue
        m = re.search(
            r"\(([^()]*)\)\s*(?:WHERE\s+(.+?))?\s*$", str(stmt).strip(), re.I,
        )
        if not m:
            continue
        cols = [
            p.strip().strip("`\"")
            for p in m.group(1).split(",")
            if p.strip()
        ]
        if not cols:
            continue
        key = tuple(c.lower() for c in cols)
        if key in seen:
            continue
        seen.add(key)
        out.append((cols, str(m.group(2) or "").strip()))
    return out


def _partial_predicate_applies(row_map: dict[str, Any], predicate: str) -> bool:
    pred = _normalize_predicate(predicate)
    if not pred:
        return True
    m = re.fullmatch(r"is_deleted\s*=\s*0", pred)
    if m:
        value = row_map.get("is_deleted")
        if isinstance(value, bool):
            return value is False
        if value is None:
            return False
        return str(value).strip() in {"0", "0.0"}
    return True


def _fetch_existing_row(
    cur, schema: str, table: str, cols: Sequence[str],
    where_cols: Sequence[str], where_vals: Sequence[Any],
) -> dict[str, Any] | None:
    if not where_cols or any(v is None for v in where_vals):
        return None
    col_sql = ", ".join(f"`{c}`" for c in cols)
    where_sql = " AND ".join(f"`{c}` = %s" for c in where_cols)
    cur.execute(
        f"SELECT {col_sql} FROM `{schema}`.`{table}` WHERE {where_sql} LIMIT 1",
        tuple(where_vals),
    )
    row = cur.fetchone()
    if not row:
        return None
    if hasattr(row, "keys"):
        return {c: row[c] for c in cols}
    return dict(zip(cols, row))


def _values_equal(source: Any, target: Any) -> bool:
    if source == target:
        return True
    if source is None or target is None:
        return False
    return str(source).strip() == str(target).strip()


def write_manifest_rows_merge(
    t_cur,
    dump_dir: Path,
    entry: dict[str, Any],
    batch: int = 0,
    *,
    verbose: bool = False,
) -> int:
    """不依赖 ``ON DUPLICATE KEY UPDATE`` 的逐行合并兜底。

    某些 GaussDB M 兼容实现对多唯一键/非主键唯一键冲突的 ON DUPLICATE
    KEY UPDATE 处理不完整。这里改为：
    1. 先按清单声明的唯一索引查现有行（优先自然唯一键匹配，避免主键被
       目标库另一业务实体占用时把该行改成冲突值）；
    2. 唯一键都不命中时再按主键查现有行；
    3. 命中后只 UPDATE 值确实发生变化的非主键列（避免把唯一键列更新成
       相同值触发唯一索引自冲突），并保留目标库现有主键；
    4. 都不命中才 INSERT。
    """
    schema = str(entry["schema"])
    table = str(entry["table"])
    cols = [str(c) for c in entry["columns"]]
    pk_cols = [str(c) for c in (entry.get("primary_keys") or entry.get("pk") or [])]
    if not pk_cols:
        raise RuntimeError(f"{schema}.{table} 缺少主键，无法执行逐行合并兜底")
    pk_lower = {c.lower() for c in pk_cols}
    update_cols = [c for c in cols if c.lower() not in pk_lower]
    unique_specs = [
        (uk_cols, pred)
        for uk_cols, pred in _entry_unique_specs(entry)
        if {c.lower() for c in uk_cols} != pk_lower
    ]
    ph = PLACEHOLDER
    col_sql = ", ".join(f"`{c}`" for c in cols)
    values_sql = ", ".join([ph] * len(cols))
    insert_sql = (
        f"INSERT INTO `{schema}`.`{table}` ({col_sql}) VALUES ({values_sql})"
    )
    pk_where = " AND ".join(f"`{c}` = {ph}" for c in pk_cols)

    path = Path(dump_dir).expanduser() / str(entry["file"])
    written = 0
    skipped_profile_rows = 0
    if table == _MOCK_PROFILE_TABLE:
        source_rows, skipped_profile_rows = _read_profile_rows_filtered(path, cols)
        line_iter = iter(source_rows)
    else:
        def _iter_values():
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                for line_no, line in enumerate(fh, 1):
                    if not line.strip():
                        continue
                    raw_row = json.loads(line)
                    if len(raw_row) != len(cols):
                        raise RuntimeError(
                            f"{path.name} 第 {line_no} 行列数 {len(raw_row)} 与清单列数 {len(cols)} 不一致"
                        )
                    yield line_no, tuple(mtg._decode_value(v) for v in raw_row)
        line_iter = _iter_values()

    for line_no, row_values in line_iter:
            row_map = dict(zip(cols, row_values))

            existing_row: dict[str, Any] | None = None
            for uk_cols, pred in unique_specs:
                if not _partial_predicate_applies(row_map, pred):
                    continue
                if any(row_map.get(c) is None for c in uk_cols):
                    continue
                existing_row = _fetch_existing_row(
                    t_cur, schema, table, cols, uk_cols,
                    [row_map[c] for c in uk_cols],
                )
                if existing_row is not None:
                    break
            if existing_row is None:
                existing_row = _fetch_existing_row(
                    t_cur, schema, table, cols, pk_cols,
                    [row_map[c] for c in pk_cols],
                )

            if existing_row is not None:
                existing_pk = tuple(existing_row[c] for c in pk_cols)
                changed_cols = [
                    c for c in update_cols
                    if not _values_equal(row_map[c], existing_row.get(c))
                ]
                if changed_cols:
                    set_sql = ", ".join(f"`{c}` = {ph}" for c in changed_cols)
                    t_cur.execute(
                        f"UPDATE `{schema}`.`{table}` SET {set_sql} "
                        f"WHERE {pk_where}",
                        tuple(row_map[c] for c in changed_cols)
                        + tuple(existing_pk),
                    )
            else:
                t_cur.execute(insert_sql, row_values)
            written += 1
            if verbose:
                print(f"    … {table} {written}", flush=True)
    expected = int(entry.get("rows") or 0)
    if written + skipped_profile_rows != expected:
        raise RuntimeError(
            f"{schema}.{table} 实际读取 {written + skipped_profile_rows} 行，"
            f"与清单 rows={expected} 不一致"
        )
    return written


def _target_connect_tx(args: argparse.Namespace, schema: str):
    """目标写连接：关 autocommit，便于按表提交/回滚。"""
    cfg = mtg.target_config(args, args.db)
    cfg["schema"] = schema
    cfg["search_path"] = f"{schema},public"
    return _connect_gauss(cfg, autocommit=False)


def _ensure_target_schema(args: argparse.Namespace, schemas: Sequence[str]) -> None:
    admin = mtg.connect_target(args, database=args.admin_db)
    try:
        mtg.ensure_database(admin, args.db, args)
    finally:
        admin.close()
    conn = mtg.connect_target(args, database=args.db)
    try:
        cur = conn.cursor()
        for schema in schemas:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS `{schema}`")
            print(f"  schema 就绪：{schema}")
    finally:
        conn.close()


def _reset_autoinc(cur, schema: str, table: str, autoinc: Sequence[str]) -> int:
    ok_count = 0
    for col in autoinc:
        cur.execute(f"SELECT COALESCE(MAX(`{col}`), 0) AS m FROM `{schema}`.`{table}`")
        row = cur.fetchone() or {}
        nxt = int(next(iter(row.values()), 0) or 0) + 1
        ok, detail = mtg.reset_autoinc_column(cur, schema, table, col, nxt)
        if ok:
            ok_count += 1
            print(f"    · 自增 {schema}.{table}.{col} → {nxt}（{detail}）")
        else:
            print(f"    ! 自增重置失败 {schema}.{table}.{col}: {detail}")
    return ok_count


def _verify_counts(cur, tables: Sequence[dict[str, Any]]) -> list[str]:
    mismatches: list[str] = []
    for entry in tables:
        schema = str(entry["schema"])
        table = str(entry["table"])
        cur.execute(f"SELECT COUNT(*) AS n FROM `{schema}`.`{table}`")
        row = cur.fetchone() or {}
        actual = int(next(iter(row.values()), 0) or 0)
        expected = int(entry.get("_effectiveRows", entry.get("rows")) or 0)
        if actual != expected:
            mismatches.append(f"{schema}.{table}: 期望 {expected} / 实际 {actual}")
            print(f"  ✗ 行数不一致 {schema}.{table}: 清单 {expected}，目标 {actual}")
        else:
            print(f"  ✓ 行数一致 {schema}.{table}: {actual}")
    return mismatches


def _schema_failure_detail(plan: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for item in plan.get("missing_columns") or []:
        out.append(f"缺列 {item.get('name')}")
    for item in plan.get("missing_indexes") or []:
        out.append(f"缺索引 {item.get('name')}")
    for legacy in plan.get("stale_legacy_indexes") or []:
        out.append(f"旧严格唯一索引仍存在 {legacy}")
    for warn in plan.get("type_warnings") or []:
        out.append(
            f"类型差异(仅告警) {warn.get('name')}: 源={warn.get('source')} "
            f"目标={warn.get('target_raw')}"
        )
    return out


def check_target_schema(
    args: argparse.Namespace,
    manifest: dict[str, Any],
    dump_dir: Path,
    tables: Sequence[dict[str, Any]],
) -> int:
    """只读检查目标 GaussDB 与 dump 清单的表/列/索引差异，不执行任何写操作。"""
    if not tables:
        print("没有可检查的表")
        return 0
    by_schema: dict[str, list[dict[str, Any]]] = {}
    for entry in tables:
        by_schema.setdefault(str(entry["schema"]), []).append(entry)
    failures: list[str] = []
    checked_tables = 0
    checked_cols = 0
    checked_indexes = 0
    warnings = 0
    for schema in sorted(by_schema):
        entries = by_schema[schema]
        conn = mtg.connect_target(args, schema=schema)
        try:
            cur = conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                checked_tables += 1
                try:
                    exists = mtg.target_table_exists(cur, schema, table)
                    if not exists:
                        msg = f"{schema}.{table}: 缺表"
                        failures.append(msg)
                        print(f"  ✗ {msg}")
                        continue
                    cols = _target_columns(cur, schema, table)
                    idx = mtg.target_index_names(cur, schema, table)
                    plan = plan_schema_patch(entry, cols, idx)
                    checked_cols += len(entry.get("columns") or [])
                    checked_indexes += len(plan.get("parsed", {}).get("indexes") or {})
                    issues = _schema_failure_detail(plan)
                    hard = [x for x in issues if not x.startswith("类型差异(仅告警)")]
                    warnings += len(issues) - len(hard)
                    if hard:
                        failures.append(f"{schema}.{table}: " + "; ".join(hard))
                        print(f"  ✗ {schema}.{table}: " + "; ".join(hard))
                    else:
                        print(f"  ✓ {schema}.{table}: 结构一致")
                    for issue in issues:
                        if issue.startswith("类型差异(仅告警)"):
                            print(f"    ! {schema}.{table}: {issue}")
                except Exception as exc:  # noqa: BLE001
                    info = error_info(exc)
                    msg = f"{schema}.{table}: 检查失败 {info.get('code')} {info.get('message')}"
                    failures.append(msg)
                    print(f"  ✗ {msg}")
        finally:
            conn.close()
    print(
        f"schema 检查完成：表 {checked_tables} 张，列 {checked_cols} 个，索引 {checked_indexes} 个，"
        f"类型告警 {warnings} 条，硬缺口 {len(failures)} 项"
    )
    if failures:
        print("发现 schema 缺口（只读检查，未写入任何数据/DDL）：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("schema 检查通过：目标库无缺表/缺列/缺索引")
    return 0


def load_dump_to_target(
    args: argparse.Namespace,
    manifest: dict[str, Any],
    dump_dir: Path,
    tables: Sequence[dict[str, Any]],
) -> int:
    """补齐目标 schema/列/索引后写入数据、重置自增、可选核验。"""
    if not tables:
        print("没有可导入的表")
        return 0
    by_schema: dict[str, list[dict[str, Any]]] = {}
    for entry in tables:
        by_schema.setdefault(str(entry["schema"]), []).append(entry)

    for entry in tables:
        if str(entry.get("table")) == _MOCK_PROFILE_TABLE:
            entry["_effectiveRows"] = _effective_manifest_rows(dump_dir, entry)
    _ensure_target_schema(args, sorted(by_schema))
    failed: list[str] = []
    created = added_cols = added_idx = written_total = 0

    for schema in sorted(by_schema):
        entries = by_schema[schema]
        print(f"\n=== import schema: {schema} ===")

        # 1) schema/列/索引补齐：autocommit 连接，单条 DDL 失败不影响后续对象
        schema_conn = mtg.connect_target(args, schema=schema)
        try:
            cur = schema_conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                try:
                    info = apply_schema_patch(
                        cur, schema, table, entry, verbose=args.verbose,
                    )
                    created += 1 if info.get("created") else 0
                    added_cols += len(info.get("added_columns") or [])
                    added_idx += len(info.get("added_indexes") or [])
                except Exception as exc:  # noqa: BLE001
                    info = error_info(exc)
                    failed.append(f"{schema}.{table}:schema")
                    print(
                        f"  ✗ 结构补齐失败 {schema}.{table}: "
                        f"{info.get('code')} {info.get('message')}"
                    )
                    if not args.keep_going:
                        return 1
        finally:
            schema_conn.close()

        # 2) 数据写入：每张表独立事务，失败回滚该表
        data_conn = _target_connect_tx(args, schema)
        table_failed: set[str] = set()
        try:
            cur = data_conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                if f"{schema}.{table}:schema" in failed:
                    table_failed.add(table)
                    continue
                try:
                    if args.truncate:
                        cur.execute(f"TRUNCATE TABLE `{schema}`.`{table}`")
                    fallback_merge = False
                    try:
                        n = write_manifest_rows(
                            cur, dump_dir, entry, args.batch,
                            upsert=not args.truncate, verbose=args.verbose,
                        )
                    except Exception as write_exc:  # noqa: BLE001
                        info = error_info(write_exc)
                        code = str(info.get("sqlstate") or info.get("code") or "")
                        if args.truncate or code != "23505":
                            raise
                        # GaussDB M 兼容实现对非主键唯一键冲突的 ON DUPLICATE KEY
                        # UPDATE 行为不稳定；该表回滚后改用逐行匹配 UPDATE/INSERT。
                        data_conn.rollback()
                        cur = data_conn.cursor()
                        fallback_merge = True
                        print(
                            f"    · {schema}.{table} upsert 命中唯一键冲突（23505），"
                            "改用逐行匹配更新/插入"
                        )
                        n = write_manifest_rows_merge(
                            cur, dump_dir, entry, args.batch, verbose=args.verbose,
                        )
                    data_conn.commit()
                    written_total += n
                    mode = (
                        "truncate + insert" if args.truncate
                        else ("逐行合并" if fallback_merge else "upsert")
                    )
                    print(f"  ✓ {schema}.{table}: {n} 行（{mode}）")
                except Exception as exc:  # noqa: BLE001
                    data_conn.rollback()
                    table_failed.add(table)
                    failed.append(f"{schema}.{table}:data")
                    info = error_info(exc)
                    print(
                        f"  ✗ 写入失败 {schema}.{table}: "
                        f"{info.get('code')} {info.get('message')}"
                    )
                    if not args.keep_going:
                        return 1
        finally:
            data_conn.close()

        # 3) 自增重置：必须在 autocommit 连接上做（旧版策略会尝试失败的兜底语句）
        reset_conn = mtg.connect_target(args, schema=schema)
        try:
            cur = reset_conn.cursor()
            for entry in entries:
                table = str(entry["table"])
                if table in table_failed:
                    continue
                autoinc = entry.get("autoinc") or []
                if autoinc:
                    _reset_autoinc(cur, schema, table, autoinc)
            if args.verify:
                verify_conn = cur
                mismatches = _verify_counts(
                    verify_conn, [e for e in entries if str(e["table"]) not in table_failed],
                )
                if mismatches:
                    failed.extend(mismatches)
        finally:
            reset_conn.close()

    print(
        f"\n同步完成：新建 {created} 张，补列 {added_cols} 个，补索引 {added_idx} 个，"
        f"写入 {written_total} 行"
    )
    if failed:
        print("失败/不一致项：" + ", ".join(failed))
        return 1
    if args.verify:
        print("行数核对全部通过")
    return 0


# ===========================================================================
# CLI 入口
# ===========================================================================
def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.dump_only and args.load_only:
        print("--dump-only 和 --load-only 只能二选一")
        return 2
    if args.check_schema and args.dump_only:
        print("--check-schema 不能与 --dump-only 同时使用")
        return 2
    if args.check_schema:
        args.load_only = True
    if int(args.batch) <= 0:
        print("--batch 必须大于 0")
        return 2

    do_dump = bool(args.dump_only) or not args.load_only
    do_load = bool(args.load_only) or not args.dump_only

    args.db_explicit = bool(args.db)
    args.db = args.db or DEFAULT_TARGET_DB
    args.schema_explicit = bool(args.schema)
    args.schema = str(args.schema or DEFAULT_TARGET_SCHEMA).strip()
    if not args.schema:
        args.schema = DEFAULT_TARGET_SCHEMA

    if not args.dump_dir:
        if args.load_only:
            print("--load-only 必须指定 --dump-dir")
            return 2
        args.dump_dir = str(
            ROOT / "db_dump" / f"recent_changes_{datetime.now():%Y%m%d_%H%M%S}"
        )
    dump_dir = Path(args.dump_dir).expanduser()

    if args.dry_run:
        if do_dump:
            rc = dump_dry_run(args)
            if rc != 0:
                return rc
        if do_load:
            if args.load_only:
                manifest = load_manifest_dir(dump_dir)
                tables = _select_manifest_tables(manifest, args.tables)
                schemas = {str(t["schema"]) for t in tables}
                if args.schema_explicit and schemas != {args.schema}:
                    raise SystemExit(
                        f"manifest schema={sorted(schemas)} 与 --schema={args.schema} 不一致"
                    )
                print(
                    f"\n[dry-run] 将导入 {len(tables)} 张表、"
                    f"{sum(int(t.get('rows') or 0) for t in tables)} 行；"
                    f"目标 {args.db} schema={','.join(sorted(schemas))}"
                )
                for entry in tables:
                    exists = (dump_dir / str(entry["file"])).is_file()
                    print(
                        f"  {'✓' if exists else '✗'} {entry['schema']}.{entry['table']}: "
                        f"{entry.get('rows', 0)} 行"
                    )
            print("[dry-run] 未连接目标 GaussDB，未写入任何数据")
        return 0

    manifest: dict[str, Any] | None = None
    if do_dump:
        tables = resolve_tables(args.tables)
        manifest = dump_to_dir(args, tables, dump_dir)

    if do_load:
        if manifest is None:
            manifest = load_manifest_dir(dump_dir)
        tables = _select_manifest_tables(manifest, args.tables)
        if not tables:
            print("dump 清单里没有表可导入")
            return 1
        schemas = {str(t["schema"]) for t in tables}
        # 若是本次新 dump，schema 已按 args.schema 写入；load-only 时校验显式冲突
        if args.load_only and len(schemas) == 1 and args.schema_explicit:
            only_schema = next(iter(schemas))
            if only_schema != args.schema:
                raise SystemExit(
                    f"dump 清单 schema={only_schema} 与目标 --schema={args.schema} 不一致"
                )
        if args.check_schema:
            if args.truncate or args.verify:
                print("--check-schema 模式不执行写入，忽略 --truncate/--verify")
            return check_target_schema(args, manifest, dump_dir, tables)
        return load_dump_to_target(args, manifest, dump_dir, tables)

    return 0


if __name__ == "__main__":
    sys.exit(main())
