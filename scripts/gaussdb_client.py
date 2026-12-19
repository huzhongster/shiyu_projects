#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
华为云 GaussDB 访问工具（基于 PostgreSQL / openGauss 协议）

支持的驱动（按优先级自动选择）：
  1. gaussdb   —— 华为官方驱动（推荐，支持 sha256 认证）
  2. psycopg2  —— 通用 PostgreSQL 驱动（若为 openGauss 定制版也可用）
  3. psycopg   —— psycopg 3.x

用法示例：
  # 1) 连接测试
  export GAUSS_PASSWORD='你的密码'
  python3 gaussdb_client.py -H 10.120.35.2 -U root -d postgres --test

  # 2) 列出所有库 / schema / 表
  python3 gaussdb_client.py --list-databases
  python3 gaussdb_client.py --list-schemas
  python3 gaussdb_client.py --list-tables

  # 3) 查看表结构
  python3 gaussdb_client.py --describe public.my_table

  # 4) 执行任意 SQL
  python3 gaussdb_client.py --sql "SELECT version()"
  python3 gaussdb_client.py --sql "SELECT * FROM t LIMIT 10" --csv out.csv

  # 5) 交互式查询（REPL）
  python3 gaussdb_client.py --interactive

安全说明：
  密码不写在代码/命令行里，通过环境变量 GAUSS_PASSWORD 传入，
  或使用 --password-prompt 交互输入。
