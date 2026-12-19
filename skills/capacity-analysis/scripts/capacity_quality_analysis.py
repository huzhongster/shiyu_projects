#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OEE 质量缺陷分析脚本
=====================
从 oee_quality_inspections 拉取的 CSV 数据生成缺陷帕累托图和缺陷类型分布饼图。

用法:
    python capacity_quality_analysis.py <input_csv> [--output-dir <dir>]

输入 CSV 列:
    machine_id, shift_date, shift_name, inspection_time, total_inspected,
    passed_count, defect_count, scrap_count, rework_count,
    defect_type, defect_reason, defect_category, severity

输出:
    - defect_pareto.png — 缺陷原因帕累托图
    - defect_pie.png    — 缺陷类型分布饼图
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


def plot_defect_pareto(rows: list[dict], output_dir: str):
    """缺陷原因帕累托图 (按 defect_reason 汇总 defect_count)"""
    by_reason = defaultdict(int)
    for r in rows:
        reason = r.get("defect_reason", "未知原因")
        count = int(float(r.get("defect_count", 0)))
        by_reason[reason] += count

    if not by_reason:
        print("[WARN] 无缺陷数据，跳过帕累托")
        return

    sorted_items = sorted(by_reason.items(), key=lambda x: x[1], reverse=True)[:15]
    labels = [item[0] for item in sorted_items]
    values = [item[1] for item in sorted_items]

    total = sum(by_reason.values())
    cum_pct = np.cumsum([v for _, v in sorted_items]) / total * 100

    fig, ax1 = plt.subplots(figsize=(14, 7))

    bars = ax1.bar(labels, values, color="#FF9800", alpha=0.8)
    ax1.set_xlabel("缺陷原因")
    ax1.set_ylabel("缺陷数量 (件)", color="#FF9800")
    ax1.tick_params(axis="y", labelcolor="#FF9800")
    plt.xticks(rotation=30, ha="right", fontsize=9)

    ax2 = ax1.twinx()
    ax2.plot(range(len(labels)), cum_pct, color="#F44336", marker="D", linewidth=2)
    ax2.axhline(y=80, color="gray", linestyle="--", alpha=0.5, label="80% 线")
    ax2.set_ylabel("累计占比 (%)", color="#F44336")
    ax2.tick_params(axis="y", labelcolor="#F44336")

    ax1.set_title("质量缺陷原因帕累托分析 (Top 15)")
    fig.legend(loc="upper right", fontsize=8)

    fig.tight_layout()
    path = os.path.join(output_dir, "defect_pareto.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 缺陷帕累托图已保存: {path}")


def plot_defect_pie(rows: list[dict], output_dir: str):
    """缺陷类型分布饼图 (按 defect_type 汇总)"""
    by_type = defaultdict(int)
    for r in rows:
        dtype = r.get("defect_type", "未知")
        count = int(float(r.get("defect_count", 0)))
        by_type[dtype] += count

    if not by_type:
        return

    sorted_items = sorted(by_type.items(), key=lambda x: x[1], reverse=True)
    labels = [item[0] for item in sorted_items]
    values = [item[1] for item in sorted_items]
    colors = ["#F44336", "#FF9800", "#2196F3", "#4CAF50", "#9C27B0"]

    fig, ax = plt.subplots(figsize=(8, 8))
    wedges, texts, autotexts = ax.pie(
        values, labels=labels, autopct="%1.1f%%",
        colors=colors[:len(labels)], startangle=140,
        textprops={"fontsize": 10}
    )
    ax.set_title("缺陷类型分布", fontsize=14)

    path = os.path.join(output_dir, "defect_pie.png")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"[OK] 缺陷饼图已保存: {path}")


def main():
    if len(sys.argv) < 2:
        print("用法: python capacity_quality_analysis.py <input_csv> [--output-dir <dir>]")
        sys.exit(1)

    csv_path = sys.argv[1]
    output_dir = "log/output"

    for i, arg in enumerate(sys.argv):
        if arg == "--output-dir" and i + 1 < len(sys.argv):
            output_dir = sys.argv[i + 1]

    os.makedirs(output_dir, exist_ok=True)
    rows = load_csv(csv_path)
    print(f"[INFO] 加载 {len(rows)} 条质量检验记录")

    plot_defect_pareto(rows, output_dir)
    plot_defect_pie(rows, output_dir)


if __name__ == "__main__":
    main()
