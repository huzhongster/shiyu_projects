#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""列出**生产环境**数据库里的所有表。

连接参数从 ``config/db_config.json`` 读取，默认使用 ``production`` profile；
可用 ``MES_DB_PROFILE`` / ``MES_DB_*`` 环境变量覆盖。源码不再保存口令。

依赖：``pymssql`` 或 ``pyodbc``（二者有其一即可，优先 pyodbc）。

用法::

    python tools/list_prod_tables.py                      # 全部表
    python tools/list_prod_tables.py --like '%MES%'       # 只看名字含 MES 的
    python tools/list_prod_tables.py --include-views      # 连视图一起列
    python tools/list_prod_tables.py --columns            # 附上每张表的字段清单
    python tools/list_prod_tables.py --json -o tables.json
    python tools/list_prod_tables.py --csv  -o tables.csv

安全说明：只执行 ``sys.*`` 元数据查询（SELECT），用完必然 rollback + close，
不写、不改、不 DDL。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import time
from pathlib import Path
from typing import Any

# ─────────────────────────────────────────────────────────────────────────────
# 生产环境连接参数：从 config/db_config.json + 环境变量读取，源码不再保存口令。
# ─────────────────────────────────────────────────────────────────────────────
def _load_prod() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[1]
    raw: dict[str, Any] = {}
    try:
        loaded = json.loads((root / "config" / "db_config.json").read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            raw = loaded
    except (OSError, json.JSONDecodeError):
        raw = {}
    profile = str(os.getenv("MES_DB_PROFILE") or "production").strip().lower()
    profiles = raw.get("profiles") if isinstance(raw.get("profiles"), dict) else {}
    block = profiles.get(profile) if isinstance(profiles, dict) else {}
    merged = {**raw, **(block if isinstance(block, dict) else {})}
    return {
        "server": os.getenv("MES_DB_SERVER") or merged.get("server") or "127.0.0.1",
        "port": int(os.getenv("MES_DB_PORT") or merged.get("port") or 1433),
        "user": os.getenv("MES_DB_USER") or merged.get("user") or "read_user",
        "password": os.getenv("MES_DB_PASSWORD") or merged.get("password") or "",
        "database": os.getenv("MES_DB_NAME") or merged.get("database") or "HSMES_FengMei_SH_MP",
        "timeout": int(merged.get("timeout_s") or 30),
        "encrypt": "yes",
        "trust_server_certificate": "yes",
    }


PROD: dict[str, Any] = _load_prod()

#: 表 / 视图 + 估算行数 + 列数。视图没有分区信息，行数记 0。
SQL_OBJECTS = """
SELECT  s.name                            AS schema_name,
        o.name                            AS object_name,
        CASE o.type WHEN 'U' THEN 'table' ELSE 'view' END AS object_type,
        o.create_date                     AS create_date,
        o.modify_date                     AS modify_date,
        COALESCE(p.row_count, 0)          AS row_count,
        COALESCE(c.column_count, 0)       AS column_count
FROM sys.objects AS o
JOIN sys.schemas AS s ON s.schema_id = o.schema_id
LEFT JOIN (
    SELECT object_id, SUM(rows) AS row_count
    FROM sys.partitions
    WHERE index_id IN (0, 1)          -- 0=堆, 1=聚集索引；其余是二级索引会重复计数
    GROUP BY object_id
) AS p ON p.object_id = o.object_id
LEFT JOIN (
    SELECT object_id, COUNT(*) AS column_count
    FROM sys.columns
    GROUP BY object_id
) AS c ON c.object_id = o.object_id
WHERE o.is_ms_shipped = 0
  AND o.type IN ({types})
  {like_clause}
ORDER BY s.name, o.name
"""

SQL_COLUMNS = """
SELECT  s.name        AS schema_name,
        o.name        AS object_name,
        c.column_id   AS ordinal,
        c.name        AS column_name,
        ty.name       AS data_type,
        c.max_length  AS max_length,
        c.is_nullable AS is_nullable
FROM sys.columns AS c
JOIN sys.objects AS o ON o.object_id = c.object_id
JOIN sys.schemas AS s ON s.schema_id = o.schema_id
JOIN sys.types   AS ty ON ty.user_type_id = c.user_type_id
WHERE o.is_ms_shipped = 0
  AND o.type IN ({types})
  {like_clause}
ORDER BY s.name, o.name, c.column_id
"""


class _Unavailable(Exception):
    """某个驱动不可用（未安装 / 无 ODBC 驱动）——可以继续试下一个。"""


# ─────────────────────────────────────────────────────────────────────────────
# 连接（pyodbc 优先，缺失则退回 pymssql；两条路都不依赖任何配置文件）
# ─────────────────────────────────────────────────────────────────────────────
def _try_pyodbc(cfg: dict[str, Any]):
    try:
        import pyodbc
    except Exception as exc:  # 未安装
        raise _Unavailable(f"pyodbc 不可用：{exc}") from exc
    if not pyodbc.drivers():
        raise _Unavailable("pyodbc 已安装但系统没有 ODBC 驱动")
    driver = next((d for d in pyodbc.drivers() if "SQL Server" in d), pyodbc.drivers()[0])
    conn_str = (
        f"DRIVER={{{driver}}};"
        f"SERVER={cfg['server']},{cfg['port']};"
        f"DATABASE={cfg['database']};"
        f"UID={cfg['user']};PWD={cfg['password']};"
        f"Encrypt={cfg['encrypt']};TrustServerCertificate={cfg['trust_server_certificate']};"
    )
    return pyodbc.connect(conn_str, timeout=cfg["timeout"]), f"pyodbc ({driver})"


def _try_pymssql(cfg: dict[str, Any]):
    try:
        import pymssql
    except Exception as exc:
        raise _Unavailable(f"pymssql 不可用：{exc}") from exc
    conn = pymssql.connect(
        server=cfg["server"],
        port=str(cfg["port"]),
        user=cfg["user"],
        password=cfg["password"],
        database=cfg["database"],
        timeout=cfg["timeout"],
        login_timeout=min(15, cfg["timeout"]),
        charset="UTF-8",
        appname="mes-list-tables-readonly",
    )
    return conn, "pymssql"


def connect(cfg: dict[str, Any]):
    """返回 (conn, 驱动描述)。优先 pyodbc，不可用则 pymssql。"""
    errors: list[str] = []
    for attempt in (_try_pyodbc, _try_pymssql):
        try:
            return attempt(cfg)
        except _Unavailable as exc:
            errors.append(str(exc))
    raise RuntimeError("没有可用的 SQL Server 驱动：" + "；".join(errors))


def run_query(cfg: dict[str, Any], sql: str) -> tuple[list[dict[str, Any]], str, int]:
    """执行一条只读查询，返回 (行, 驱动描述, 耗时 ms)。"""
    started = time.time()
    conn, driver = connect(cfg)
    try:
        cursor = conn.cursor()
        try:
            cursor.timeout = cfg["timeout"]  # pyodbc 认这个属性
        except Exception:
            pass
        cursor.execute(sql)
        headers = [d[0] for d in cursor.description]
        rows = [dict(zip(headers, row)) for row in cursor.fetchall()]
        return rows, driver, int((time.time() - started) * 1000)
    finally:
        try:
            conn.rollback()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# SQL / 输出
# ─────────────────────────────────────────────────────────────────────────────
def build_sql(template: str, include_views: bool, like: str) -> str:
    types = "'U','V'" if include_views else "'U'"
    like_clause = ""
    if like:
        escaped = like.replace("'", "''")
        like_clause = f"AND o.name LIKE N'{escaped}'"
    return template.format(types=types, like_clause=like_clause)


def render_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "（没有匹配的表）"
    header = ("schema", "table / view", "type", "columns", "rows(est)", "created")
    body = [
        (
            str(r["schema_name"]),
            str(r["object_name"]),
            str(r["object_type"]),
            str(r["column_count"]),
            f"{int(r['row_count']):,}",
            str(r["create_date"])[:19],
        )
        for r in rows
    ]
    widths = [max(len(header[i]), *(len(b[i]) for b in body)) for i in range(len(header))]

    def line(cells: tuple[str, ...]) -> str:
        return "  ".join(c.ljust(widths[i]) if i < 2 else c.rjust(widths[i])
                         for i, c in enumerate(cells))

    out = [line(header), line(tuple("-" * w for w in widths))]
    out.extend(line(b) for b in body)
    return "\n".join(out)


def render_columns(cols: list[dict[str, Any]]) -> str:
    if not cols:
        return "（没有字段信息）"
    grouped: dict[tuple[str, str], list[str]] = {}
    for c in cols:
        key = (str(c["schema_name"]), str(c["object_name"]))
        nullable = "" if c["is_nullable"] else " NOT NULL"
        grouped.setdefault(key, []).append(
            f"      {int(c['ordinal']):>3}. {c['column_name']}  {c['data_type']}{nullable}"
        )
    out: list[str] = []
    for (schema, obj), lines in grouped.items():
        out.append(f"\n{schema}.{obj}")
        out.extend(lines)
    return "\n".join(out)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="列出生产环境数据库的所有表（连接参数硬编码，不读任何配置文件）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--like", default="", help="表名过滤，SQL LIKE 语法，例如 '%%MES%%'")
    parser.add_argument("--include-views", action="store_true", help="连视图一起列")
    parser.add_argument("--columns", action="store_true", help="额外打印每张表的字段清单")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--csv", action="store_true", help="输出 CSV")
    parser.add_argument("-o", "--out", default="", help="把结果写入文件（默认打印到终端）")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    print("═" * 78)
    print("  目标数据库（config/db_config.json + 环境变量）")
    print("═" * 78)
    for key in ("server", "port", "database", "user"):
        print(f"  {key:<15} {PROD[key]}")
    print("═" * 78)

    try:
        rows, driver, elapsed = run_query(
            PROD, build_sql(SQL_OBJECTS, args.include_views, args.like)
        )
    except Exception as exc:
        print(f"\n[error] 数据库连接失败：{type(exc).__name__}: {exc}")
        print("\n排查建议：")
        print(f"  1) 目标机能否访问该 IP/端口：nc -zv {PROD['server']} {PROD['port']}")
        print("  2) 是否装了 pymssql 或 pyodbc（含 ODBC 驱动）")
        print("  3) 用 MES_DB_PROFILE / MES_DB_SERVER 等环境变量切换目标库")
        return 2

    if args.json:
        text = json.dumps(
            {
                "target": {k: PROD[k] for k in ("server", "port", "database", "user")},
                "driver": driver,
                "elapsed_ms": elapsed,
                "count": len(rows),
                "objects": rows,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        )
    elif args.csv:
        buf = io.StringIO()
        fields = ["schema_name", "object_name", "object_type",
                  "column_count", "row_count", "create_date", "modify_date"]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        text = buf.getvalue()
    else:
        text = None

    if text is not None:
        if args.out:
            Path(args.out).expanduser().write_text(text + ("\n" if args.json else ""),
                                                   encoding="utf-8")
            print(f"\n已写入 {args.out}（{len(rows)} 个对象）")
        else:
            print(text)
    else:
        print(render_table(rows))

    tables = sum(1 for r in rows if r["object_type"] == "table")
    views = len(rows) - tables
    total_rows = sum(int(r["row_count"]) for r in rows)
    print()
    print(f"共 {len(rows)} 个对象：表 {tables}"
          + (f"、视图 {views}" if args.include_views else "")
          + f"；估算总行数 {total_rows:,}；驱动 {driver}；耗时 {elapsed} ms")

    if args.columns:
        try:
            cols, _, _ = run_query(
                PROD, build_sql(SQL_COLUMNS, args.include_views, args.like)
            )
        except Exception as exc:
            print(f"\n[error] 取字段清单失败：{type(exc).__name__}: {exc}")
            return 3
        print()
        print("═" * 78)
        print("  字段清单")
        print("═" * 78)
        print(render_columns(cols))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
