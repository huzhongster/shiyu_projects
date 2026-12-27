# -*- coding: utf-8 -*-
"""backfill_ts_snapshots.py —— 回填设备时序检测快照。

示例::

    python poc_demo_data/scripts/backfill_ts_snapshots.py --dry-run
    python poc_demo_data/scripts/backfill_ts_snapshots.py --apply --step-minutes 15

默认窗口 60 分钟、步长 15 分钟；每个窗口调用一次批量 ``scan_window``，
写入 ``jac_ts_anomaly_snapshot`` / ``jac_ts_anomaly_segment``。
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "skills" / "_shared"))

from services import inspect_scanners as scanners  # noqa: E402
from services import ts_snapshot  # noqa: E402
from services import ts_tdengine as td  # noqa: E402
from routes.api_v1.envelope import fmt_time, parse_time  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="回填设备时序检测快照")
    ap.add_argument("--start", default=None, help="起始时间；默认数据末端往前 7 天")
    ap.add_argument("--end", default=None, help="结束时间；默认 TDengine 最后运行样本")
    ap.add_argument("--step-minutes", type=int, default=15)
    ap.add_argument("--window-minutes", type=int, default=60)
    ap.add_argument("--max-windows", type=int, default=0)
    ap.add_argument("--apply", action="store_true", help="真正写库；缺省 dry-run")
    ap.add_argument("--dry-run", action="store_true", help="只打印窗口，不扫描/不写库")
    args = ap.parse_args()

    stop = parse_time(args.end, end_of_day=True) or datetime.fromtimestamp(
        (td.latest_ts("equip", run_state=1) or td.latest_ts("equip") or 0) / 1000
    )
    start = parse_time(args.start) or (stop - timedelta(days=7))
    step = max(1, args.step_minutes)
    win = max(1, args.window_minutes)
    # 第一个窗口右端至少覆盖完整 window
    cursor = start + timedelta(minutes=win)
    windows = []
    while cursor <= stop:
        windows.append(cursor)
        cursor += timedelta(minutes=step)
    if args.max_windows:
        windows = windows[: args.max_windows]
    print(f"range={fmt_time(start)} ~ {fmt_time(stop)} windows={len(windows)} "
          f"step={step}m window={win}m apply={args.apply}")
    if args.dry_run or not args.apply:
        print("dry-run：未扫描/未写库；确认后加 --apply")
        return 0

    total_rows = 0
    total_segments = 0
    started = time.monotonic()
    for i, end in enumerate(windows, 1):
        end_text = fmt_time(end)
        start_text = fmt_time(end - timedelta(minutes=win))
        res = scanners.scan_ts_snapshot({
            "start": start_text, "end": end_text,
            "window_minutes": win, "baseline_hours": 24,
            "run_state": 1,
            "methods": ["limit", "jitter", "ajit", "outlier", "drift", "stuck"],
            "max_series": 1000, "max_findings": 200,
        })
        run_id = f"BACKFILL-{end.strftime('%Y%m%d%H%M')}-{i:04d}"
        out = ts_snapshot.write_snapshot(
            run_id, res, params={"run_state": 1, "methods": ["limit", "jitter", "ajit", "outlier", "drift", "stuck"]},
            snapshot_at=end_text, source="backfill",
        )
        total_rows += int(out.get("written") or 0)
        total_segments += int(out.get("segments") or 0)
        if i % 10 == 0 or i == len(windows):
            print(f"[{i}/{len(windows)}] {end_text} rows={out.get('written')} "
                  f"segments={out.get('segments')} total={total_rows}/{total_segments}")
    print(f"done rows={total_rows} segments={total_segments} elapsed={time.monotonic()-started:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
