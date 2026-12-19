#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
产能负荷仿真 CLI 入口 (L3 技能层)
==================================
用法:
    python cli_capacity.py --customer demo_seating [--date 20260711]

职责:
    1. 读客户配置 (L4)；
    2. 读取上游需求预测产物 (L4 契约)；
    3. 读产线/人力/工装/试验塔/外协资源 (L1)；
    4. 资源池建模 + 负载计算 (L2)；
    5. 写出产能负荷产物，声明 upstream_ref 指向需求预测产物。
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
from engine_capacity import build_resource_pool, compute_load  # noqa: E402
from tools.aps_registry import get_customer_config, normalize_customer, supported_hint  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="APS 产能负荷仿真")
    parser.add_argument("--customer", required=True, help="客户标识或中文关键词")
    parser.add_argument("--date", default="", help="产物业务日期 YYYYMMDD，默认今天")
    parser.add_argument("--threshold", type=float, default=0.85, help="瓶颈负载率阈值")
    args = parser.parse_args()

    customer = normalize_customer(args.customer)
    cfg = get_customer_config(args.customer)
    if not customer or not cfg:
        print(f"[ERROR] 未知客户 '{args.customer}'。当前支持：{supported_hint()}")
        sys.exit(1)

    db_name = cfg.get("db_config_name")
    date = args.date or None

    # 上游：需求预测产物
    forecast_vpath = contract.virtual_path(contract.STAGE_FORECAST, customer, date)
    try:
        forecast_payload = contract.read_payload(forecast_vpath)
    except FileNotFoundError:
        print(f"[ERROR] 缺少上游需求预测产物: {forecast_vpath}，请先运行 demand-forecast 技能")
        sys.exit(2)

    # 构建 SKU → 产品品类名称映射（从订单表获取）
    # 注意：优先使用新版 SKU（SKU-01 等）的映射，旧版 SKU 由引擎的 _legacy_sku_to_category 处理
    orders = dao.fetch_sales_orders(customer, "2000-01-01", "2099-12-31", db_name)
    sku_to_category: dict[str, str] = {}
    for o in orders:
        sku = (o.get("product_code") or "").strip()
        cat = (o.get("product_category") or "").strip()
        # 只收录新版 SKU（SKU-xx 格式），旧版 SKU 留给引擎语义映射
        if sku and cat and sku.upper().startswith("SKU-"):
            sku_to_category[sku] = cat

    pool = build_resource_pool(
        line_resources=dao.fetch_line_resources(customer, db_name),
        labor=dao.fetch_labor(customer, db_name),
        tooling=dao.fetch_tooling(customer, db_name),
        test_tower=dao.fetch_test_tower(customer, db_name),
        outsourcing=dao.fetch_outsourcing(customer, db_name),
        sku_to_category=sku_to_category,
    )
    result = compute_load(
        forecast_categories=forecast_payload.get("categories", []),
        resource_pool=pool,
        threshold=args.threshold,
    )
    result["meta_input"] = {"customer": customer, "label": cfg["label"]}

    vpath = contract.write_artifact(
        stage=contract.STAGE_CAPACITY,
        customer=customer,
        payload=result,
        upstream_ref=[forecast_vpath],
        date=date,
    )
    print(f"[OK] 产能负荷仿真产物已生成: {vpath}")
    print(f"[INFO] 品类数={result['summary']['n_categories']} "
          f"瓶颈数={result['summary']['n_bottlenecks']}")


if __name__ == "__main__":
    main()
