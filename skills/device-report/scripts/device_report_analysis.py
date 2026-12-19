#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备整体分析报告脚本
=====================
汇总多板块 CSV 数据并生成图表 + 汇总 JSON。

用法:
    python device_report_analysis.py \
        [--output-csv <csv>] [--takt-csv <csv>] [--events-csv <csv>] \
        [--output-dir <dir>]

输入 CSV 列约定（由 execute_sqls 导出）:
    output: report_date, machine_id, total_output_qty, good_qty, oee_pct,
            availability_pct, performance_pct, quality_pct
    takt:   func_name, avg_ms, min_ms, max_ms, cnt
    events: event_type, cnt

输出:
    <output-dir>/report_output_trend.png
    <output-dir>/report_takt_bar.png
    <output-dir>/report_events_pie.png
    <output-dir>/report_summary.json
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


def analyze_output(rows, output_dir):
    if not rows:
        return {"section": "生产产出与OEE", "available": False}

    by_date = defaultdict(lambda: {"out": 0.0, "good": 0.0, "oee": [], "a": [], "p": [], "q": []})
    for r in rows:
        d = str(r.get("report_date"))
        by_date[d]["out"] += _f(r.get("total_output_qty"))
        by_date[d]["good"] += _f(r.get("good_qty"))
        by_date[d]["oee"].append(_f(r.get("oee_pct")))
        by_date[d]["a"].append(_f(r.get("availability_pct")))
        by_date[d]["p"].append(_f(r.get("performance_pct")))
        by_date[d]["q"].append(_f(r.get("quality_pct")))

    dates = sorted(by_date.keys())
    outputs = [by_date[d]["out"] for d in dates]
    oee_daily = [float(np.mean(by_date[d]["oee"])) for d in dates]

    fig, ax1 = plt.subplots(figsize=(13, 6))
    ax1.bar(dates, outputs, color="#2196F3", alpha=0.6, label="日产出")
    ax1.set_ylabel("产出数量", color="#2196F3")
    ax2 = ax1.twinx()
    ax2.plot(dates, oee_daily, color="#F44336", marker="o", markersize=4, linewidth=1.5, label="日均OEE")
    ax2.set_ylabel("OEE (%)", color="#F44336")
    ax2.set_ylim(0, 105)
    ax1.set_title("生产产出与 OEE 趋势")
    plt.xticks(rotation=45, ha="right", fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(output_dir, "report_output_trend.png"), dpi=150)
    plt.close(fig)
    print("[OK] 图表已保存: report_output_trend.png")

    total_out = sum(outputs)
    total_good = sum(by_date[d]["good"] for d in dates)
    all_oee = [v for d in dates for v in by_date[d]["oee"]]
    return {
        "section": "生产产出与OEE",
        "available": True,
        "total_output": total_out,
        "total_good": total_good,
        "good_rate": (total_good / total_out * 100) if total_out else 0,
        "avg_oee": float(np.mean(all_oee)) if all_oee else 0,
        "avg_availability": float(np.mean([v for d in dates for v in by_date[d]["a"]]) or 0),
        "avg_performance": float(np.mean([v for d in dates for v in by_date[d]["p"]]) or 0),
        "avg_quality": float(np.mean([v for d in dates for v in by_date[d]["q"]]) or 0),
        "chart": "report_output_trend.png",
    }


def analyze_takt(rows, output_dir):
    if not rows:
        return {"section": "节拍表现", "available": False}

    funcs = [r.get("func_name") or "unknown" for r in rows]
    avgs = [_f(r.get("avg_ms")) for r in rows]

    order = np.argsort(avgs)[::-1]
    funcs = [funcs[i] for i in order]
    avgs = [avgs[i] for i in order]

    fig, ax = plt.subplots(figsize=(11, 6))
    bars = ax.barh(funcs, avgs, color="#4CAF50", alpha=0.85)
    ax.bar_label(bars, fmt="%.0f", fontsize=8)
    ax.set_xlabel("平均耗时 (ms)")
    ax.set_title("各工序平均节拍")
    ax.invert_yaxis()
    fig.tight_layout()
    fig.savefig(os.path.join(output_dir, "report_takt_bar.png"), dpi=150)
    plt.close(fig)
    print("[OK] 图表已保存: report_takt_bar.png")

    return {
        "section": "节拍表现",
        "available": True,
        "func_count": len(rows),
        "slowest": {"func": funcs[0], "avg_ms": avgs[0]} if funcs else None,
        "fastest": {"func": funcs[-1], "avg_ms": avgs[-1]} if funcs else None,
        "chart": "report_takt_bar.png",
    }


def analyze_events(rows, output_dir):
    if not rows:
        return {"section": "系统事件", "available": False}

    by_type = {r.get("event_type") or "unknown": int(_f(r.get("cnt"))) for r in rows}
    top = dict(sorted(by_type.items(), key=lambda x: -x[1])[:8])

    fig, ax = plt.subplots(figsize=(9, 8))
    ax.pie(list(top.values()), labels=list(top.keys()), autopct="%1.1f%%",
           startangle=90, textprops={"fontsize": 8})
    ax.set_title("系统事件类型分布 (Top 8)")
    fig.tight_layout()
    fig.savefig(os.path.join(output_dir, "report_events_pie.png"), dpi=150)
    plt.close(fig)
    print("[OK] 图表已保存: report_events_pie.png")

    return {
        "section": "系统事件",
        "available": True,
        "total_events": sum(by_type.values()),
        "distribution": dict(sorted(by_type.items(), key=lambda x: -x[1])),
        "chart": "report_events_pie.png",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output-csv")
    ap.add_argument("--takt-csv")
    ap.add_argument("--events-csv")
    ap.add_argument("--output-dir", default="log/output")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    summary = {
        "sections": [
            analyze_output(load_csv(args.output_csv), args.output_dir),
            analyze_takt(load_csv(args.takt_csv), args.output_dir),
            analyze_events(load_csv(args.events_csv), args.output_dir),
        ]
    }

    out = os.path.join(args.output_dir, "report_summary.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"[OK] 报告汇总已保存: {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
