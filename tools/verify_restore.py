"""源库 vs 还原库：逐表行数 + 列元数据 + 主键比对。

用法：
  SA=$(docker exec mssql-linux printenv MSSQL_SA_PASSWORD)
  SA="$SA" python tools/verify_restore.py --target-db restore_full2 --user sa
"""
from __future__ import annotations

import argparse
import os
import sys

try:
    import pymssql
except ImportError:  # pragma: no cover
    pymssql = None

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 1433
DEFAULT_SRC = "HSMES_FengMei_SH_MP"

TABLES_SQL = """
SELECT s.name AS schema_name, t.name AS table_name
FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
ORDER BY s.name, t.name
"""

COLUMNS_SQL = """
SELECT c.name, ty.name AS data_type, c.max_length, c.precision, c.scale,
       c.is_nullable, c.is_identity, c.is_computed
FROM sys.columns c JOIN sys.types ty ON ty.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID(%s) ORDER BY c.column_id
"""

PKSQL = """
SELECT kc.name, ic.key_ordinal, col.name, ic.is_descending_key
FROM sys.key_constraints kc
JOIN sys.index_columns ic ON ic.object_id = kc.parent_object_id
                          AND ic.index_id = kc.unique_index_id
JOIN sys.columns col ON col.object_id = ic.object_id AND col.column_id = ic.column_id
WHERE kc.parent_object_id = OBJECT_ID(%s) AND kc.type = 'PK'
ORDER BY ic.key_ordinal
"""


def connect(cfg, database):
    return pymssql.connect(
        server=cfg["host"], port=cfg["port"], user=cfg["user"],
        password=cfg["password"], database=database, timeout=cfg["timeout"],
    )


def fetch(conn, sql, args=None):
    cur = conn.cursor()
    if args:
        cur.execute(sql, args)
    else:
        cur.execute(sql)
    return cur.fetchall()


def row_count(conn, full):
    cur = conn.cursor()
    cur.execute(f"SELECT COUNT_BIG(*) FROM {full}")
    return int(cur.fetchone()[0])


def main(argv=None):
    ap = argparse.ArgumentParser(description="校验 dump_db.py 还原结果")
    ap.add_argument("--host", default=DEFAULT_HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", default="")
    ap.add_argument("--source-db", default=DEFAULT_SRC)
    ap.add_argument("--target-db", required=True)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--skip-rows", action="store_true", help="跳过行数统计（只比结构）")
    args = ap.parse_args(argv)

    if pymssql is None:
        print("[error] 缺少 pymssql", file=sys.stderr)
        return 2

    cfg = {
        "host": args.host, "port": args.port, "user": args.user,
        "password": args.password or os.environ.get("SA", ""),
        "timeout": args.timeout,
    }
    if not cfg["password"]:
        print("[error] 需要 --password 或环境变量 SA", file=sys.stderr)
        return 2

    src = connect(cfg, args.source_db)
    dst = connect(cfg, args.target_db)

    tables = fetch(src, TABLES_SQL)
    print(f"源库 {args.source_db}：{len(tables)} 张表")
    print(f"目标库 {args.target_db}：{len(fetch(dst, TABLES_SQL))} 张表\n")

    bad_struct, bad_rows, bad_pk = [], [], []
    src_total = dst_total = 0

    for schema, table in tables:
        full = f"[{schema}].[{table}]"
        a_cols = fetch(src, COLUMNS_SQL, (f"{schema}.{table}",))
        b_cols = fetch(dst, COLUMNS_SQL, (f"{schema}.{table}",))
        if a_cols != b_cols:
            bad_struct.append(f"{schema}.{table}")

        if not args.skip_rows:
            a_n = row_count(src, full)
            b_n = row_count(dst, full)
            src_total += a_n
            dst_total += b_n
            if a_n != b_n:
                bad_rows.append((f"{schema}.{table}", a_n, b_n))

        a_pk = fetch(src, PKSQL, (f"{schema}.{table}",))
        b_pk = fetch(dst, PKSQL, (f"{schema}.{table}",))
        if a_pk != b_pk:
            bad_pk.append(f"{schema}.{table}")

    print("=" * 78)
    if args.skip_rows:
        print("行数比对       : 已跳过（--skip-rows）")
    else:
        print(f"总行数          : 源 {src_total:,} / 目标 {dst_total:,}  "
              f"{'一致' if src_total == dst_total else '★ 不一致'}")
        print(f"行数不一致的表   : {len(bad_rows)}")
        for name, a, b in bad_rows:
            print(f"    {name:<45} 源 {a:>9,}  目标 {b:>9,}")
    print(f"结构不一致的表   : {len(bad_struct)}")
    for name in bad_struct:
        print(f"    {name}")
    print(f"主键不一致的表   : {len(bad_pk)}")
    for name in bad_pk:
        print(f"    {name}")
    ok = not bad_struct and not bad_pk and (args.skip_rows or not bad_rows)
    print("=" * 78)
    print("结论：" + ("全部一致 ✅" if ok else "存在差异 ❌"))

    src.close()
    dst.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
