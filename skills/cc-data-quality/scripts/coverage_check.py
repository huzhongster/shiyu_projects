#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""点位采样覆盖描述（**诊断用**，不是闸门）。

与 ``dq_report.py`` 的 C08 分工
------------------------------
* **C08 行数对账（闸门）**：库内行数 vs 字典应有行数，必须**精确相等**，
  不等就说明入库丢了数据 —— 这是能真正抓出问题的判据。
* **本脚本（描述）**：采样是否均匀、有没有大断档、每小时有没有断点。
  现场采样本来就不均匀（``A_AXIS_LOAD`` 名义 9s 实际 17s），
  「时长 ÷ 名义间隔」算出的覆盖率天然小于 1，**不能当验收判据**，
  只能用来判断「这个点位的数据形状是否适合做趋势/异常分析」。

用法
----
    python3 coverage_check.py                        # 全部点位
    python3 coverage_check.py --fmt table
    python3 coverage_check.py --param PW_T_CYC
    python3 coverage_check.py --only-problems         # 只看有断档/缺小时的
    python3 coverage_check.py --max-gap-min 2         # 断档阈值（默认 5 分钟）
    python3 coverage_check.py --device SP-YZ-JQ0648

判定
----
``OK``      无超阈值断档且小时全覆盖
``GAP``     存在 > ``--max-gap-min`` 的连续断档（停机 / 采集中断）
``HOURS``   小时覆盖不全（但断档未超阈值）
``FLAT``    恒定值点位（本来就没有分析价值，仅供参考）
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_db as db                                              # noqa: E402
import cc_dict as cd                                            # noqa: E402
from cc_cli import add_format_args, add_window_args, emit       # noqa: E402

DEFAULT_MAX_GAP_MIN = 5.0


def _max_gaps(cl, start=None, stop=None) -> Dict[tuple, int]:
    """服务端算每 series 的最大相邻采样间隔（ms），避免把 20 万行拉回本地。

    坑：``max()`` 是**选择器**，它会返回「``_value`` 最大那一行」的所有列，
    所以 ``elapsed(unit: 1ms) |> max()`` 拿到的 ``elapsed`` 是最大值那一行的间隔，
    不是最大间隔。必须先 ``keep`` 掉 ``_value``，再 ``max(column: "elapsed")``。
    """
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.measurement}" '
        'and r._field == "paramValue") '
        '|> group(columns: ["deviceId", "paramCode"]) '
        '|> elapsed(unit: 1ms) '
        '|> keep(columns: ["deviceId", "paramCode", "elapsed"]) '
        '|> max(column: "elapsed") '
        '|> keep(columns: ["deviceId", "paramCode", "elapsed"])'
    )
    out: Dict[tuple, int] = {}
    for r in db.query_records(cl, flux):
        key = (str(r.get("deviceId")), str(r.get("paramCode")))
        val = r.get("elapsed")
        out[key] = int(val) if val is not None else 0
    return out


def _hour_counts(cl, start=None, stop=None) -> Dict[tuple, int]:
    """每 series 有多少个「非空」小时桶。"""
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.measurement}" '
        'and r._field == "paramValue") '
        '|> group(columns: ["deviceId", "paramCode"]) '
        '|> aggregateWindow(every: 1h, fn: count, createEmpty: false, timeSrc: "_start") '
        '|> keep(columns: ["deviceId", "paramCode"])'
    )
    out: Dict[tuple, int] = {}
    for r in db.query_records(cl, flux):
        key = (str(r.get("deviceId")), str(r.get("paramCode")))
        out[key] = out.get(key, 0) + 1
    return out


def _point_mode(pt: dict) -> str:
    g = cd.guard(pt)
    if g["skip"]:
        return f"FLAT({g['code']})"
    return str(pt.get("valueMode") or "—")


