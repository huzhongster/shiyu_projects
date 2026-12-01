"""一次性核对：自定义字段 EAV 真源 与 cf_ext 投影 是否双向一致。

检查项（任一不满足即打印明细并非零退出）：
1. 投影键集合 == EAV 有效值键集合（非空值才算）；
2. 投影/EAV 里的键都在「已声明且启用」的字段里（残留禁用字段 = 脏数据）；
3. 没有孤儿 EAV 行（biz_id 指向的主表行不存在或已软删）。

用法：``python scripts/audit_cf_consistency.py [db_path]``
"""

from __future__ import annotations

import json
import sqlite3
import sys
from typing import Any

ENTITIES = (
    "work_order",
    "work_order_task",
    "work_report",
    "product",
    "customer",
    "supplier",
    "stock_order",
    "purchase_order",
    "sales_order",
    "sys_user",
)

VALUE_COLUMNS = ("value_text", "value_num", "value_date", "value_json")


def _non_empty(row: sqlite3.Row) -> bool:
    for column in VALUE_COLUMNS:
        value = row[column]
        if value is None or value == "":
            continue
        return True
    return False


def audit(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    problems: list[str] = []
    summary: list[str] = []

    for entity in ENTITIES:
        try:
            rows = conn.execute(
                f"SELECT id, cf_ext FROM {entity} WHERE is_deleted = 0"
            ).fetchall()
        except sqlite3.OperationalError:
            problems.append(f"{entity}: 主表不存在或没有 cf_ext 列")
            continue

        declared = {
            row["field_key"]
            for row in conn.execute(
                "SELECT field_key FROM custom_field "
                "WHERE entity = ? AND is_deleted = 0 AND enabled = 1",
                (entity,),
            )
        }
        eav_rows = conn.execute(
            "SELECT biz_id, field_key, value_text, value_num, value_date, value_json "
            "FROM custom_field_value WHERE entity = ? AND is_deleted = 0",
            (entity,),
        ).fetchall()
        eav: dict[int, set[str]] = {}
        for row in eav_rows:
            if _non_empty(row):
                eav.setdefault(int(row["biz_id"]), set()).add(str(row["field_key"]))

        live_ids: set[int] = set()
        projected_pairs = 0
        for row in rows:
            live_ids.add(int(row["id"]))
            raw = row["cf_ext"]
            projection: dict[str, Any] = json.loads(raw) if raw else {}
            proj_keys = {key for key, value in projection.items() if value not in (None, "", [])}
            eav_keys = eav.get(int(row["id"]), set())
            projected_pairs += len(proj_keys)
            if proj_keys != eav_keys:
                problems.append(
                    f"{entity}#{row['id']}: 投影 {sorted(proj_keys)} != EAV {sorted(eav_keys)}"
                )
            stale = proj_keys - declared
            if stale:
                problems.append(
                    f"{entity}#{row['id']}: 投影含未声明/已停用字段 {sorted(stale)}"
                )

        orphans = sorted(set(eav) - live_ids)
        if orphans:
            problems.append(f"{entity}: 孤儿 EAV 行（主表无对应有效行）{orphans[:10]}")

        summary.append(
            f"{entity:<16} 行 {len(rows):>4}  投影值 {projected_pairs:>4}  "
            f"EAV 值 {sum(len(v) for v in eav.values()):>4}  已声明字段 {len(declared)}"
        )

    conn.close()
    print("\n".join(summary))
    if problems:
        print("\n发现不一致：")
        for item in problems:
            print(f"  - {item}")
        return 1
    print("\nEAV 与 cf_ext 双向一致，无孤儿行、无残留停用字段 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(audit(sys.argv[1] if len(sys.argv) > 1 else "dev.db"))
