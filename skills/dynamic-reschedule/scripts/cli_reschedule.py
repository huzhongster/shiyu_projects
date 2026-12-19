#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
动态滚动重排 CLI 入口 (L3 技能层)
==================================
用法:
    python cli_reschedule.py --customer demo_seating \
        --start 2026-07-01 --end 2026-07-11 [--date 20260711]

职责:
    1. 读客户配置 (含 priority_weights)；
    2. 读上游计划产物 + 产能负荷产物 (L4 契约)；
    3. 读插单改单/异常/执行偏差 (L1)；
    4. 扰动仿真 + 损失最小重排 (L2 engine_reschedule)；
    5. 写出重排产物，upstream_ref 指向计划产物。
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
from engine_reschedule import reschedule  # noqa: E402
from tools.aps_registry import get_customer_config, normalize_customer, supported_hint  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="APS 动态滚动重排")
    parser.add_argument("--customer", required=True, help="客户标识或中文关键词")
    parser.add_argument("--start", required=True, help="扰动检索起始日期 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="扰动检索结束日期 YYYY-MM-DD")
    parser.add_argument("--date", default="", help="产物业务日期 YYYYMMDD，默认今天")
    parser.add_argument("--max-iters", type=int, default=3, help="最大迭代轮数")
    args = parser.parse_args()

    customer = normalize_customer(args.customer)
    cfg = get_customer_config(args.customer)
    if not customer or not cfg:
        print(f"[ERROR] 未知客户 '{args.customer}'。当前支持：{supported_hint()}")
        sys.exit(1)

    db_name = cfg.get("db_config_name")
    date = args.date or None
    weights = cfg.get("priority_weights", {})

    plan_vpath = contract.virtual_path(contract.STAGE_PLAN, customer, date)
    cap_vpath = contract.virtual_path(contract.STAGE_CAPACITY, customer, date)
    try:
        base_plan = contract.read_payload(plan_vpath)
        capacity_load = contract.read_payload(cap_vpath)
    except FileNotFoundError as e:
        print(f"[ERROR] 缺少上游产物: {e}，请先运行 plan-optimization / capacity-simulation")
        sys.exit(2)

    result = reschedule(
        base_plan_payload=base_plan,
        capacity_load=capacity_load,
        order_changes=dao.fetch_order_changes(customer, args.start, args.end, db_name),
        anomalies=dao.fetch_anomaly_history(customer, args.start, args.end, db_name),
        execution_deviation=dao.fetch_execution_deviation(customer, args.start, args.end, db_name),
        weights=weights,
        max_iters=args.max_iters,
    )
    result["meta_input"] = {"customer": customer, "label": cfg["label"]}

    vpath = contract.write_artifact(
        stage=contract.STAGE_RESCHEDULE,
        customer=customer,
        payload=result,
        upstream_ref=[plan_vpath, cap_vpath],
        date=date,
    )
    print(f"[OK] 动态重排产物已生成: {vpath}")
    d = result["deviations"]
    print(f"[INFO] 插单={d['n_inserts']} 改单={d['n_changes']} "
          f"损失指数={result['loss']['estimated_loss_index']}")


if __name__ == "__main__":
    main()