def build(cl, *, device=None, param=None, max_gap_min=DEFAULT_MAX_GAP_MIN,
          start=None, stop=None) -> List[dict]:
    gaps = _max_gaps(cl, start, stop)
    hours = _hour_counts(cl, start, stop)
    matrix = db.device_point_matrix(cl)
    got = {(d, p): n for d, ps in matrix.items() for p, n in ps.items()}
    t = db.time_bounds(cl)
    span_ms = (t["lastMs"] - t["firstMs"]) if t.get("firstMs") and t.get("lastMs") else 0
    max_gap_ms = int(max_gap_min * 60_000)

    rows: List[dict] = []
    for pt in cd.iter_points():
        if device and pt["deviceId"] != cd.resolve_device(device)["deviceId"]:
            continue
        if param and pt["paramCode"] != param.upper():
            continue
        key = (pt["deviceId"], pt["paramCode"])
        s = pt.get("stats") or {}
        p50 = int(s.get("intervalP50Ms") or 0)
        p95 = int(s.get("intervalP95Ms") or 0)
        actual = int(got.get(key, 0))
        theory = int(span_ms / p50) if (p50 > 0 and span_ms) else 0
        ratio = (actual / theory) if theory else None
        gap = int(gaps.get(key, 0))
        hr = int(hours.get(key, 0))
        flat = cd.guard(pt)["skip"]
        if flat:
            level = "FLAT"
        elif gap > max_gap_ms:
            level = "GAP"
        elif hr < 24:
            level = "HOURS"
        else:
            level = "OK"
        rows.append({
            "deviceId": key[0], "paramCode": key[1],
            "propertyName": pt.get("propertyName") or "—",
            "mode": _point_mode(pt), "rows": actual,
            "theory": theory, "ratio": ratio,
            "p50": p50, "p95": p95, "gap": gap, "hours": hr, "level": level,
        })
    rows.sort(key=lambda r: (r["level"], -(r["gap"] or 0)))
    return rows


def to_table(rows: List[dict]) -> List[List[object]]:
    out: List[List[object]] = []
    for r in rows:
        out.append([
            r["deviceId"], r["paramCode"], r["propertyName"], r["mode"],
            r["rows"], r["theory"] or "—",
            ("—" if r["ratio"] is None else f"{r['ratio']:.0%}"),
            _sec(r["p50"]), _sec(r["p95"]), _sec(r["gap"]),
            f"{r['hours']}/24", r["level"],
        ])
    return out


def _sec(ms: int) -> str:
    if not ms:
        return "—"
    return f"{ms/1000:.1f}s" if ms < 60_000 else f"{ms/60_000:.1f}m"


HEADERS = ["deviceId", "paramCode", "属性名", "采样模式", "实测行数",
           "名义理论数", "覆盖率(p50)", "中位间隔", "p95间隔", "最大断档",
           "小时覆盖", "判定"]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="coverage_check.py",
        description="点位采样覆盖描述（诊断用；行数验收请用 dq_report.py）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    add_window_args(ap)
    add_format_args(ap)
    ap.add_argument("--device", default=None, help="只看某台设备（deviceId 或设备名）")
    ap.add_argument("--param", default=None, help="只看某个点位")
    ap.add_argument("--max-gap-min", type=float, default=DEFAULT_MAX_GAP_MIN,
                    help=f"断档阈值（分钟），默认 {DEFAULT_MAX_GAP_MIN}")
    ap.add_argument("--only-problems", action="store_true", help="只输出 GAP / HOURS")
    args = ap.parse_args(argv)

    with db.client() as cl:
        rows = build(cl, device=args.device, param=args.param,
                     max_gap_min=args.max_gap_min, start=args.start, stop=args.stop)

    if args.only_problems:
        rows = [r for r in rows if r["level"] in ("GAP", "HOURS")]
    if not rows:
        emit([], HEADERS, fmt=args.fmt, out=args.out, title="点位采样覆盖")
        return 0

    by_level: Dict[str, int] = {}
    for r in rows:
        by_level[r["level"]] = by_level.get(r["level"], 0) + 1
    worst = max(rows, key=lambda r: r["gap"] or 0)

    notes = [
        f"判定分布：{', '.join(f'{k}={v}' for k, v in sorted(by_level.items()))}",
        f"最大断档：{worst['paramCode']} = {_sec(worst['gap'])}（阈值 {args.max_gap_min:g} 分钟）",
        "「覆盖率(p50)」= 实测行数 ÷ (时长 ÷ 名义中位间隔)，仅作数据形状参考："
        "现场采样不均匀时它天然 < 100%，**不得**当作验收判据",
        "行数是否完整由 dq_report.py 的 C08 逐 series 对账判定（必须精确相等）",
    ]
    emit(to_table(rows), HEADERS, fmt=args.fmt, out=args.out,
         title="点位采样覆盖描述", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
