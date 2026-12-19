#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
质量指标历史回填脚本
======================
对存量数据执行一次性的质量指标计算回填：
  - 为所有启用规格限的参数计算 SPC 控制限（窗口 -30d）
  - 为所有启用规格限的参数计算 CPK（窗口 -30d，量产期）
  - （可选）计算 CMK（窗口 -24h，验收期，最近 50 点）

用法:
    python tools/backfill_quality_metrics.py              # SPC + CPK
    python tools/backfill_quality_metrics.py --cmk        # 追加 CMK
    python tools/backfill_quality_metrics.py --window -7d # 自定义窗口
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="质量指标历史回填")
    parser.add_argument("--window", default="-30d", help="计算窗口（默认 -30d）")
    parser.add_argument("--cmk", action="store_true", help="同时计算 CMK（验收期）")
    args = parser.parse_args()

    from quality_control import quality_repo
    from quality_control.spc_calculator import batch_calculate_control_limits
    from quality_control.capability_calculator import batch_calculate_cpk, batch_calculate_cmk

    specs = quality_repo.list_enabled_specs()
    print(f"启用规格限参数数: {len(specs)}")
    if not specs:
        print("无可回填参数，退出")
        return

    print(f"\n[1/3] 回填 SPC 控制限（窗口 {args.window}）...")
    r1 = batch_calculate_control_limits(specs, window=args.window)
    print(f"  完成: total={r1['total']} success={r1['success']} failed={len(r1['failed'])}")
    for f in r1["failed"][:10]:
        print(f"    ✗ {f['device_id']}.{f['metric_field']}: {f['error']}")

    print(f"\n[2/3] 回填 CPK（窗口 {args.window}）...")
    r2 = batch_calculate_cpk(specs, window=args.window)
    print(f"  完成: total={r2['total']} success={r2['success']} failed={len(r2['failed'])}")
    for f in r2["failed"][:10]:
        print(f"    ✗ {f['device_id']}.{f['metric_field']}: {f['error']}")

    if args.cmk:
        print("\n[3/3] 回填 CMK（窗口 -24h，最近 50 点）...")
        r3 = batch_calculate_cmk(specs, window="-24h")
        print(f"  完成: total={r3['total']} success={r3['success']} failed={len(r3['failed'])}")
        for f in r3["failed"][:10]:
            print(f"    ✗ {f['device_id']}.{f['metric_field']}: {f['error']}")
    else:
        print("\n[3/3] 跳过 CMK（如需回填请加 --cmk）")


if __name__ == "__main__":
    main()
