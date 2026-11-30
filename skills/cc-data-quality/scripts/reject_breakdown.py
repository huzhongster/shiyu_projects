#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拒收数据专项分析（``equipment_ts_reject`` + CSV 字段核查）。

回答四个问题
------------
1. 拒收了多少、分布在哪几个点位？
2. 为什么拒收（reason / detail / rawValue 是什么）？
3. 拒收在时间上是否集中（某个小时暴增 ⇒ 上游异常）？
4. CSV 里 ``pValue`` 与 ``errorValue`` 的关系（我们入库取的是哪一个）？

用法
----
    python3 reject_breakdown.py                    # InfluxDB 侧拒收分析
    python3 reject_breakdown.py --fmt json
    python3 reject_breakdown.py --by device        # 按设备汇总
    python3 reject_breakdown.py --by hour          # 逐小时
    python3 reject_breakdown.py --samples 5        # 原始值样本条数
    python3 reject_breakdown.py --from-csv         # 额外流式扫一遍 CSV 核对字段来源

口径提醒
--------
* 拒收**不是**数据丢失：源头给了明确无效值（本批全是 ``-10000000.0`` 哨兵值），
  入拒收表是正确行为。
* 计算「拒收率」时必须扣除这些**已知上游未接信号**的点位，否则 2.03% 会误伤整批数据。
  净拒收率正常应为 **0%**。
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_db as db                                              # noqa: E402
import cc_dict as cd                                            # noqa: E402
from cc_cli import add_format_args, add_window_args, emit, note, warn  # noqa: E402


def _reject_rows(cl, start=None, stop=None) -> List[dict]:
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.reject_measurement}" '
        'and r._field == "rawValue") '
        '|> group(columns: ["reason", "deviceId", "paramCode"]) |> count() '
        '|> keep(columns: ["reason", "deviceId", "paramCode", "_value"])'
    )
    out = [{"reason": r.get("reason"), "deviceId": r.get("deviceId"),
            "paramCode": r.get("paramCode"), "rows": int(r.get("_value") or 0)}
           for r in db.query_records(cl, flux)]
    out.sort(key=lambda x: -x["rows"])
    return out


def _detail_of(cl, param: str, start=None, stop=None) -> str:
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.reject_measurement}" '
        f'and r._field == "detail" and r.paramCode == "{param}") |> limit(n: 1) '
        '|> keep(columns: ["_value"])'
    )
    recs = db.query_records(cl, flux)
    return str(recs[0].get("_value")) if recs else "—"


def _raw_samples(cl, param: str, n: int, start=None, stop=None) -> List[float]:
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.reject_measurement}" '
        f'and r._field == "rawValue" and r.paramCode == "{param}") '
        f'|> group() |> distinct(column: "_value") |> limit(n: {max(1, n)}) '
        '|> keep(columns: ["_value"])'
    )
    return [r.get("_value") for r in db.query_records(cl, flux)]


def _by_hour(cl, start=None, stop=None) -> List[List[object]]:
    s, e = db.resolve_range(cl, start, stop)
    st = db.influx_settings()
    flux = (
        f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
        f'|> filter(fn: (r) => r._measurement == "{st.reject_measurement}" '
        'and r._field == "rawValue") '
        '|> group(columns: ["paramCode"]) '
        '|> aggregateWindow(every: 1h, fn: count, createEmpty: true, timeSrc: "_start") '
        '|> keep(columns: ["_time", "paramCode", "_value"])'
    )
    buckets: Dict[str, Dict[str, int]] = {}
    for r in db.query_records(cl, flux):
        # query_records 已把 _time 归一成 "YYYY-MM-DD HH:MM:SS"（UTC+8）字符串
        key = str(r.get("_time") or "")
        buckets.setdefault(key, {})[str(r.get("paramCode"))] = int(r.get("_value") or 0)
    params = sorted({p for v in buckets.values() for p in v})
    rows: List[List[object]] = []
    for key in sorted(buckets):
        row: List[object] = [key]
        row += [buckets[key].get(p, 0) for p in params]
        row.append(sum(buckets[key].values()))
        rows.append(row)
    return [params, rows]


