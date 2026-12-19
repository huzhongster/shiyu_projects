#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MySQL 删除数据脚本。

用法示例：
    # 条件删除
    python delete_data.py --db testdb --table test_table \
        --where "created_at < '2020-01-01'" --yes

    # 直接执行 DELETE SQL
    python delete_data.py exec --sql "DELETE FROM testdb.test_table WHERE id = 1" --yes

    # 清空表（需额外加 --truncate 确认）
    python delete_data.py --db testdb --table test_table --truncate --yes
"""

import argparse
import sys

from mysql_client import get_connection


def _safe_identifier(name: str) -> str:
    """简单防注入：只允许字母数字下划线。"""
    if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_" for ch in name):
        raise ValueError(f"非法标识符: {name}")
    return name


def _check_yes(args):
    if not getattr(args, "yes", False):
        print("⚠️ 删除操作需要确认。请加 --yes 确认执行。")
        sys.exit(1)


# ── 子命令 ──

def cmd_delete(args):
    """条件删除。"""
    _check_yes(args)
    db = _safe_identifier(args.db)
    table = _safe_identifier(args.table)

    if args.truncate:
        sql = f"TRUNCATE TABLE `{db}`.`{table}`"
        confirm_msg = f"⚠️⚠️ 即将清空表 {db}.{table} 的全部数据！此操作不可恢复。"
    else:
        where = args.where.strip()
        if not where:
            print("❌ DELETE 必须提供 --where 条件。如需清空全表请加 --truncate。", file=sys.stderr)
            sys.exit(1)
        sql = f"DELETE FROM `{db}`.`{table}` WHERE {where}"
        confirm_msg = f"即将从 {db}.{table} 删除满足条件的数据: {where}"

    print(confirm_msg)

    conn = get_connection(autocommit=False)
    try:
        with conn.cursor() as cur:
            affected = cur.execute(sql)
        conn.commit()
        print(f"✅ 删除/清空完成，影响 {affected} 行")
    except Exception as exc:
        conn.rollback()
        print(f"❌ 删除失败: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()


def cmd_exec(args):
    """直接执行 DELETE SQL。"""
    _check_yes(args)
    sql = args.sql.strip()
    first_word = sql.split()[0].upper() if sql else ""
    if first_word not in ("DELETE", "TRUNCATE"):
        print(f"❌ 只允许 DELETE/TRUNCATE 语句，收到 '{first_word}'", file=sys.stderr)
        sys.exit(1)

    print(f"即将执行: {sql}")

    conn = get_connection(autocommit=False)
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
    parser = argparse.ArgumentParser(description="MySQL 删除数据工具")
    sub = parser.add_subparsers(dest="action", required=True)

    # delete (default subcommand)
    p_del = sub.add_parser("delete", help="条件删除（默认）")
    p_del.add_argument("--db", required=True, help="数据库名")
    p_del.add_argument("--table", required=True, help="表名")
    p_del.add_argument("--where", default="", help="WHERE 条件（必填，除非 --truncate）")
    p_del.add_argument("--truncate", action="store_true", help="清空全表（替代 DELETE）")
    p_del.add_argument("--yes", action="store_true", help="确认执行")

    # exec
    p_exec = sub.add_parser("exec", help="直接执行 DELETE/TRUNCATE SQL")
    p_exec.add_argument("--sql", required=True, help="完整 DELETE/TRUNCATE 语句")
    p_exec.add_argument("--yes", action="store_true", help="确认执行")

    return parser


# 当用户未指定子命令时默认走 delete
def main():
    # 手动处理：允许省略子命令 "delete"，直接传 --db --table
    if len(sys.argv) >= 2 and sys.argv[1] not in ("delete", "exec", "-h", "--help"):
        # 自动插入 "delete" 子命令
        sys.argv.insert(1, "delete")

    parser = build_parser()
    args = parser.parse_args()

    if args.action == "delete":
        cmd_delete(args)
    elif args.action == "exec":
        cmd_exec(args)


if __name__ == "__main__":
    main()