"""

import argparse
import csv
import getpass
import os
import socket
import sys
import time
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------------------
# 默认连接参数
# ---------------------------------------------------------------------------
DEFAULT_HOST = "10.120.35.2"
DEFAULT_PORT = 8000          # GaussDB 常见默认端口；openGauss/DWS 也可能是 5432
DEFAULT_USER = "root"
DEFAULT_DB = "postgres"
CANDIDATE_PORTS = (8000, 5432, 15432, 25308)

# 驱动优先级
DRIVER_ORDER = ("gaussdb", "psycopg2", "psycopg")


# ---------------------------------------------------------------------------
# 驱动加载
# ---------------------------------------------------------------------------
def load_driver():
    """返回 (driver_name, module)。找不到就给出安装提示后退出。"""
    for name in DRIVER_ORDER:
        try:
            module = __import__(name)
            return name, module
        except ImportError:
            continue

    sys.stderr.write(
        "[FAIL] 未找到可用的数据库驱动。请安装其中之一：\n"
        "  推荐  : pip install gaussdb\n"
        "  备选  : pip install psycopg2-binary\n"
        "  备选  : pip install 'psycopg[binary]'\n"
        "\n"
        "注意：华为 GaussDB / openGauss 默认使用 sha256 密码认证，\n"
        "      标准 psycopg2 往往报 'unsupported authentication'，\n"
        "      此时请优先安装官方驱动：pip install gaussdb\n"
    )
    sys.exit(2)


def build_conninfo(args, password: str) -> tuple[dict, dict]:
    """构造连接参数，返回 (位置参数元组用的 dict, connect 关键字参数)。"""
    conn_kwargs = {
        "host": args.host,
        "port": args.port,
        "user": args.user,
        "password": password,
        "dbname": args.dbname,
    }
    if args.sslmode:
        conn_kwargs["sslmode"] = args.sslmode
    if args.connect_timeout:
        conn_kwargs["connect_timeout"] = args.connect_timeout
    if args.application_name:
        conn_kwargs["application_name"] = args.application_name
    return conn_kwargs


def connect(args, password: str, driver_name: str, module, quiet: bool = False):
    """建立连接，失败时抛出带说明的异常。"""
    kwargs = build_conninfo(args, password)

    if driver_name == "psycopg":
        # psycopg3 用 conninfo 或 kwargs 均可
        pass
    try:
        conn = module.connect(**kwargs)
    except TypeError:
        # 个别驱动不接受 application_name / sslmode 等关键字，逐个降级重试
        for drop in ("application_name", "sslmode", "connect_timeout"):
            kwargs.pop(drop, None)
            try:
                conn = module.connect(**kwargs)
                break
            except TypeError:
                continue
        else:
            raise
    if not quiet:
        print(f"[ OK ] 已连接 {args.host}:{args.port} 库={args.dbname} 用户={args.user} "
              f"(驱动 {driver_name})")
    return conn


# ---------------------------------------------------------------------------
# 输出辅助
# ---------------------------------------------------------------------------
def print_table(rows: Sequence[Sequence[Any]], headers: Sequence[str] | None = None) -> None:
    """打印简易表格（自动计算列宽，支持中文近似对齐）。"""
    if not rows:
        print("（无数据）")
        return

    def width(text: str) -> int:
        # 中日韩字符按 2 个字符宽度估算
        return sum(2 if ord(ch) > 0x2E80 else 1 for ch in str(text))

    data = [["" if v is None else str(v) for v in row] for row in rows]
    if headers:
        data = [[str(h) for h in headers]] + data

    widths = [max(width(r[i]) for r in data) for i in range(len(data[0]))]

    def pad(text: str, w: int) -> str:
        return text + " " * (w - width(text))

    for idx, row in enumerate(data):
        line = "  ".join(pad(row[i], widths[i]) for i in range(len(widths)))
        print(line.rstrip())
        if idx == 0 and headers:
            print("  ".join("-" * w for w in widths))


def execute_with_params(conn, sql: str, params: Sequence[Any] | None = None) -> tuple[list[str], list[tuple]]:
    """带参数执行查询，返回 (列名, 行)。"""
    cur = conn.cursor()
    try:
        cur.execute(sql, params or None)
        if cur.description is None:
            conn.commit()
            return [], []
        headers = [d[0] for d in cur.description]
        rows = cur.fetchall()
        conn.commit()
        return headers, rows
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            cur.close()
        except Exception:
            pass


def fetch_rows(conn, sql: str) -> tuple[list[str], list[tuple]]:
    """执行查询并取回全部结果，自动提交事务。"""
    return execute_with_params(conn, sql, None)


# ---------------------------------------------------------------------------
# 端口探测
# ---------------------------------------------------------------------------
def probe_port(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def detect_port(host: str, preferred: int, timeout: float = 3.0) -> int | None:
    """先试指定端口，再按常见端口列表探测。"""
    order = [preferred] + [p for p in CANDIDATE_PORTS if p != preferred]
    for port in order:
        if probe_port(host, port, timeout):
            if port != preferred:
                print(f"[INFO] 端口 {preferred} 不通，自动改用 {port}")
            else:
                print(f"[ OK ] 端口 {port} 可连接")
            return port
    return None


# ---------------------------------------------------------------------------
# 子功能
# ---------------------------------------------------------------------------
def do_test(conn, args) -> None:
    headers, rows = fetch_rows(conn, "SELECT version()")
    print("\n── 版本信息 ──")
    if rows:
        print(rows[0][0])

    print("\n── 连接参数 ──")
    info_sql = (
        "SELECT current_database() AS 当前库, "
        "current_user AS 当前用户, "
        "inet_server_addr()::text AS 服务端IP, "
        "inet_server_port() AS 服务端端口"
    )
    try:
        h, r = fetch_rows(conn, info_sql)
        print_table(r, h)
    except Exception as exc:  # GaussDB 部分版本无 inet_server_addr
        print(f"（部分信息不可用：{exc}）")

    print("\n[ OK ] 连接测试通过")


def do_list_databases(conn) -> None:
    sql = (
        "SELECT datname AS 库名, pg_size_pretty(pg_database_size(datname)) AS 大小 "
        "FROM pg_database WHERE datistemplate = false ORDER BY datname"
    )
    h, r = fetch_rows(conn, sql)
    print(f"\n── 数据库（共 {len(r)} 个）──")
    print_table(r, h)


def do_list_schemas(conn) -> None:
    sql = (
        "SELECT nspname AS schema名, "
        "(SELECT count(*) FROM pg_class c WHERE c.relnamespace = n.oid AND c.relkind = 'r') AS 表数量 "
        "FROM pg_namespace n "
        "WHERE nspname NOT LIKE 'pg_%' AND nspname <> 'information_schema' "
        "ORDER BY nspname"
    )
    h, r = fetch_rows(conn, sql)
    print(f"\n── Schema（共 {len(r)} 个）──")
    print_table(r, h)


def do_list_tables(conn, schema: str | None) -> None:
    where = "c.relkind IN ('r','p','v')"
    params: list[Any] = []
    if schema:
        where += " AND n.nspname = %s"
        params.append(schema)
    else:
        where += " AND n.nspname NOT LIKE 'pg_%%' AND n.nspname <> 'information_schema'"

    sql = (
        "SELECT n.nspname AS schema, c.relname AS 表名, "
        "CASE c.relkind WHEN 'r' THEN '表' WHEN 'p' THEN '分区表' WHEN 'v' THEN '视图' END AS 类型, "
        "(SELECT count(*) FROM information_schema.columns col "
        " WHERE col.table_schema = n.nspname AND col.table_name = c.relname) AS 列数 "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE {where} ORDER BY n.nspname, c.relname"
    )
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        headers = [d[0] for d in cur.description]
        rows = cur.fetchall()
    finally:
        cur.close()
    print(f"\n── 表 / 视图（共 {len(rows)} 个）──")
    print_table(rows, headers)


def do_describe(conn, table: str) -> None:
    if "." in table:
        schema, name = table.split(".", 1)
    else:
        schema, name = None, table

    where = "c.relname = %s"
    params: list[Any] = [name]
    if schema:
        where += " AND n.nspname = %s"
        params.append(schema)

    sql = (
        "SELECT n.nspname AS schema, c.relname AS 表名 "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE {where} AND c.relkind IN ('r','p','v')"
    )
    h, r = execute_with_params(conn, sql, params)
    if not r:
        print(f"[FAIL] 未找到表: {table}")
        return
    schema, name = r[0][0], r[0][1]
    print(f"\n── 表 {schema}.{name} 结构 ──")

    col_sql = (
        "SELECT ordinal_position AS 序号, column_name AS 列名, data_type AS 类型, "
        "is_nullable AS 可空, COALESCE(column_default,'') AS 默认值 "
        "FROM information_schema.columns "
        "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position"
    )
    h, rows = execute_with_params(conn, col_sql, [schema, name])
    print_table(rows, h)

    # 主键
    pk_sql = (
        "SELECT a.attname AS 主键列 "
        "FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
        "WHERE i.indrelid = %s::regclass AND i.indisprimary"
    )
    try:
        h, r = execute_with_params(conn, pk_sql, [f"{schema}.{name}"])
        if r:
            print("\n主键：" + ", ".join(row[0] for row in r))
    except Exception:
        pass


def do_sql(conn, sql: str, csv_path: str | None, limit_display: int) -> None:
    headers, rows = fetch_rows(conn, sql)
    if not headers:
        print("[ OK ] 语句执行成功（无结果集）")
        return

    print(f"\n── 查询结果（{len(rows)} 行）──")
    preview = rows[:limit_display]
    print_table(preview, headers)
    if len(rows) > limit_display:
        print(f"... 仅显示前 {limit_display} 行，共 {len(rows)} 行（用 --limit 0 显示全部）")

    if csv_path:
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(headers)
            writer.writerows(rows)
        print(f"\n[ OK ] 已导出 CSV: {csv_path}（{len(rows)} 行）")


def do_interactive(conn) -> None:
    print(
        "\n进入交互模式：直接输入 SQL，以分号结尾执行。\n"
        "命令：\\q 退出   \\d 列出表   \\dt 同 \\d   \\l 列出库   \\? 帮助\n"
    )
    buffer: list[str] = []
    while True:
        prompt = "gauss=> " if not buffer else "   ...> "
        try:
            line = input(prompt)
        except (EOFError, KeyboardInterrupt):
            print()
            break

        stripped = line.strip()
        if not buffer and stripped in ("\\q", "\\quit", "exit", "quit"):
            break
        if not buffer and stripped in ("\\d", "\\dt", "\\l", "\\?"):
            if stripped in ("\\d", "\\dt"):
                do_list_tables(conn, None)
            elif stripped == "\\l":
                do_list_databases(conn)
            else:
                print(
                    "命令帮助：\n"
                    "  \\d, \\dt  列出所有表和视图\n"
                    "  \\l        列出所有数据库\n"
                    "  \\q        退出\n"
                    "  SQL 以分号 ; 结尾才会执行"
                )
            continue

        if not stripped:
            continue
        buffer.append(line)
        if not stripped.endswith(";"):
            continue

        sql = "\n".join(buffer).strip().rstrip(";")
        buffer = []
        try:
            do_sql(conn, sql, None, 50)
        except Exception as exc:
            print(f"[FAIL] {exc}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="华为云 GaussDB 访问工具（PostgreSQL / openGauss 协议）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    g = parser.add_argument_group("连接")
    g.add_argument("-H", "--host", default=os.getenv("GAUSS_HOST", DEFAULT_HOST), help=f"主机（默认 {DEFAULT_HOST}）")
    g.add_argument("-p", "--port", type=int, default=int(os.getenv("GAUSS_PORT", DEFAULT_PORT)),
                   help=f"端口（默认 {DEFAULT_PORT}，不通会自动探测 5432/15432/25308）")
    g.add_argument("-U", "--user", default=os.getenv("GAUSS_USER", DEFAULT_USER), help=f"用户名（默认 {DEFAULT_USER}）")
    g.add_argument("-d", "--dbname", default=os.getenv("GAUSS_DB", DEFAULT_DB), help=f"数据库名（默认 {DEFAULT_DB}）")
    g.add_argument("--password-prompt", action="store_true", help="交互输入密码（不回显）")
    g.add_argument("--sslmode", default=os.getenv("GAUSS_SSLMODE", "disable"),
                   choices=["disable", "allow", "prefer", "require", "verify-ca", "verify-full"],
                   help="SSL 模式（默认 disable）")
    g.add_argument("--connect-timeout", type=int, default=10, help="连接超时秒数（默认 10）")
    g.add_argument("--application-name", default="gaussdb_client", help="应用名（便于在库里识别连接来源）")
    g.add_argument("--no-autodetect", action="store_true", help="不自动探测端口")

    a = parser.add_argument_group("动作（可组合）")
    a.add_argument("--test", action="store_true", help="连接测试 + 版本信息")
    a.add_argument("--list-databases", action="store_true", help="列出数据库")
    a.add_argument("--list-schemas", action="store_true", help="列出 schema")
    a.add_argument("--list-tables", action="store_true", help="列出表和视图")
    a.add_argument("--schema", default=None, help="配合 --list-tables 限定 schema")
    a.add_argument("--describe", metavar="TABLE", help="查看表结构，可写 schema.table")
    a.add_argument("--sql", metavar="SQL", help="执行一条 SQL")
    a.add_argument("--csv", metavar="FILE", help="配合 --sql 把结果导出 CSV")
    a.add_argument("--limit", type=int, default=50, help="屏幕显示行数上限，0=全部（默认 50）")
    a.add_argument("-i", "--interactive", action="store_true", help="进入交互式 SQL 模式")

    return parser.parse_args()


def main() -> int:
    args = parse_args()

    # 取密码：环境变量 > 交互输入
    password = os.getenv("GAUSS_PASSWORD", "")
    if not password and args.password_prompt:
        password = getpass.getpass(f"{args.user}@{args.host} 密码: ")
    if not password:
        sys.stderr.write(
            "[FAIL] 未提供密码。请设置环境变量后重试：\n"
            "       export GAUSS_PASSWORD='***'\n"
            "       或加 --password-prompt 交互输入\n"
        )
        return 2

    # 端口探测
    if not args.no_autodetect:
        detected = detect_port(args.host, args.port)
        if detected is None:
            sys.stderr.write(
                f"[FAIL] {args.host} 的 {args.port}（及 {CANDIDATE_PORTS}）均不可达。\n"
                "       请确认：1) 网络/安全组是否放行  2) 端口是否填对  3) 是否需要跳板机\n"
            )
            return 2
        args.port = detected

    driver_name, module = load_driver()
    print(f"[INFO] 使用驱动: {driver_name}")

    started = time.time()
    try:
        conn = connect(args, password, driver_name, module)
    except Exception as exc:
        sys.stderr.write(f"[FAIL] 连接失败: {exc}\n")
        msg = str(exc).lower()
        if "password authentication failed" in msg or "invalid password" in msg:
            sys.stderr.write(
                "       密码错误（或该用户不允许口令登录）。请检查 GAUSS_PASSWORD。\n"
            )
        elif "unsupported authentication" in msg or "unknown authentication" in msg \
                or "authentication method" in msg:
            sys.stderr.write(
                "       这是 GaussDB/openGauss 的 sha256/sm3 认证不支持问题。\n"
                "       解决：pip install gaussdb（华为官方驱动），而不是 psycopg2。\n"
            )
        elif "does not exist" in msg and "database" in msg:
            sys.stderr.write(f"       库 {args.dbname} 不存在，试试 -d postgres 或先跑 --list-databases\n")
        elif "timeout" in msg or "timed out" in msg:
            sys.stderr.write("       连接超时，检查网络/安全组/是否需跳板机。\n")
        elif "no pg_hba.conf entry" in msg:
            sys.stderr.write(
                "       服务端 pg_hba.conf 未放行本机 IP，需要在服务端加白名单。\n"
            )
        return 1

    rc = 0
    try:
        any_action = False

        if args.test:
            any_action = True
            do_test(conn, args)
        if args.list_databases:
            any_action = True
            do_list_databases(conn)
        if args.list_schemas:
            any_action = True
            do_list_schemas(conn)
        if args.list_tables:
            any_action = True
            do_list_tables(conn, args.schema)
        if args.describe:
            any_action = True
            do_describe(conn, args.describe)
        if args.sql:
            any_action = True
            limit = args.limit if args.limit > 0 else 10 ** 9
            do_sql(conn, args.sql, args.csv, limit)
        if args.interactive:
            any_action = True
            do_interactive(conn)

        if not any_action:
            # 默认行为：连接测试 + 概览
            do_test(conn, args)
            do_list_schemas(conn)

    except Exception as exc:
        sys.stderr.write(f"[FAIL] {exc}\n")
        rc = 1
    finally:
        try:
            conn.close()
        except Exception:
            pass
        print(f"\n[INFO] 用时 {time.time() - started:.2f}s")

    return rc


if __name__ == "__main__":
    sys.exit(main())