def _csv_field_audit(path: Path) -> Dict[str, Any]:
    """流式扫 CSV，核对入库取值优先级（errorValue 优先于 pValue）。

    注意区分两种「不同」：
    * ``differsText``  字符串不等 —— 含小数位写法差异，会虚高。
    * ``differsValue`` 数值不等 —— 真实精度差异，**这个才是有意义的数字**。
      ``pValue`` 常被四舍五入到 3 位有效数字，``errorValue`` 是原始精度。
    """
    total = with_err = differs_text = differs_value = both_empty = 0
    samples: List[str] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for rec in csv.DictReader(fh):
            total += 1
            p = (rec.get("pValue") or "").strip()
            ev = (rec.get("errorValue") or "").strip()
            if not p and not ev:
                both_empty += 1
            if not ev:
                continue
            with_err += 1
            if ev == p:
                continue
            differs_text += 1
            try:
                same = float(ev) == float(p) if (ev and p) else False
            except ValueError:
                same = False
            if not same:
                differs_value += 1
                if len(samples) < 3:
                    samples.append(f"{rec.get('property_name')}: pValue={p} / "
                                   f"errorValue={ev}")
    return {"total": total, "withErrorValue": with_err,
            "differsText": differs_text, "differsValue": differs_value,
            "bothEmpty": both_empty,
            "textPct": (differs_text / total * 100.0) if total else 0.0,
            "valuePct": (differs_value / total * 100.0) if total else 0.0,
            "samples": samples}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="reject_breakdown.py",
        description="拒收数据专项分析（equipment_ts_reject）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    add_window_args(ap)
    add_format_args(ap)
    ap.add_argument("--by", choices=("point", "device", "hour"), default="point",
                    help="汇总维度，默认按点位")
    ap.add_argument("--samples", type=int, default=3, help="每个点位展示的原始值样本数")
    ap.add_argument("--from-csv", action="store_true",
                    help="额外流式扫一遍 data/changcheng_data.csv，核对 pValue/errorValue 口径")
    args = ap.parse_args(argv)

    with db.client() as cl:
        rows = _reject_rows(cl, args.start, args.stop)
        if not rows:
            warn("拒收表为空（没有拒收数据）。")
            return 0
        # 已知上游未接信号点位（净拒收率判定要扣除）
        cfg = (cd.thresholds().get("data_quality") or {})
        known = set((cfg.get("known_rejects") or {}).get("points") or [])
        cfg_main = db.measurement_tags_and_fields(cl)
        total_rows = db.count_rows(args.start, args.stop, cl=cl)

        if args.by == "hour":
            params, hours = _by_hour(cl, args.start, args.stop)
            headers = ["小时(北京)"] + params + ["合计"]
            emit(hours, headers, fmt=args.fmt, out=args.out,
                 title="拒收数据 · 逐小时分布",
                 notes=[f"点位：{', '.join(params)}",
                        "正常应均匀（每点每小时 60 行 = 每分钟 1 行）"])
            return 0

        table: List[List[object]] = []
        for r in rows:
            pt = cd.get_point(r["deviceId"], r["paramCode"]) or {}
            tagged = "是" if r["paramCode"] in known else "否"
            table.append([
                r["deviceId"], r["paramCode"], pt.get("propertyName") or "—",
                r["reason"], r["rows"], tagged,
                "; ".join(str(v) for v in _raw_samples(cl, r["paramCode"], args.samples)),
                _detail_of(cl, r["paramCode"], args.start, args.stop),
            ])

        reject_total = sum(r["rows"] for r in rows)
        known_total = sum(r["rows"] for r in rows if r["paramCode"] in known)
        net = reject_total - known_total
        net_pct = (net / total_rows * 100.0) if total_rows else 0.0
        gross_pct = (reject_total / (total_rows + reject_total) * 100.0) if total_rows else 0.0

        headers = ["deviceId", "paramCode", "属性名", "reason", "行数",
                   "已知上游未接", "原始值样本", "拒收详情"]
        notes = [
            f"拒收合计 {reject_total} 行；主表入库 {total_rows} 行（口径：{cfg_main['bucket']}/"
            f"{cfg_main['measurement']}）",
            f"总拒收率 {gross_pct:.2f}%（{reject_total} / {total_rows + reject_total}）",
            f"扣除 {len(known)} 个已知未接信号点位（{known_total} 行）后，"
            f"净拒收 {net} 行 = {net_pct:.2f}% —— 这才是对下游有意义的数字",
            "口径说明：入库优先取 errorValue，缺失时回退 pValue；collectTime 是 epoch ms，无时区偏移",
        ]

        if args.from_csv:
            csv_path = cd.paths().default_csv
            if not csv_path.exists():
                warn(f"CSV 不存在，跳过字段核查：{csv_path}")
            else:
                note(f"流式扫描 {csv_path.name} ……")
                audit = _csv_field_audit(csv_path)
                notes += [
                    "",
                    f"CSV 字段核查：总行 {audit['total']}；errorValue 非空 "
                    f"{audit['withErrorValue']} 行；两者皆空 {audit['bothEmpty']} 行",
                    f"字符串不等 {audit['differsText']} 行（{audit['textPct']:.2f}%，"
                    "含小数位写法差异，虚高不采信）",
                    f"数值不等 {audit['differsValue']} 行（{audit['valuePct']:.2f}%）← 真实精度差异",
                    "成因：pValue 常被四舍五入到 3 位有效数字，errorValue 保留原始精度。"
                    "例：" + ("；".join(audit["samples"]) if audit["samples"] else "—"),
                    "结论：必须用 errorValue 作为取值来源"
                    f"（用 pValue 会有 {audit['differsValue']} 行精度损失）",
                ]

        emit(table, headers, fmt=args.fmt, out=args.out,
             title="拒收数据专项分析", notes=notes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
