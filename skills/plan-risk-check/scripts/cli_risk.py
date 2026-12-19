#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
计划冲突风险检测 CLI 入口 (L3 技能层)
======================================
用法:
    python cli_risk.py --customer demo_seating \
        --start 2026-01-01 --end 2026-07-11 [--date 20260711]

职责:
    1. 读客户配置；
    2. 读上游计划产物 + 产能负荷产物 (L4 契约)；
    3. 读 BOM/库存/在途 + 历史异常/延期 (L1)；
    4. 冲突校验 + 风险量化 + 案例推理 (L2 engine_risk)；
    5. 写出风险产物，upstream_ref 指向计划产物。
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
from engine_risk import detect_risks  # noqa: E402
from tools.aps_registry import get_customer_config, normalize_customer, supported_hint  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="APS 计划冲突风险检测")
    parser.add_argument("--customer", required=True, help="客户标识或中文关键词")
    parser.add_argument("--start", required=True, help="历史案例起始日期 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="历史案例结束日期 YYYY-MM-DD")
    parser.add_argument("--date", default="", help="产物业务日期 YYYYMMDD，默认今天")
    args = parser.parse_args()

    customer = normalize_customer(args.customer)
    cfg = get_customer_config(args.customer)
    if not customer or not cfg:
        print(f"[ERROR] 未知客户 '{args.customer}'。当前支持：{supported_hint()}")
        sys.exit(1)

    db_name = cfg.get("db_config_name")
    date = args.date or None

    plan_vpath = contract.virtual_path(contract.STAGE_PLAN, customer, date)
    cap_vpath = contract.virtual_path(contract.STAGE_CAPACITY, customer, date)
    try:
        plan_payload = contract.read_payload(plan_vpath)
        capacity_load = contract.read_payload(cap_vpath)
    except FileNotFoundError as e:
        print(f"[ERROR] 缺少上游产物: {e}，请先运行 plan-optimization / capacity-simulation")
        sys.exit(2)

    result = detect_risks(
        plan=plan_payload,
        capacity_load=capacity_load,
        bom=dao.fetch_bom(customer, db_name),
        inventory=dao.fetch_inventory(customer, db_name),
        intransit=dao.fetch_material_intransit(customer, db_name),
        anomaly_history=dao.fetch_anomaly_history(customer, args.start, args.end, db_name),
        delay_records=dao.fetch_delay_records(customer, args.start, args.end, db_name),
    )
    result["meta_input"] = {"customer": customer, "label": cfg["label"]}

    vpath = contract.write_artifact(
        stage=contract.STAGE_RISK,
        customer=customer,
        payload=result,
        upstream_ref=[plan_vpath, cap_vpath],
        date=date,
    )
    print(f"[OK] 风险检测产物已生成: {vpath}")
    s = result["summary"]
    print(f"[INFO] 风险数={s['n_risks']} 最高等级={s['max_level']} 分类={s['by_type']}")


if __name__ == "__main__":
    main()
