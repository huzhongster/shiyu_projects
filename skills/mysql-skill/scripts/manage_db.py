#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 元数据探查脚本：列出数据库、表、字段信息。

用法示例：
    # 列出所有数据库
    python manage_db.py list-dbs

    # 列出指定数据库下所有表
    python manage_db.py list-tables --db testdb

    # 查看表结构（字段名/类型/是否可空/默认值/注释）
    python manage_db.py describe --db testdb --table oee_daily_summary

    # 仅输出字段名列表（简洁模式）
    python manage_db.py fields --db testdb --table oee_daily_summary

    # 获取表创建语句
    python manage_db.py show-create --db testdb --table oee_daily_summary

    # 获取表行数估算
    python manage_db.py row-count --db testdb --table oee_daily_summary

    # 预览表数据（前 N 行）
    python manage_db.py preview --db testdb --table oee_daily_summary --limit 10

    # 输出 JSON 格式（便于程序解析）
    python manage_db.py describe --db testdb --table oee_daily_summary --json
"""

import argparse
import json
import sys

from mysql_client import get_connection


def _get_connection():
    """获取连接，autocommit 对于只读探查无需，但保持默认。"""
    return get_connection()


# ── 子命令实现 ──

def cmd_list_dbs(args):
    """列出所有数据库（排除系统库）。"""
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW DATABASES")
            dbs = [row[0] for row in cur.fetchall()]
        # 过滤常见系统库
        sys_dbs = {"information_schema", "mysql", "performance_schema", "sys"}
        user_dbs = [db for db in dbs if db.lower() not in sys_dbs]
        if args.json:
            print(json.dumps({"databases": user_dbs, "system": [db for db in dbs if db.lower() in sys_dbs]},
                             ensure_ascii=False, indent=2))
        else:
            print(f"共 {len(user_dbs)} 个用户数据库:")
            for db in user_dbs:
                print(f"  - {db}")
            if any(db.lower() in sys_dbs for db in dbs):
                print(f"\n（另有 {sum(1 for db in dbs if db.lower() in sys_dbs)} 个系统库已隐藏）")
    finally:
        conn.close()


def cmd_list_tables(args):
    """列出指定数据库下所有表。"""
    db = args.db
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT TABLE_NAME, TABLE_TYPE, TABLE_ROWS, TABLE_COMMENT "
                "FROM INFORMATION_SCHEMA.TABLES "
                "WHERE TABLE_SCHEMA = %s ORDER BY TABLE_NAME",
                (db,),
            )
            rows = cur.fetchall()
        if args.json:
            tables = [
                {"name": r[0], "type": r[1], "rows": r[2], "comment": r[3]}
                for r in rows
            ]
            print(json.dumps({"database": db, "tables": tables}, ensure_ascii=False, indent=2))
        else:
            if not rows:
                print(f"数据库 '{db}' 下无任何表")
                return
            print(f"数据库 '{db}' 下共 {len(rows)} 张表:")
            print(f"{'表名':<40} {'类型':<12} {'行数':>10}  注释")
            print("-" * 90)
            for r in rows:
                name, ttype, rows_count, comment = r
                rows_str = str(rows_count) if rows_count is not None else "-"
                comment_str = comment or ""
                print(f"{name:<40} {ttype:<12} {rows_str:>10}  {comment_str}")
    finally:
        conn.close()


def cmd_describe(args):
    """查看表结构详情。"""
    db, table = args.db, args.table
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, "
                "COLUMN_KEY, EXTRA, COLUMN_COMMENT "
                "FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
                "ORDER BY ORDINAL_POSITION",
                (db, table),
            )
            rows = cur.fetchall()
        if not rows:
            print(f"❌ 表 '{db}.{table}' 不存在或没有字段", file=sys.stderr)
            sys.exit(1)
        if args.json:
            columns = [
                {
                    "name": r[0], "type": r[1], "nullable": r[2] == "YES",
                    "default": str(r[3]) if r[3] is not None else None,
                    "key": r[4], "extra": r[5], "comment": r[6] or "",
                }
                for r in rows
            ]
            print(json.dumps({"database": db, "table": table, "columns": columns},
                             ensure_ascii=False, indent=2))
        else:
            print(f"表: {db}.{table}  ({len(rows)} 个字段)\n")
            print(f"{'字段名':<30} {'类型':<25} {'可空':<6} {'键':<6} {'默认值':<15} 注释")
            print("-" * 110)
            for r in rows:
                name, col_type, nullable, default, key, extra, comment = r
                nullable_str = "YES" if nullable == "YES" else "NO"
                key_str = key or ""
                default_str = str(default) if default is not None else ""
                if extra:
                    key_str = f"{key_str} {extra}" if key_str else extra
                print(f"{name:<30} {col_type:<25} {nullable_str:<6} {key_str:<6} {default_str:<15} {comment}")
    finally:
        conn.close()


def cmd_fields(args):
    """仅输出字段名列表。"""
    db, table = args.db, args.table
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
                "ORDER BY ORDINAL_POSITION",
                (db, table),
            )
            rows = cur.fetchall()
        if not rows:
            print(f"❌ 表 '{db}.{table}' 不存在或没有字段", file=sys.stderr)
            sys.exit(1)
        names = [r[0] for r in rows]
        if args.json:
            print(json.dumps({"database": db, "table": table, "fields": names},
                             ensure_ascii=False, indent=2))
        else:
            print(f"{db}.{table} 字段 ({len(names)}):")
            for name in names:
                print(f"  - {name}")
    finally:
        conn.close()


def cmd_show_create(args):
    """获取表创建语句。"""
    db, table = args.db, args.table
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SHOW CREATE TABLE `{db}`.`{table}`")
            row = cur.fetchone()
        if not row:
            print(f"❌ 表 '{db}.{table}' 不存在", file=sys.stderr)
            sys.exit(1)
        print(row[1])
    finally:
        conn.close()


def cmd_row_count(args):
    """获取表行数。"""
    db, table = args.db, args.table
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{db}`.`{table}`")
            count = cur.fetchone()[0]
        if args.json:
            print(json.dumps({"database": db, "table": table, "row_count": count},
                             ensure_ascii=False))
        else:
            print(f"{db}.{table}: {count} 行")
    finally:
        conn.close()


def cmd_preview(args):
    """预览表数据。"""
    db, table = args.db, args.table
    limit = args.limit
    conn = _get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT * FROM `{db}`.`{table}` LIMIT {limit}")
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        if not cols:
            print(f"❌ 表 '{db}.{table}' 不存在", file=sys.stderr)
            sys.exit(1)

        if args.json:
            data = [dict(zip(cols, [str(v) if v is not None else None for v in row])) for row in rows]
            print(json.dumps({"database": db, "table": table, "limit": limit, "rows": data},
                             ensure_ascii=False, indent=2, default=str))
        else:
            print(f"{db}.{table}  前 {len(rows)} 行:\n")
            # 计算列宽
            widths = [len(c) for c in cols]
            for row in rows:
                for i, val in enumerate(row):
                    widths[i] = max(widths[i], len(str(val)) if val is not None else 4)
            # 表头
            header = " | ".join(c.ljust(widths[i]) for i, c in enumerate(cols))
            sep = "-+-".join("-" * widths[i] for i in range(len(cols)))
            print(header)
            print(sep)
            for row in rows:
                vals = [str(v) if v is not None else "NULL" for v in row]
                print(" | ".join(v.ljust(widths[i]) for i, v in enumerate(vals)))
            if len(rows) == limit:
                print(f"\n... (仅显示前 {limit} 行)")
    finally:
        conn.close()


# ── CLI ──

def build_parser():
    parser = argparse.ArgumentParser(description="MySQL 元数据探查工具")
    sub = parser.add_subparsers(dest="action", required=True)

    # list-dbs
    p_dbs = sub.add_parser("list-dbs", help="列出所有数据库")
    p_dbs.add_argument("--json", action="store_true", help="JSON 格式输出")

    # list-tables
    p_tables = sub.add_parser("list-tables", help="列出数据库下所有表")
    p_tables.add_argument("--db", required=True, help="数据库名")
    p_tables.add_argument("--json", action="store_true", help="JSON 格式输出")

    # describe
    p_desc = sub.add_parser("describe", help="查看表结构详情")
    p_desc.add_argument("--db", required=True, help="数据库名")
    p_desc.add_argument("--table", required=True, help="表名")
    p_desc.add_argument("--json", action="store_true", help="JSON 格式输出")

    # fields
    p_fields = sub.add_parser("fields", help="仅输出字段名列表")
    p_fields.add_argument("--db", required=True, help="数据库名")
    p_fields.add_argument("--table", required=True, help="表名")
    p_fields.add_argument("--json", action="store_true", help="JSON 格式输出")

    # show-create
    p_sc = sub.add_parser("show-create", help="获取表创建语句")
    p_sc.add_argument("--db", required=True, help="数据库名")
    p_sc.add_argument("--table", required=True, help="表名")

    # row-count
    p_rc = sub.add_parser("row-count", help="获取表行数")
    p_rc.add_argument("--db", required=True, help="数据库名")
    p_rc.add_argument("--table", required=True, help="表名")
    p_rc.add_argument("--json", action="store_true", help="JSON 格式输出")

    # preview
    p_pv = sub.add_parser("preview", help="预览表数据")
    p_pv.add_argument("--db", required=True, help="数据库名")
    p_pv.add_argument("--table", required=True, help="表名")
    p_pv.add_argument("--limit", type=int, default=10, help="返回行数（默认 10）")
    p_pv.add_argument("--json", action="store_true", help="JSON 格式输出")

    return parser


# 子命令 -> 函数映射
_COMMANDS = {
    "list-dbs": cmd_list_dbs,
    "list-tables": cmd_list_tables,
    "describe": cmd_describe,
    "fields": cmd_fields,
    "show-create": cmd_show_create,
    "row-count": cmd_row_count,
    "preview": cmd_preview,
}


def main():
    parser = build_parser()
    args = parser.parse_args()
    func = _COMMANDS.get(args.action)
    if not func:
        parser.print_help()
        sys.exit(1)
    try:
        func(args)
    except Exception as exc:
        print(f"❌ 执行失败: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
