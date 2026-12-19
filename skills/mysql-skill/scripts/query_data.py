#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 查询 / 读取数据脚本。支持原生 SQL 和便捷过滤查询，可导出 CSV。

用法示例：
    # 1) 执行任意 SELECT 语句
    python query_data.py run --sql "SELECT * FROM testdb.oee_daily_summary LIMIT 10"

    # 2) 便捷过滤（等价于 SELECT * FROM <table> WHERE <where> LIMIT <limit>）
    python query_data.py filter --db testdb --table oee_daily_summary \
        --where "report_date >= '2026-01-01'" --limit 20

    # 3) COUNT 查询
    python query_data.py count --db testdb --table oee_daily_summary

    # 4) COUNT 带条件
    python query_data.py count --db testdb --table oee_daily_summary \
        --where "report_date >= '2026-01-01'"

    # 5) 导出 CSV
    python query_data.py run --sql "SELECT * FROM testdb.oee_daily_summary" \
        --csv data/out.csv

    # 6) 查询指定字段
    python query_data.py filter --db testdb --table oee_daily_summary \
        --fields "machine_id,oee,report_date" --limit 20
"""

import argparse
import csv
import json
import os
import sys

from mysql_client import get_connection


def _safe_identifier(name: str) -> str:
    """简单防注入：只允许字母数字下划线。"""
    if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for ch in name):
        raise ValueError(f"非法标识符: {name}")
    return name


def _ensure_out_dir(path: str) -> str:
    """确保输出文件的父目录存在。"""
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    return path


def _run_query(sql: str) -> tuple:
    """执行 SELECT 并返回 (columns, rows)。"""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            cols = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        return cols, rows
    finally:
        conn.close()


def _format_rows_table(cols: list, rows: list) -> str:
    """格式化为对齐表格字符串。"""
    if not cols:
        return "(空结果)"
    # 计算列宽
    widths = [len(c) for c in cols]
    str_rows = []
    for row in rows:
        vals = [str(v) if v is not None else "NULL" for v in row]
        str_rows.append(vals)
        for i, v in enumerate(vals):
            widths[i] = max(widths[i], len(v))
    # 输出
    lines = []
    header = " | ".join(c.ljust(widths[i]) for i, c in enumerate(cols))
    sep = "-+-".join("-" * widths[i] for i in range(len(cols)))
    lines.append(header)
    lines.append(sep)
    for vals in str_rows:
        lines.append(" | ".join(v.ljust(widths[i]) for i, v in enumerate(vals)))
    lines.append(f"\n({len(rows)} 行)")
    return "\n".join(lines)


def _to_json(cols: list, rows: list) -> str:
    data = [dict(zip(cols, [str(v) if v is not None else None for v in row])) for row in rows]
    return json.dumps({"columns": cols, "row_count": len(rows), "rows": data},
                      ensure_ascii=False, indent=2, default=str)


# ── 子命令 ──

def cmd_run(args):
    sql = args.sql.strip()
    if not sql:
        print("❌ SQL 语句不能为空", file=sys.stderr)
        sys.exit(1)
    # 安全检查：仅允许 SELECT / SHOW / DESCRIBE / EXPLAIN
    first_word = sql.split()[0].upper() if sql else ""
    if first_word not in ("SELECT", "SHOW", "DESCRIBE", "EXPLAIN", "DESC", "WITH"):
        print(f"❌ 不允许执行 '{first_word}' 语句。query_data.py 仅支持只读查询。", file=sys.stderr)
        sys.exit(1)

    cols, rows = _run_query(sql)

    if args.csv:
        path = _ensure_out_dir(args.csv)
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            if cols:
                writer.writerow(cols)
            for row in rows:
                writer.writerow(list(row))
        print(f"✅ 已导出 {len(rows)} 行到 {path}")
    elif args.json:
        print(_to_json(cols, rows))
    else:
        print(_format_rows_table(cols, rows))


def cmd_filter(args):
    db = _safe_identifier(args.db)
    table = _safe_identifier(args.table)
    fields = "*"
    if args.fields:
        # 安全：校验每个字段名
        field_list = [f.strip() for f in args.fields.split(",") if f.strip()]
        for f in field_list:
            _safe_identifier(f)
        fields = ", ".join(f"`{f}`" for f in field_list)
    sql = f"SELECT {fields} FROM `{db}`.`{table}`"
    if args.where:
        sql += f" WHERE {args.where}"
    if args.order:
        sql += f" ORDER BY {args.order}"
    if args.limit:
        sql += f" LIMIT {args.limit}"

    cols, rows = _run_query(sql)

    if args.csv:
        path = _ensure_out_dir(args.csv)
        with open(path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            if cols:
                writer.writerow(cols)
            for row in rows:
                writer.writerow(list(row))
        print(f"✅ 已导出 {len(rows)} 行到 {path}")
    elif args.json:
        print(_to_json(cols, rows))
    else:
        print(f"[SQL] {sql}\n")
        print(_format_rows_table(cols, rows))


def cmd_count(args):
    db = _safe_identifier(args.db)
    table = _safe_identifier(args.table)
    sql = f"SELECT COUNT(*) AS cnt FROM `{db}`.`{table}`"
    if args.where:
        sql += f" WHERE {args.where}"

    cols, rows = _run_query(sql)
    count = rows[0][0] if rows else 0
    if args.json:
        print(json.dumps({"database": db, "table": table, "count": count}, ensure_ascii=False))
    else:
        where_info = f" (WHERE {args.where})" if args.where else ""
        print(f"{db}.{table}{where_info}: {count} 行")


# ── CLI ──

def build_parser():
    parser = argparse.ArgumentParser(description="MySQL 查询 / 读取数据工具")
    sub = parser.add_subparsers(dest="action", required=True)

    # run
    p_run = sub.add_parser("run", help="执行任意 SELECT 语句")
    p_run.add_argument("--sql", required=True, help="SQL 查询语句（仅支持 SELECT/SHOW/DESCRIBE/EXPLAIN）")
    p_run.add_argument("--csv", default="", help="导出为 CSV 文件路径")
    p_run.add_argument("--json", action="store_true", help="JSON 格式输出")

    # filter
    p_filter = sub.add_parser("filter", help="便捷过滤查询")
    p_filter.add_argument("--db", required=True, help="数据库名")
    p_filter.add_argument("--table", required=True, help="表名")
    p_filter.add_argument("--fields", default="", help="指定字段，逗号分隔（默认 *）")
    p_filter.add_argument("--where", default="", help="WHERE 条件（不含 WHERE 关键字）")
    p_filter.add_argument("--order", default="", help="ORDER BY 子句（不含 ORDER BY 关键字）")
    p_filter.add_argument("--limit", type=int, default=20, help="返回行数限制（默认 20）")
    p_filter.add_argument("--csv", default="", help="导出为 CSV 文件路径")
    p_filter.add_argument("--json", action="store_true", help="JSON 格式输出")

    # count
    p_count = sub.add_parser("count", help="COUNT 查询")
    p_count.add_argument("--db", required=True, help="数据库名")
    p_count.add_argument("--table", required=True, help="表名")
    p_count.add_argument("--where", default="", help="WHERE 条件（不含 WHERE 关键字）")
    p_count.add_argument("--json", action="store_true", help="JSON 格式输出")

    return parser


_COMMANDS = {
    "run": cmd_run,
    "filter": cmd_filter,
    "count": cmd_count,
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
