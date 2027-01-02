#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理生产 GaussDB 中 jac_supplier_profile_snapshot 的 mock 画像快照。

本地 MySQL 仍保留 mock 数据用于演示；GaussDB 不应存在 mock 画像：
- 直接识别 MOCK-SUP-* / SUP-T1-* / 名称含“模拟”的行；
- 若某 snapshot_date 含上述 mock 行，则整日快照视为本地 mock 快照并整体清理
  （避免该日残留 HW0005 等本地 mock 行）；
- 默认只预览，不删除；加 --execute 才执行 DELETE。

用法::

    python tools/clean_supplier_profile_mock_gaussdb.py            # 只预览
    python tools/clean_supplier_profile_mock_gaussdb.py --execute  # 执行清理
"""
from __future__ import annotations

import argparse
import sys
from typing import Any

# 生产 GaussDB 连接配置（与 sync_recent_changes_to_gaussdb.py 保持一致）
GAUSS_HOST = "10.120.35.2"
GAUSS_PORT = 8000
GAUSS_USER = "root"
GAUSS_PASSWORD = "Jqjt@2024"
GAUSS_DB = "jac_paint_agent"
GAUSS_SCHEMA = "jac_paint_agent"
TABLE = "jac_supplier_profile_snapshot"

_DIRECT_MOCK_SQL = (
    "UPPER(TRIM(COALESCE(supplier_code, ''))) LIKE 'MOCK-SUP-%' "
    "OR UPPER(TRIM(COALESCE(supplier_code, ''))) LIKE 'SUP-T1-%' "
    "OR COALESCE(supplier_name, '') LIKE '%模拟%'"
)


def _connect():
    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("缺少 psycopg2，请先安装：pip install psycopg2-binary") from exc
    conn = psycopg2.connect(
        host=GAUSS_HOST,
        port=GAUSS_PORT,
        user=GAUSS_USER,
        password=GAUSS_PASSWORD,
        dbname=GAUSS_DB,
        connect_timeout=15,
        application_name="jac_clean_supplier_profile_mock",
    )
    return conn, RealDictCursor


def _rows(cur, sql: str, params: tuple[Any, ...] | None = None) -> list[dict[str, Any]]:
    cur.execute(sql, params)
    return [dict(r) for r in cur.fetchall() or []]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="清理生产 GaussDB 供应商画像 mock 快照")
    parser.add_argument("--execute", action="store_true", help="真正执行 DELETE（默认仅预览）")
    args = parser.parse_args(argv)

    conn, cursor_factory = _connect()
    qualified = f"`{GAUSS_SCHEMA}`.`{TABLE}`"
    try:
        cur = conn.cursor(cursor_factory=cursor_factory)
        cur.execute(f"SET search_path TO {GAUSS_SCHEMA},public")

        dates = [
            str(r.get("snapshot_date"))[:10]
            for r in _rows(
                cur,
                f"SELECT DISTINCT snapshot_date FROM {qualified} WHERE {_DIRECT_MOCK_SQL} "
                "ORDER BY snapshot_date",
            )
            if r.get("snapshot_date") is not None
        ]
        if not dates:
            print(f"[ok] {qualified} 未发现 mock 供应商或含 mock 的快照日")
            return 0

        placeholders = ", ".join(["%s"] * len(dates))
        rows = _rows(
            cur,
            f"SELECT snapshot_date, supplier_code, supplier_name, total_score, grade, risk_level "
            f"FROM {qualified} WHERE snapshot_date IN ({placeholders}) "
            "ORDER BY snapshot_date, supplier_code",
            tuple(dates),
        )
        print(f"发现含 mock 画像的快照日：{', '.join(dates)}，共 {len(rows)} 行将清理")
        for r in rows[:30]:
            print(
                f"  - {str(r.get('snapshot_date'))[:10]} "
                f"{r.get('supplier_code')} {r.get('supplier_name')} "
                f"score={r.get('total_score')} grade={r.get('grade')} risk={r.get('risk_level')}"
            )
        if len(rows) > 30:
            print(f"  … 其余 {len(rows) - 30} 行略")

        if not args.execute:
            print("[dry-run] 未删除任何数据；确认后加 --execute 执行")
            return 0

        cur.execute(
            f"DELETE FROM {qualified} WHERE snapshot_date IN ({placeholders})",
            tuple(dates),
        )
        deleted = int(cur.rowcount or 0)
        conn.commit()
        print(f"[ok] 已从 {qualified} 清理 {deleted} 行 mock 快照（快照日：{', '.join(dates)}）")
        print("提示：GaussDB 真实画像请使用 upstream_etl/profile_compute.py --persist 重新生成")
        return 0
    except Exception as exc:  # noqa: BLE001
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        print(f"[错误] 清理失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
