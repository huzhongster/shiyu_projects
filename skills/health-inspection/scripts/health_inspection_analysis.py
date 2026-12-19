#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备健康探测检测分析脚本
=========================
对多维 CSV 数据做健康判定并生成图表 + 汇总 JSON。

用法:
    python health_inspection_analysis.py \
        [--events-csv <csv>] [--takt-csv <csv>] [--quality-csv <csv>] \
        [--offset-csv <csv>] [--oee-csv <csv>] [--output-dir <dir>]

输入 CSV 列约定（由 execute_sqls 导出）:
    events:  log_date, event_type, cnt
    takt:    log_date, func_name, avg_ms, std_ms, cnt
    quality: log_date, vp_station, ok_cnt, ng_cnt
    offset:  log_date, vp_station, avg_dx, avg_dy, max_dx, abnormal_cnt
    oee:     report_date, machine_id, oee_pct, availability_pct,
             performance_pct, quality_pct, breakdown_min

输出:
    <output-dir>/health_events_trend.png
    <output-dir>/health_takt_stability.png
    <output-dir>/health_quality_ng.png
    <output-dir>/health_summary.json
"""

import argparse
import csv
import json
import os
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

OK, WARN, BAD, SKIP = "正常", "关注", "异常", "未检查"

SEVERE_EVENTS = {"plc_disconnect", "thread_crash", "plc_read_fail", "offline_warning", "system_offline"}


def load_csv(path):
    if not path or not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def check_events(rows, output_dir):
    """系统事件健康度：断连/崩溃/读取失败等严重事件频次"""
    if not rows:
        return {"dimension": "系统事件健康", "status": SKIP, "evidence": "未提供数据"}

    by_date = defaultdict(int)
    by_type = defaultdict(int)
    for r in rows:
        cnt = int(_f(r.get("cnt")))
        if r.get("event_type") in SEVERE_EVENTS:
            by_date[str(r.get("log_date"))] += cnt
            by_type[r.get("event_type")] += cnt

    total = sum(by_type.values())
    days = max(len({str(r.get("log_date")) for r in rows}), 1)
    daily_avg = total / days
    max_day = max(by_date.values()) if by_date else 0

    if daily_avg >= 5 or max_day >= 20:
        status = BAD
    elif daily_avg >= 1:
        status = WARN
    else:
        status = OK

    # 绘图：严重事件日趋势
    if by_date:
        dates = sorted(by_date.keys())
        fig, ax = plt.subplots(figsize=(12, 5))
        ax.bar(dates, [by_date[d] for d in dates], color="#F44336", alpha=0.8)
        ax.set_title("严重系统事件日趋势（断连/崩溃/读取失败等）")
        ax.set_ylabel("次数")
        plt.xticks(rotation=45, ha="right", fontsize=8)
        fig.tight_layout()
        fig.savefig(os.path.join(output_dir, "health_events_trend.png"), dpi=150)
        plt.close(fig)
        print("[OK] 图表已保存: health_events_trend.png")

    return {
        "dimension": "系统事件健康",
        "status": status,
        "evidence": f"周期内严重事件共 {total} 次，日均 {daily_avg:.1f} 次，单日峰值 {max_day} 次；"
                    f"分布: {dict(sorted(by_type.items(), key=lambda x: -x[1]))}",
        "chart": "health_events_trend.png" if by_date else None,
    }


def check_takt(rows, output_dir):
    """节拍稳定性：变异系数 + 日间漂移"""
    if not rows:
        return {"dimension": "节拍稳定性", "status": SKIP, "evidence": "未提供数据"}

    by_func = defaultdict(lambda: {"dates": [], "avg": [], "std": []})
    for r in rows:
        f = r.get("func_name") or "unknown"
        by_func[f]["dates"].append(str(r.get("log_date")))
        by_func[f]["avg"].append(_f(r.get("avg_ms")))
        by_func[f]["std"].append(_f(r.get("std_ms")))

    worst_cv, worst_drift, worst_func = 0.0, 0.0, ""
    for f, d in by_func.items():
        avgs = [a for a in d["avg"] if a > 0]
        if not avgs:
            continue
        mean = np.mean(avgs)
        cv = float(np.mean([s / a for s, a in zip(d["std"], d["avg"]) if a > 0]) or 0)
        drift = (max(avgs) - min(avgs)) / mean if mean > 0 else 0
        if cv > worst_cv:
            worst_cv, worst_func = cv, f
        worst_drift = max(worst_drift, drift)

    if worst_cv > 0.30 or worst_drift > 0.20:
        status = BAD
    elif worst_cv > 0.15:
        status = WARN
    else:
        status = OK

    # 绘图：各工序日均节拍
    fig, ax = plt.subplots(figsize=(12, 5))
    for f, d in sorted(by_func.items()):
        order = np.argsort(d["dates"])
        ax.plot([d["dates"][i] for i in order], [d["avg"][i] for i in order],
                marker="o", markersize=3, linewidth=1, label=f)
    ax.set_title("各工序日均节拍趋势 (ms)")
    ax.set_ylabel("平均耗时 (ms)")
    ax.legend(fontsize=7, ncol=3)
    plt.xticks(rotation=45, ha="right", fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(output_dir, "health_takt_stability.png"), dpi=150)
    plt.close(fig)
    print("[OK] 图表已保存: health_takt_stability.png")

    return {
        "dimension": "节拍稳定性",
        "status": status,
        "evidence": f"最大变异系数 {worst_cv*100:.1f}%（工序 {worst_func}），最大日间漂移 {worst_drift*100:.1f}%",
        "chart": "health_takt_stability.png",
    }


def check_quality(rows, output_dir):
    """视觉良率：NG 率"""
    if not rows:
        return {"dimension": "视觉良率", "status": SKIP, "evidence": "未提供数据"}

    ok_total = sum(int(_f(r.get("ok_cnt"))) for r in rows)
    ng_total = sum(int(_f(r.get("ng_cnt"))) for r in rows)
    total = ok_total + ng_total
    ng_rate = ng_total / total if total else 0

    by_station = defaultdict(lambda: [0, 0])
    for r in rows:
        s = r.get("vp_station") or "unknown"
        by_station[s][0] += int(_f(r.get("ok_cnt")))
        by_station[s][1] += int(_f(r.get("ng_cnt")))

    if ng_rate > 0.05:
        status = BAD
    elif ng_rate > 0.02:
        status = WARN
    else:
        status = OK

    stations = sorted(by_station.keys())
    rates = [by_station[s][1] / (by_station[s][0] + by_station[s][1]) * 100
             if (by_station[s][0] + by_station[s][1]) else 0 for s in stations]
    fig, ax = plt.subplots(figsize=(10, 5))
    bars = ax.bar(stations, rates, color="#FF9800", alpha=0.85)
    ax.axhline(y=2, color="orange", linestyle="--", linewidth=0.8, label="关注线 2%")
    ax.axhline(y=5, color="red", linestyle="--", linewidth=0.8, label="异常线 5%")
    ax.bar_label(bars, fmt="%.2f%%", fontsize=8)
    ax.set_title("各视觉工站 NG 率")
    ax.set_ylabel("NG 率 (%)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(output_dir, "health_quality_ng.png"), dpi=150)
    plt.close(fig)
    print("[OK] 图表已保存: health_quality_ng.png")

    worst = max(zip(stations, rates), key=lambda x: x[1]) if stations else ("-", 0)
    return {
        "dimension": "视觉良率",
        "status": status,
        "evidence": f"整体 NG 率 {ng_rate*100:.2f}%（NG {ng_total}/{total}），最差工站 {worst[0]}（{worst[1]:.2f}%）",
        "chart": "health_quality_ng.png",
    }


def check_offset(rows):
    """偏移漂移：异常偏移占比 + 最大偏移趋势"""
    if not rows:
        return {"dimension": "偏移漂移", "status": SKIP, "evidence": "未提供数据"}

    abnormal = sum(int(_f(r.get("abnormal_cnt"))) for r in rows)
    # abnormal_cnt 之外没有总数列时用行数近似不可靠，改用日聚合占比需要总数；
    # SKILL 的 SQL 里没有 total 列，故用 max_dx 趋势 + abnormal 绝对量判定
    max_dx_series = sorted(
        ((str(r.get("log_date")), abs(_f(r.get("max_dx")))) for r in rows),
        key=lambda x: x[0],
    )
    increasing = False
    if len(max_dx_series) >= 3:
        vals = [v for _, v in max_dx_series]
        half = len(vals) // 2
        increasing = np.mean(vals[half:]) > np.mean(vals[:half]) * 1.3

    if abnormal > 0 and increasing:
        status = BAD
    elif abnormal > 0 or increasing:
        status = WARN
    else:
        status = OK

    return {
        "dimension": "偏移漂移",
        "status": status,
        "evidence": f"异常偏移（type=2）共 {abnormal} 次；最大偏移后半段较前半段"
                    f"{'明显增大' if increasing else '无明显增大'}",
    }


def check_oee(rows):
    """OEE 水平：均值 + 连续下降检测"""
    if not rows:
        return {"dimension": "OEE 水平", "status": SKIP, "evidence": "未提供数据"}

    by_date = defaultdict(list)
    for r in rows:
        by_date[str(r.get("report_date"))].append(_f(r.get("oee_pct")))
    dates = sorted(by_date.keys())
    daily = [np.mean(by_date[d]) for d in dates]
    avg = float(np.mean(daily)) if daily else 0

    declining = 0
    max_declining = 0
    for i in range(1, len(daily)):
        declining = declining + 1 if daily[i] < daily[i - 1] else 0
        max_declining = max(max_declining, declining)

    if avg < 60 or max_declining >= 3:
        status = BAD
    elif avg < 75:
        status = WARN
    else:
        status = OK

    return {
        "dimension": "OEE 水平",
        "status": status,
        "evidence": f"周期内日均 OEE {avg:.1f}%，最长连续下降 {max_declining} 天",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--events-csv")
    ap.add_argument("--takt-csv")
    ap.add_argument("--quality-csv")
    ap.add_argument("--offset-csv")
    ap.add_argument("--oee-csv")
    ap.add_argument("--output-dir", default="log/output")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    results = [
        check_events(load_csv(args.events_csv), args.output_dir),
        check_takt(load_csv(args.takt_csv), args.output_dir),
        check_quality(load_csv(args.quality_csv), args.output_dir),
        check_offset(load_csv(args.offset_csv)),
        check_oee(load_csv(args.oee_csv)),
    ]

    statuses = [r["status"] for r in results if r["status"] != SKIP]
    if BAD in statuses:
        overall = BAD
    elif WARN in statuses:
        overall = WARN
    elif statuses:
        overall = OK
    else:
        overall = SKIP

    summary = {"overall": overall, "dimensions": results}
    out = os.path.join(args.output_dir, "health_summary.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"[OK] 健康汇总已保存: {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
