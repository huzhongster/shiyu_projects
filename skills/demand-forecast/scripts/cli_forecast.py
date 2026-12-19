#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
需求预测 CLI 入口 (L3 技能层 — 编排 L1 取数 + L2 引擎 + 契约写出)
=================================================================
用法:
    python cli_forecast.py --customer demo_seating \
        --start 2024-01-01 --end 2026-06-30 [--horizon 6] [--date 20260711]

职责:
    1. 从 APS_REGISTRY 取客户配置 (db_config_name / forecast_horizon)；
    2. 经 aps_data_access 读历史订单 (L1)；
    3. 调 engine_forecast 生成基线 (L2)；
    4. 经 aps_contract 写出标准 JSON 产物，打印虚拟路径供下游引用。
"""

from __future__ import annotations

import argparse
import os
import sys

# ── 路径引导：项目根 + _shared + 本目录 ──
_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
_SHARED = os.path.join(_PROJECT_ROOT, "skills", "_shared")
for _p in (_PROJECT_ROOT, _SHARED, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import aps_contract as contract  # noqa: E402
import aps_data_access as dao  # noqa: E402
from engine_forecast import forecast_demand  # noqa: E402
from tools.aps_registry import get_customer_config, normalize_customer, supported_hint  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="APS 中长期需求预测")
    parser.add_argument("--customer", required=True, help="客户标识或中文关键词")
    parser.add_argument("--start", required=True, help="历史起始日期 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="历史结束日期 YYYY-MM-DD")
    parser.add_argument("--horizon", type=int, default=0, help="展望月数，0=用客户默认")
    parser.add_argument("--date", default="", help="产物业务日期 YYYYMMDD，默认今天")
    args = parser.parse_args()

    customer = normalize_customer(args.customer)
    cfg = get_customer_config(args.customer)
    if not customer or not cfg:
        print(f"[ERROR] 未知客户 '{args.customer}'。当前支持：{supported_hint()}")
        sys.exit(1)

    horizon = args.horizon or int(cfg.get("forecast_horizon", 6))
    db_name = cfg.get("db_config_name")

    orders = dao.fetch_sales_orders(customer, args.start, args.end, db_name)
    if not orders:
        print(f"[WARN] 客户 {customer} 在 {args.start}~{args.end} 无订单数据")

    payload = forecast_demand(orders, horizon=horizon, locked_orders=orders)
    payload["meta_input"] = {
        "customer": customer,
        "label": cfg["label"],
        "start": args.start,
        "end": args.end,
        "horizon": horizon,
        "n_orders": len(orders),
    }

    vpath = contract.write_artifact(
        stage=contract.STAGE_FORECAST,
        customer=customer,
        payload=payload,
        upstream_ref=[],
        date=args.date or None,
        extra_meta={"horizon": horizon},
    )
    print(f"[OK] 需求预测产物已生成: {vpath}")
    print(f"[INFO] 品类数={payload['summary']['n_categories']} "
          f"总需求预测={payload['summary']['grand_total_forecast']}")


if __name__ == "__main__":
    main()
