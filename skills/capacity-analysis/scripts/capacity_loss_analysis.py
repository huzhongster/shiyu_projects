#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OEE 损失分析脚本
=================
从 oee_daily_summary 拉取的 CSV 数据生成六大损失堆叠图和停机原因帕累托图。

用法:
    python capacity_loss_analysis.py <daily_csv> [--downtime-csv <downtime_csv>] [--output-dir <dir>]

输入 CSV:
    - daily_csv:     oee_daily_summary 拉取结果（包含六大损失字段）
    - downtime_csv:  oee_downtime_events 拉取结果（可选，用于帕累托分析）

输出:
    - loss_stacked.png     — 六大损失堆叠柱状图（按设备）
    - downtime_pareto.png  — 停机原因帕累托图
"""

import csv
import os
import sys
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def load_csv(csv_path: str) -> list[dict]:
    rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            rows.append(r)
    return rows


def plot_loss_stacked(rows: list[dict], output_dir: str):
    """六大损失堆叠柱状图"""
    loss_fields = {
        "故障损失": "breakdown_loss_pct",
        "换模损失": "setup_loss_pct",
        "小停顿损失": "minor_stop_loss_pct",
        "速度损失": "speed_loss_pct",
        "启动废品损失": "startup_defect_loss_pct",
        "生产废品损失": "process_defect_loss_pct",
    }

    by_machine = defaultdict(lambda: {k: [] for k in loss_fields})
    machine_names = {}

    for r in rows:
        mid = r["machine_id"]
        if not machine_names.get(mid):
            machine_names[mid] = r.get("machine_name", mid)
        for label, col in loss_fields.items():
            val = float(r.get(col, 0) or 0)
            by_machine[mid][label].append(val)

    if not by_machine:
        print("[WARN] 无损失数据，跳过")
        return

    sorted_mids = sorted(by_machine.keys())
    labels = [f"{mid}\n{machine_names.get(mid, mid)}" for mid in sorted_mids]

    colors = ["#F44336", "#FF9800", "#FFC107", "#8BC34A", "#03A9F4", "#9C27B0"]
    loss_labels = list(loss_fields.keys())

    x = np.arange(len(sorted_mids))
    width = 0.6
    bottoms = np.zeros(len(sorted_mids))

    fig, ax = plt.subplots(figsize=(12, 7))

    for i, (label, color) in enumerate(zip(loss_labels, colors)):
        vals = [np.mean(by_machine[mid][label]) for mid in sorted_mids]
        ax.bar(x, vals, width, bottom=bottoms, label=label, color=color, alpha=0.85)
        # 标注大于2%的
        for j, v in enumerate(vals):
            if v > 2:
                ax.text(x[j], bottoms[j] + v / 2, f"{v:.1f}%", ha="center", va="center", fontsize=7)
        bottoms += vals

    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("损失占比 (%)")
    ax.set_title("六大损失堆叠分析 (按设备)")
    ax.legend(loc="upper right", fontsize=8, ncol=2)

    fig.tight_layout()
    path = os.path.join(output_dir, "loss_stacked.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 六大损失图已保存: {path}")


def plot_downtime_pareto(rows: list[dict], output_dir: str):
    """停机原因帕累托图"""
    by_reason = defaultdict(lambda: {"total_min": 0, "count": 0})

    for r in rows:
        code = r.get("reason_code", "UNKNOWN")
        detail = r.get("reason_detail", code)
        key = f"{code}: {detail}"
        by_reason[key]["total_min"] += float(r.get("duration_min", 0))
        by_reason[key]["count"] += 1

    if not by_reason:
        print("[WARN] 无停机数据，跳过帕累托")
        return

    sorted_items = sorted(by_reason.items(), key=lambda x: x[1]["total_min"], reverse=True)
    labels = [item[0] for item in sorted_items]
    values = [item[1]["total_min"] for item in sorted_items]

    # 累计占比
    total = sum(values)
    cum_pct = np.cumsum(values) / total * 100

    fig, ax1 = plt.subplots(figsize=(14, 7))

    bars = ax1.bar(labels, values, color="#2196F3", alpha=0.8)
    ax1.set_xlabel("停机原因")
    ax1.set_ylabel("停机总时长 (分钟)", color="#2196F3")
    ax1.tick_params(axis="y", labelcolor="#2196F3")
    plt.xticks(rotation=45, ha="right", fontsize=8)

    ax2 = ax1.twinx()
    ax2.plot(range(len(labels)), cum_pct, color="#F44336", marker="o", linewidth=2)
    ax2.axhline(y=80, color="gray", linestyle="--", alpha=0.5, label="80% 线")
    ax2.set_ylabel("累计占比 (%)", color="#F44336")
    ax2.tick_params(axis="y", labelcolor="#F44336")

    ax1.set_title("停机原因帕累托分析")
    fig.legend(loc="upper right", fontsize=8)

    fig.tight_layout()
    path = os.path.join(output_dir, "downtime_pareto.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 停机帕累托图已保存: {path}")


def main():
    if len(sys.argv) < 2:
        print("用法: python capacity_loss_analysis.py <daily_csv> [--downtime-csv <csv>] [--output-dir <dir>]")
        sys.exit(1)

    daily_csv = sys.argv[1]
    downtime_csv = None
    output_dir = "log/output"

    for i, arg in enumerate(sys.argv):
        if arg == "--downtime-csv" and i + 1 < len(sys.argv):
            downtime_csv = sys.argv[i + 1]
        if arg == "--output-dir" and i + 1 < len(sys.argv):
            output_dir = sys.argv[i + 1]

    os.makedirs(output_dir, exist_ok=True)

    daily_rows = load_csv(daily_csv)
    print(f"[INFO] 加载每日汇总 {len(daily_rows)} 条记录")
    plot_loss_stacked(daily_rows, output_dir)

    if downtime_csv and os.path.exists(downtime_csv):
        downtime_rows = load_csv(downtime_csv)
        print(f"[INFO] 加载停机事件 {len(downtime_rows)} 条记录")
        plot_downtime_pareto(downtime_rows, output_dir)
    else:
        print("[INFO] 未提供停机 CSV，跳过帕累托分析")


if __name__ == "__main__":
    main()
