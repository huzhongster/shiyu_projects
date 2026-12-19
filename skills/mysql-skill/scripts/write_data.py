#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 写入 / 修改数据脚本。支持 INSERT 和 UPDATE。

用法示例：
    # 1) JSON 单条 INSERT
    python write_data.py insert --db testdb --table test_table \
        --data '{"name":"test","value":123}' --yes

    # 2) CSV 批量 INSERT
    python write_data.py insert-csv --db testdb --table test_table \
        --file data/sample.csv --yes

    # 3) 条件 UPDATE
    python write_data.py update --db testdb --table test_table \
        --set '{"value":456}' --where "name='test'" --yes

    # 4) SQL 直接执行（高级模式，需谨慎）
    python write_data.py exec --sql "INSERT INTO testdb.test_table (name,value) VALUES ('a',1)" --yes
"""

import argparse
import csv
import json
import sys

from mysql_client import get_connection


def _safe_identifier(name: str) -> str:
    """简单防注入：只允许字母数字下划线。"""
    if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for ch in name):
        raise ValueError(f"非法标识符: {name}")
    return name


def _check_yes(args):
    if not getattr(args, "yes", False):
        print("⚠️ 写操作需要确认。请加 --yes 确认执行。")
        sys.exit(1)


def _get_conn():
    return get_connection(autocommit=False)


# ── 子命令 ──

def cmd_insert(args):
    """单条 INSERT（JSON 数据）。"""
    _check_yes(args)
    db = _safe_identifier(args.db)
    table = _safe_identifier(args.table)
    try:
        data = json.loads(args.data)
    except json.JSONDecodeError as exc:
        print(f"❌ JSON 解析失败: {exc}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(data, dict):
        print("❌ data 必须是 JSON 对象（单个记录）", file=sys.stderr)
        sys.exit(1)

    columns = list(data.keys())
    placeholders = ", ".join(["%s"] * len(columns))
    col_names = ", ".join(f"`{_safe_identifier(c)}`" for c in columns)
    values = list(data.values())

    sql = f"INSERT INTO `{db}`.`{table}` ({col_names}) VALUES ({placeholders})"

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
        conn.commit()
        print(f"✅ 插入 1 条记录到 {db}.{table}")
    except Exception as exc:
        conn.rollback()
        print(f"❌ 插入失败: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


def cmd_insert_csv(args):
    """从 CSV 批量 INSERT。CSV 的第一行为列名。"""
    _check_yes(args)
    db = _safe_identifier(args.db)
    table = _safe_identifier(args.table)

    with open(args.file, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    if not rows:
        print("❌ CSV 文件无数据行", file=sys.stderr)
        sys.exit(1)

    columns = [c for c in rows[0].keys()]
    col_names = ", ".join(f"`{_safe_identifier(c)}`" for c in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    sql = f"INSERT INTO `{db}`.`{table}` ({col_names}) VALUES ({placeholders})"

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            count = 0
            for row in rows:
                values = [row[c] for c in columns]
                cur.execute(sql, values)
                count += 1
            conn.commit()
        print(f"✅ 从 {args.file} 插入 {count} 条记录到 {db}.{table}")
    except Exception as exc:
        conn.rollback()
        print(f"❌ 批量插入失败（已回滚）: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


def cmd_update(args):
    """条件 UPDATE。"""
    _check_yes(args)
    db = _safe_identifier(args.db)
    table = _safe_identifier(args.table)

    try:
        set_data = json.loads(args.set_string)
    except json.JSONDecodeError as exc:
        print(f"❌ JSON 解析失败: {exc}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(set_data, dict) or not set_data:
        print("❌ --set 必须是非空 JSON 对象", file=sys.stderr)
        sys.exit(1)

    set_clauses = ", ".join(f"`{_safe_identifier(k)}` = %s" for k in set_data.keys())
    values = list(set_data.values())

    where = args.where.strip()
    if not where:
        print("❌ UPDATE 必须提供 --where 条件，不允许无条件更新全表。", file=sys.stderr)
        sys.exit(1)

    sql = f"UPDATE `{db}`.`{table}` SET {set_clauses} WHERE {where}"

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql, values)
        conn.commit()
        print(f"✅ 更新 {affected} 条记录于 {db}.{table}")
    except Exception as exc:
        conn.rollback()
        print(f"❌ 更新失败: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


def cmd_exec(args):
    """直接执行写 SQL（高级用户）。仅允许 INSERT/UPDATE/DELETE/REPLACE/TRUNCATE。"""
    _check_yes(args)
    sql = args.sql.strip()
    first_word = sql.split()[0].upper() if sql else ""
    allowed = {"INSERT", "UPDATE", "DELETE", "REPLACE", "TRUNCATE"}
    if first_word not in allowed:
        print(f"❌ 只允许 {allowed} 语句，收到 '{first_word}'", file=sys.stderr)
        sys.exit(1)

    conn = _get_conn()
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql)
        conn.commit()
        print(f"✅ 执行成功，影响 {affected} 行")
    except Exception as exc:
        conn.rollback()
        print(f"❌ 执行失败: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


# ── CLI ──

def build_parser():
    parser = argparse.ArgumentParser(description="MySQL 写入 / 修改数据工具")
    sub = parser.add_subparsers(dest="action", required=True)

    # insert
    p_ins = sub.add_parser("insert", help="单条 INSERT（JSON 数据）")
    p_ins.add_argument("--db", required=True, help="数据库名")
    p_ins.add_argument("--table", required=True, help="表名")
    p_ins.add_argument("--data", required=True, help='JSON 对象，如 \'{"name":"test","value":123}\'')
    p_ins.add_argument("--yes", action="store_true", help="确认执行")

    # insert-csv
    p_csv = sub.add_parser("insert-csv", help="CSV 批量导入")
    p_csv.add_argument("--db", required=True, help="数据库名")
    p_csv.add_argument("--table", required=True, help="表名")
    p_csv.add_argument("--file", required=True, help="CSV 文件路径（首行为列名）")
    p_csv.add_argument("--yes", action="store_true", help="确认执行")

    # update
    p_upd = sub.add_parser("update", help="条件更新")
    p_upd.add_argument("--db", required=True, help="数据库名")
    p_upd.add_argument("--table", required=True, help="表名")
    p_upd.add_argument("--set", dest="set_string", required=True,
                       help='JSON 对象，如 \'{"value":456}\'')
    p_upd.add_argument("--where", required=True, help="WHERE 条件（必填，不允许更新全表）")
    p_upd.add_argument("--yes", action="store_true", help="确认执行")

    # exec
    p_exec = sub.add_parser("exec", help="直接执行写 SQL（INSERT/UPDATE/DELETE/REPLACE/TRUNCATE）")
    p_exec.add_argument("--sql", required=True, help="完整 SQL 语句")
    p_exec.add_argument("--yes", action="store_true", help="确认执行")

    return parser


_COMMANDS = {
    "insert": cmd_insert,
    "insert-csv": cmd_insert_csv,
    "update": cmd_update,
    "exec": cmd_exec,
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
