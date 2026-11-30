# -*- coding: utf-8 -*-
"""``cc_capability_index`` 补列：Cm / Cmk / 双 σ / target。

背景：改造前 ``Cmk`` 与 ``Cpk`` 用的都是 ``std(values)``，两个数**必然相等**
（缺陷 D4）；``Pp`` 也被硬编码成 ``Cp``（缺陷 D5）。分开之后要落库的字段不够用了：

    cm_value / cmk_value      短时组内 σ 算出来的 Cm / Cmk
    sigma_short / sigma_long  组内 σ 与整体 σ（两套口径各存一份，便于回溯）
    sigma_method              组内 σ 到底是怎么估的
                              （within_subgroup_range / moving_range / overall）
    target                    目标值快照（Cpm 的分母要用它，不能拿规格中心顶替）

本脚本幂等：已存在的列跳过，可反复执行。

用法::

    python migrate_quality_capability_cols.py           # 执行
    python migrate_quality_capability_cols.py --dry-run # 只看要做什么
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Dict, List

TABLE = "cc_capability_index"

#: 列名 → MySQL 列定义（顺序即期望的物理顺序，追加在表尾即可）
NEW_COLUMNS: List[Dict[str, str]] = [
    {"name": "cm_value", "ddl": "DECIMAL(14,6) NULL COMMENT 'Cm（短时组内 σ 的 Cp，仅 CMK 快照）'"},
    {"name": "cmk_value", "ddl": "DECIMAL(14,6) NULL COMMENT 'Cmk（短时组内 σ，仅 CMK 快照）'"},
    {"name": "sigma_short", "ddl": "DECIMAL(20,6) NULL COMMENT '组内 σ（Xbar-R r̄/d2）'"},
    {"name": "sigma_long", "ddl": "DECIMAL(20,6) NULL COMMENT '整体 σ（样本标准差 ddof=1）'"},
    {"name": "sigma_method", "ddl": "VARCHAR(32) NULL COMMENT '组内 σ 估计方法：within_subgroup_range/moving_range/overall'"},
    {"name": "target", "ddl": "DECIMAL(20,6) NULL COMMENT '目标值（快照，Cpm 分母用）'"},
]


def _existing(cur, table: str) -> Dict[str, Any]:
    cur.execute(
        "SELECT column_name, column_type FROM information_schema.columns "
        "WHERE table_schema = database() AND table_name = %s",
        (table,),
    )
    return {str(r[0]).lower(): r[1] for r in cur.fetchall()}


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="补 cc_capability_index 的 Cm/Cmk/σ/target 列")
    ap.add_argument("--dry-run", action="store_true", help="只打印将执行的 DDL")
    args = ap.parse_args(argv)

    from core.config_manager import get_connection

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT database()")
        db = cur.fetchone()[0]
        have = _existing(cur, TABLE)
        if not have:
            print(f"[x] 表 {db}.{TABLE} 不存在；请先执行 db_schema/sql/quality.sql")
            return 2

        todo = [c for c in NEW_COLUMNS if c["name"] not in have]
        skip = [c["name"] for c in NEW_COLUMNS if c["name"] in have]
        if skip:
            print(f"[=] 已存在，跳过：{', '.join(skip)}")
        if not todo:
            print("[ok] 无需变更")
            return 0

        for c in todo:
            sql = f"ALTER TABLE `{TABLE}` ADD COLUMN `{c['name']}` {c['ddl']}"
            if args.dry_run:
                print(f"[dry] {sql}")
                continue
            print(f"[+] {sql}")
            cur.execute(sql)
        if not args.dry_run:
            conn.commit()
            print(f"[ok] {db}.{TABLE} 已补 {len(todo)} 列")
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
