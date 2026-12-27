#!/usr/bin/env python3
"""独立建表脚本：执行 upstream_etl_schema.sql（GaussDB M 兼容）。

用法：
    python sql/init_schema.py --dry-run
    python sql/init_schema.py
    python sql/init_schema.py --verify
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config as config_mod  # noqa: E402
from src import db, schema_init  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="上下游采集建表脚本")
    parser.add_argument("--dry-run", action="store_true", help="只打印将执行的 SQL 语句数，不连库")
    parser.add_argument("--verify", action="store_true", help="只检查表是否存在")
    parser.add_argument("--env", help="用于加载 .env.<env>")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

    if args.dry_run:
        statements = schema_init.load_statements()
        print(f"[dry-run] SQL 文件：{schema_init.SQL_PATH}")
        print(f"[dry-run] 将执行 {len(statements)} 条语句，涉及表：{', '.join(schema_init.ALL_TABLES)}")
        for stmt in statements:
            print("  - " + stmt.splitlines()[0])
        return 0

    try:
        cfg = config_mod.load_config(env=args.env)
    except Exception as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    try:
        conn = db.connect(cfg.db_params())
    except Exception as exc:
        print(f"[数据库连接失败] {exc}", file=sys.stderr)
        return 2
    try:
        if args.verify:
            status = schema_init.verify_schema(conn, cfg.schema)
            ok = True
            for table, exists in status.items():
                print(f"[{'ok' if exists else '缺失'}] {cfg.schema}.{table}")
                ok = ok and exists
            return 0 if ok else 1
        executed = schema_init.init_schema(conn, cfg.schema)
        print(f"[ok] 建表完成 schema={cfg.schema} 语句数={len(executed)}")
        status = schema_init.verify_schema(conn, cfg.schema)
        missing = [t for t, e in status.items() if not e]
        if missing:
            print(f"[警告] 以下表校验缺失：{', '.join(missing)}", file=sys.stderr)
            return 1
        return 0
    finally:
        try:
            conn.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
