#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
同比环比对比分析脚本
=====================
对两个周期（或两组实体）的对齐 CSV 数据做深度对比。

用法:
    python compare_period_analysis.py \
        --csv-a <csv> --csv-b <csv> \
        [--label-a "本期"] [--label-b "对比期"] \
        [--metric oee_pct] [--date-col report_date] [--group-col machine_id] \
        [--output-dir log/output]

两份 CSV 需列结构一致，至少包含 date-col 与 metric 列。

输出:
    <output-dir>/compare_trend.png       — 两期按日对齐趋势叠加
    <output-dir>/compare_group_bar.png   — 分组均值对比柱状图（有 group-col 时）
    <output-dir>/compare_summary.json    — 差异/相关/波动统计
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
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def daily_series(rows, date_col, metric):
    """按日聚合均值，返回 (有序日期列表, 日均值列表)"""
    by_date = defaultdict(list)
    for r in rows:
        v = _f(r.get(metric))
        if v is not None:
            by_date[str(r.get(date_col))].append(v)
    dates = sorted(by_date.keys())
    return dates, [float(np.mean(by_date[d])) for d in dates]


def group_means(rows, group_col, metric):
    by_group = defaultdict(list)
    for r in rows:
        v = _f(r.get(metric))
        if v is not None:
            by_group[str(r.get(group_col))].append(v)
    return {g: float(np.mean(vs)) for g, vs in sorted(by_group.items())}


def cv(values):
    if not values:
        return 0.0
    m = np.mean(values)
    return float(np.std(values) / m) if m else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv-a", required=True)
    ap.add_argument("--csv-b", required=True)
    ap.add_argument("--label-a", default="本期")
    ap.add_argument("--label-b", default="对比期")
    ap.add_argument("--metric", default="oee_pct")
    ap.add_argument("--date-col", default="report_date")
    ap.add_argument("--group-col", default=None)
    ap.add_argument("--output-dir", default="log/output")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    rows_a, rows_b = load_csv(args.csv_a), load_csv(args.csv_b)
    dates_a, vals_a = daily_series(rows_a, args.date_col, args.metric)
    dates_b, vals_b = daily_series(rows_b, args.date_col, args.metric)

    if not vals_a or not vals_b:
        print("[ERROR] 某一期无有效数据，无法对比")
        raise SystemExit(1)

    mean_a, mean_b = float(np.mean(vals_a)), float(np.mean(vals_b))
    diff_abs = mean_a - mean_b
    diff_pct = (diff_abs / mean_b * 100) if mean_b else 0.0

    # 趋势一致性：按天序号对齐（取两期较短长度）
    n = min(len(vals_a), len(vals_b))
    corr = None
    if n >= 3:
        a, b = np.array(vals_a[:n]), np.array(vals_b[:n])
        if np.std(a) > 0 and np.std(b) > 0:
            corr = float(np.corrcoef(a, b)[0, 1])

    # ── 趋势叠加图（按周期内第N天对齐）──
    fig, ax = plt.subplots(figsize=(13, 6))
    ax.plot(range(1, len(vals_a) + 1), vals_a, color="#2196F3", marker="o",
            markersize=3, linewidth=1.5, label=f"{args.label_a} (均值 {mean_a:.2f})")
    ax.plot(range(1, len(vals_b) + 1), vals_b, color="#FF9800", marker="s",
            markersize=3, linewidth=1.5, linestyle="--", label=f"{args.label_b} (均值 {mean_b:.2f})")
    ax.set_xlabel("周期内第 N 天")
    ax.set_ylabel(args.metric)
    ax.set_title(f"{args.metric} 两期日趋势对比：{args.label_a} vs {args.label_b}")
    ax.legend()
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(os.path.join(args.output_dir, "compare_trend.png"), dpi=150)
    plt.close(fig)
    print("[OK] 图表已保存: compare_trend.png")

    # ── 分组对比 ──
    groups = {}
    if args.group_col:
        ga = group_means(rows_a, args.group_col, args.metric)
        gb = group_means(rows_b, args.group_col, args.metric)
        keys = sorted(set(ga) | set(gb))
        for k in keys:
            a_v, b_v = ga.get(k), gb.get(k)
            entry = {"a": a_v, "b": b_v}
            if a_v is not None and b_v:
                entry["diff_pct"] = (a_v - b_v) / b_v * 100
            groups[k] = entry

        x = np.arange(len(keys))
        w = 0.38
        fig, ax = plt.subplots(figsize=(12, 6))
        ax.bar(x - w / 2, [ga.get(k, 0) for k in keys], w, color="#2196F3", label=args.label_a)
        ax.bar(x + w / 2, [gb.get(k, 0) for k in keys], w, color="#FF9800", label=args.label_b)
        ax.set_xticks(x)
        ax.set_xticklabels(keys, rotation=30, ha="right", fontsize=8)
        ax.set_ylabel(args.metric)
        ax.set_title(f"分组均值对比：{args.label_a} vs {args.label_b}")
        ax.legend()
        fig.tight_layout()
        fig.savefig(os.path.join(args.output_dir, "compare_group_bar.png"), dpi=150)
        plt.close(fig)
        print("[OK] 图表已保存: compare_group_bar.png")

    if corr is None:
        consistency = "样本不足"
    elif corr > 0.7:
        consistency = "高度一致"
    elif corr > 0.3:
        consistency = "中度一致"
    else:
        consistency = "弱相关"

    summary = {
        "metric": args.metric,
        "label_a": args.label_a,
        "label_b": args.label_b,
        "mean_a": mean_a,
        "mean_b": mean_b,
        "diff_abs": diff_abs,
        "diff_pct": diff_pct,
        "direction": "上升" if diff_abs > 0 else ("下降" if diff_abs < 0 else "持平"),
        "trend_correlation": corr,
        "trend_consistency": consistency,
        "cv_a": cv(vals_a),
        "cv_b": cv(vals_b),
        "more_stable": args.label_a if cv(vals_a) < cv(vals_b) else args.label_b,
        "days_a": len(vals_a),
        "days_b": len(vals_b),
        "groups": groups,
    }

    out = os.path.join(args.output_dir, "compare_summary.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"[OK] 对比汇总已保存: {out}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
