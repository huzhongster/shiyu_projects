#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多约束计划优化 CLI 入口 (L3 技能层)
====================================
用法:
    python cli_optimize.py --customer demo_seating \
        --start 2026-07-01 --end 2026-12-31 [--date 20260711]

职责:
    1. 读客户配置 (含 priority_weights)；
    2. 读上游产能负荷产物 (L4 契约)；
    3. 读待排订单 + BOM/库存/在途 (L1)；
    4. 多目标求解 (L2 engine_optimize)；
    5. 写出计划产物，upstream_ref 指向产能负荷产物。
"""

from __future__ import annotations

import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
_SHARED = os.path.join(_PROJECT_ROOT, "skills", "_shared")
for _p in (_PROJECT_ROOT, _SHARED, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import aps_contract as contract  # noqa: E402
import aps_data_access as dao  # noqa: E402
from engine_optimize import optimize_plan  # noqa: E402
from tools.aps_registry import get_customer_config, normalize_customer, supported_hint  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="APS 多约束计划优化")
    parser.add_argument("--customer", required=True, help="客户标识或中文关键词")
    parser.add_argument("--start", required=True, help="排产订单起始日期 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="排产订单结束日期 YYYY-MM-DD")
    parser.add_argument("--date", default="", help="产物业务日期 YYYYMMDD，默认今天")
    args = parser.parse_args()

    customer = normalize_customer(args.customer)
    cfg = get_customer_config(args.customer)
    if not customer or not cfg:
        print(f"[ERROR] 未知客户 '{args.customer}'。当前支持：{supported_hint()}")
        sys.exit(1)

    db_name = cfg.get("db_config_name")
    date = args.date or None
    weights = cfg.get("priority_weights", {})

    cap_vpath = contract.virtual_path(contract.STAGE_CAPACITY, customer, date)
    try:
        capacity_load = contract.read_payload(cap_vpath)
    except FileNotFoundError:
        print(f"[ERROR] 缺少上游产能负荷产物: {cap_vpath}，请先运行 capacity-simulation 技能")
        sys.exit(2)

    orders = dao.fetch_sales_orders(customer, args.start, args.end, db_name)
    result = optimize_plan(
        orders=orders,
        capacity_load=capacity_load,
        bom=dao.fetch_bom(customer, db_name),
        inventory=dao.fetch_inventory(customer, db_name),
        intransit=dao.fetch_material_intransit(customer, db_name),
        weights=weights,
    )
    result["meta_input"] = {
        "customer": customer,
        "label": cfg["label"],
        "start": args.start,
        "end": args.end,
    }

    vpath = contract.write_artifact(
        stage=contract.STAGE_PLAN,
        customer=customer,
        payload=result,
        upstream_ref=[cap_vpath],
        date=date,
    )
    print(f"[OK] 生产计划产物已生成: {vpath}")
    s = result["summary"]
    print(f"[INFO] 订单={s['n_orders']} 自制率={s['in_house_ratio']} 方法={s['method']}")


if __name__ == "__main__":
    main()
