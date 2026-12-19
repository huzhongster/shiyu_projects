#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
座椅产线设备主数据导入脚本
===========================
在 MySQL testdb 中创建 seat_device_master 表，并导入所有工位、设备、
辅助区、产品、物料、异常类型节点。

用法：
    python import_seat_devices.py                  # 导入所有设备
    python import_seat_devices.py --dry-run        # 仅预览 SQL（不执行）
    python import_seat_devices.py --stations-only  # 仅导入工位+设备
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List

# 将项目根目录加入 sys.path
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_THIS_DIR)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import pymysql

# ── 拓扑文件 ──
_TOPOLOGY_PATH = os.path.join(_THIS_DIR, "seat_line_topology.json")

# ── MySQL 配置 ──
MYSQL_HOST = os.getenv("PLC_DB_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("PLC_DB_PORT", "3306"))
MYSQL_USER = os.getenv("PLC_DB_USER", "root")
MYSQL_PASSWORD = os.getenv("PLC_DB_PASSWORD", "123456")
MYSQL_DB = os.getenv("PLC_DB_NAME", "testdb")

# ── 建表 SQL ──
# DDL 真相源已迁移至 skills/mysql-skill/schema/*.json（改表结构 → 改本文件后
# 运行 extract_mysql_ddl.py 重新提取；运行时通过 db_schema.get_table_ddl 取用）
import sys as _sys  # noqa: E402
from pathlib import Path as _Path  # noqa: E402
for _d in _Path(__file__).resolve().parents:
    if (_d / "db_schema").is_dir():
        if str(_d) not in _sys.path:
            _sys.path.insert(0, str(_d))
        break
from db_schema import get_table_ddl as _gtd  # noqa: E402


CREATE_TABLE_SQL = _gtd("seat_device_master")
# ── 品号顺序映射（工艺流顺序） ──
SORT_ORDER = {
    "M01": 1,  "M02": 2,  "M03": 3,  "M04": 4,  "M05": 5,  "M06": 6,
    "A03": 7,  "A01": 8,
    "FS01": 10, "FS02": 11, "FS03": 12, "FS04": 13,
    "FS05": 14, "FS06": 15, "FS07": 16, "FS08": 17,
    "FS09": 18, "FS10": 19, "FS11": 20,
    "A02": 21,
    "EQ01": 30, "EQ02": 31, "EQ03": 32, "EQ04": 33, "EQ05": 34,
    "P01": 40,  "P02": 41,  "P03": 42,  "P04": 43,
    "ERR01": 50, "ERR02": 51, "ERR03": 52,
}


def load_topology() -> dict:
    """加载拓扑 JSON。"""
    with open(_TOPOLOGY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def build_insert_rows(topo: dict, stations_only: bool = False) -> List[Dict]:
    """根据拓扑 JSON 构建所有待插入行。

    Args:
        topo: 拓扑数据
        stations_only: 仅导入工位和设备节点

    Returns:
        [{"device_id": "FS01", "device_name": "...", ...}, ...]
    """
    nodes = topo["nodes"]
    rows = []

    # ── 工位节点 ──
    for nid, info in nodes["stations"].items():
        rows.append({
            "device_id": nid,
            "device_name": info["name"],
            "category": "station",
            "sub_type": info.get("type"),
            "parent_device_id": topo["station_to_eq"].get(nid),
            "influx_measurement": info.get("measurement"),
            "mqtt_topic": info.get("mqtt_topic"),
            "is_active": 1,
            "sort_order": SORT_ORDER.get(nid, 0),
            "tags_json": json.dumps(topo["station_fields"].get(nid, {}), ensure_ascii=False),
        })

    if stations_only:
        # 设备节点也属于"stations_only"范围
        for nid, info in nodes["equipment"].items():
            eq_info = topo["eq_to_stations"].get(nid, {})
            rows.append({
                "device_id": nid,
                "device_name": info["name"],
                "category": "equipment",
                "sub_type": info.get("type"),
                "parent_device_id": None,
                "influx_measurement": None,
                "mqtt_topic": None,
                "is_active": 1,
                "sort_order": SORT_ORDER.get(nid, 0),
                "tags_json": json.dumps({"mounted_stations": eq_info.get("stations", [])}, ensure_ascii=False),
            })
        return rows

    # ── 辅助区节点 ──
    for nid, info in nodes["auxiliary"].items():
        rows.append({
            "device_id": nid,
            "device_name": info["name"],
            "category": "auxiliary",
            "sub_type": info.get("category"),
            "parent_device_id": None,
            "influx_measurement": info.get("measurement"),
            "mqtt_topic": info.get("mqtt_topic"),
            "is_active": 1,
            "sort_order": SORT_ORDER.get(nid, 0),
            "tags_json": None,
        })

    # ── 设备节点 ──
    for nid, info in nodes["equipment"].items():
        eq_info = topo["eq_to_stations"].get(nid, {})
        rows.append({
            "device_id": nid,
            "device_name": info["name"],
            "category": "equipment",
            "sub_type": info.get("type"),
            "parent_device_id": None,
            "influx_measurement": None,
            "mqtt_topic": None,
            "is_active": 1,
            "sort_order": SORT_ORDER.get(nid, 0),
            "tags_json": json.dumps({"mounted_stations": eq_info.get("stations", [])}, ensure_ascii=False),
        })

    # ── 产品节点 ──
    for nid, info in nodes["products"].items():
        rows.append({
            "device_id": nid,
            "device_name": info["name"],
            "category": "product",
            "sub_type": info.get("category"),
            "parent_device_id": None,
            "influx_measurement": None,
            "mqtt_topic": None,
            "is_active": 1,
            "sort_order": SORT_ORDER.get(nid, 0),
            "tags_json": None,
        })

    # ── 物料节点 ──
    for nid, info in nodes["materials"].items():
        rows.append({
            "device_id": nid,
            "device_name": info["name"],
            "category": "material",
            "sub_type": info.get("category"),
            "parent_device_id": None,
            "influx_measurement": None,
            "mqtt_topic": None,
            "is_active": 1,
            "sort_order": SORT_ORDER.get(nid, 0),
            "tags_json": None,
        })

    # ── 异常类型节点 ──
    for nid, info in nodes["errors"].items():
        rows.append({
            "device_id": nid,
            "device_name": info["name"],
            "category": "error",
            "sub_type": info.get("category"),
            "parent_device_id": None,
            "influx_measurement": None,
            "mqtt_topic": None,
            "is_active": 1,
            "sort_order": SORT_ORDER.get(nid, 0),
            "tags_json": None,
        })

    return rows


INSERT_SQL = """
INSERT INTO `seat_device_master`
    (`device_id`, `device_name`, `category`, `sub_type`, `parent_device_id`,
     `influx_measurement`, `mqtt_topic`, `is_active`, `sort_order`, `tags_json`)
VALUES
    (%(device_id)s, %(device_name)s, %(category)s, %(sub_type)s, %(parent_device_id)s,
     %(influx_measurement)s, %(mqtt_topic)s, %(is_active)s, %(sort_order)s, %(tags_json)s)
ON DUPLICATE KEY UPDATE
    `device_name` = VALUES(`device_name`),
    `category` = VALUES(`category`),
    `sub_type` = VALUES(`sub_type`),
    `parent_device_id` = VALUES(`parent_device_id`),
    `influx_measurement` = VALUES(`influx_measurement`),
    `mqtt_topic` = VALUES(`mqtt_topic`),
    `is_active` = VALUES(`is_active`),
    `sort_order` = VALUES(`sort_order`),
    `tags_json` = VALUES(`tags_json`);
"""


def main():
    parser = argparse.ArgumentParser(description="座椅产线设备主数据导入")
    parser.add_argument("--dry-run", action="store_true", help="预览模式：打印 SQL 但不执行")
    parser.add_argument("--stations-only", action="store_true", help="仅导入工位和设备")
    parser.add_argument("--host", default=MYSQL_HOST)
    parser.add_argument("--port", type=int, default=MYSQL_PORT)
    parser.add_argument("--user", default=MYSQL_USER)
    parser.add_argument("--password", default=MYSQL_PASSWORD)
    parser.add_argument("--db", default=MYSQL_DB)
    args = parser.parse_args()

    topo = load_topology()
    rows = build_insert_rows(topo, stations_only=args.stations_only)

    print(f"共 {len(rows)} 条记录待导入:")
    for r in rows:
        print(f"  {r['device_id']:6s} | {r['category']:12s} | {r['device_name']}")

    if args.dry_run:
        print("\n[DRY RUN] 预览模式，未执行实际导入。")
        return

    # 连接 MySQL
    try:
        conn = pymysql.connect(
            host=args.host,
            port=args.port,
            user=args.user,
            password=args.password,
            database=args.db,
            charset="utf8mb4",
        )
        conn.autocommit(False)
    except Exception as e:
        print(f"\n❌ MySQL 连接失败: {e}")
        sys.exit(1)

    try:
        with conn.cursor() as cur:
            # 1. 建表
            print("\n[1/2] 创建表 seat_device_master...")
            cur.execute(CREATE_TABLE_SQL)

            # 2. 逐行插入（UPSERT）
            print(f"[2/2] 导入 {len(rows)} 条记录...")
            for row in rows:
                cur.execute(INSERT_SQL, row)

            conn.commit()
            print(f"\n✅ 成功导入 {len(rows)} 条记录到 seat_device_master 表！")

    except Exception as e:
        conn.rollback()
        print(f"\n❌ 导入失败: {e}")
        sys.exit(1)
    finally:
        conn.close()

    # 显示统计
    print("\n📊 各类型节点统计:")
    for cat in ["station", "equipment", "auxiliary", "product", "material", "error"]:
        count = sum(1 for r in rows if r["category"] == cat)
        print(f"  {cat:12s}: {count}")


if __name__ == "__main__":
    main()
