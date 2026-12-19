#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OEE 设备对比分析脚本
====================
从 oee_daily_summary 拉取的 CSV 生成设备 OEE 对比柱状图和雷达图。

用法:
    python capacity_equipment_compare.py <input_csv> [--output-dir <dir>]

输入 CSV 列: 同 capacity_trend_analysis.py
输出:
    - equip_bar.png   — 设备 OEE 柱状图（含目标OEE对比线）
    - equip_radar.png — 设备 OEE 三要素雷达图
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


def plot_equipment_bar(rows: list[dict], output_dir: str):
    """绘制设备 OEE 均值柱状图"""
    by_machine = defaultdict(lambda: {"oee": [], "a": [], "p": [], "q": [], "name": ""})

    for r in rows:
        mid = r["machine_id"]
        by_machine[mid]["oee"].append(float(r.get("oee_pct", 0)))
        by_machine[mid]["a"].append(float(r.get("availability_pct", 0)))
        by_machine[mid]["p"].append(float(r.get("performance_pct", 0)))
        by_machine[mid]["q"].append(float(r.get("quality_pct", 0)))
        if not by_machine[mid]["name"]:
            by_machine[mid]["name"] = r.get("machine_name", mid)

    if not by_machine:
        print("[WARN] 无数据，跳过设备柱状图")
        return

    # 排序: OEE 降序
    sorted_machines = sorted(by_machine.items(), key=lambda x: np.mean(x[1]["oee"]), reverse=True)
    labels = [f"{mid}\n({data['name']})" for mid, data in sorted_machines]
    oee_vals = [np.mean(data["oee"]) for _, data in sorted_machines]
    a_vals = [np.mean(data["a"]) for _, data in sorted_machines]
    p_vals = [np.mean(data["p"]) for _, data in sorted_machines]
    q_vals = [np.mean(data["q"]) for _, data in sorted_machines]

    x = np.arange(len(labels))
    width = 0.2

    fig, ax = plt.subplots(figsize=(12, 7))
    bars1 = ax.bar(x - 1.5 * width, oee_vals, width, label="OEE(%)", color="#F44336")
    bars2 = ax.bar(x - 0.5 * width, a_vals, width, label="可用率(%)", color="#2196F3")
    bars3 = ax.bar(x + 0.5 * width, p_vals, width, label="性能率(%)", color="#FF9800")
    bars4 = ax.bar(x + 1.5 * width, q_vals, width, label="良品率(%)", color="#4CAF50")

    ax.axhline(y=85, color="gray", linestyle="--", linewidth=0.8, alpha=0.7, label="世界级线 85%")

    # 数值标注
    for bar in [bars1, bars2, bars3, bars4]:
        for rect in bar:
            h = rect.get_height()
            ax.text(rect.get_x() + rect.get_width() / 2, h + 0.5, f"{h:.1f}",
                    ha="center", va="bottom", fontsize=7)

    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("百分比 (%)")
    ax.set_title("设备 OEE 对比分析 (含目标线 85%)")
    ax.legend(loc="lower right", ncol=2, fontsize=8)
    ax.set_ylim(0, 110)
    ax.grid(True, alpha=0.2, axis="y")

    fig.tight_layout()
    path = os.path.join(output_dir, "equip_bar.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] 设备柱状图已保存: {path}")


def plot_equipment_radar(rows: list[dict], output_dir: str):
    """绘制设备 OEE 三要素雷达图"""
    by_machine = defaultdict(lambda: {"a": [], "p": [], "q": [], "name": ""})

    for r in rows:
        mid = r["machine_id"]
        by_machine[mid]["a"].append(float(r.get("availability_pct", 0)))
        by_machine[mid]["p"].append(float(r.get("performance_pct", 0)))
        by_machine[mid]["q"].append(float(r.get("quality_pct", 0)))
        if not by_machine[mid]["name"]:
            by_machine[mid]["name"] = r.get("machine_name", mid)

    if not by_machine:
        return

    categories = ["可用率", "性能率", "良品率"]
    N = len(categories)
    angles = [n / float(N) * 2 * np.pi for n in range(N)]
    angles += angles[:1]

    colors = ["#2196F3", "#4CAF50", "#FF9800", "#F44336", "#9C27B0"]
    fig, ax = plt.subplots(figsize=(8, 8), subplot_kw=dict(polar=True))

    for idx, (mid, data) in enumerate(sorted(by_machine.items())):
        values = [np.mean(data["a"]), np.mean(data["p"]), np.mean(data["q"])]
        values += values[:1]
        ax.fill(angles, values, alpha=0.10, color=colors[idx % len(colors)])
        ax.plot(angles, values, color=colors[idx % len(colors)], linewidth=2, label=f"{mid}")

    ax.set_xticks(angles[:-1])
    ax.set_xticklabels(categories, fontsize=12)
    ax.set_ylim(60, 100)
    ax.set_title("设备 OEE 三要素雷达图", y=1.08, fontsize=14)
    ax.legend(loc="upper right", bbox_to_anchor=(1.25, 1.1))

    fig.tight_layout()
    path = os.path.join(output_dir, "equip_radar.png")
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"[OK] 设备雷达图已保存: {path}")


def main():
    if len(sys.argv) < 2:
        print("用法: python capacity_equipment_compare.py <input_csv> [--output-dir <dir>]")
        sys.exit(1)

    csv_path = sys.argv[1]
    output_dir = "log/output"

    for i, arg in enumerate(sys.argv):
        if arg == "--output-dir" and i + 1 < len(sys.argv):
            output_dir = sys.argv[i + 1]

    os.makedirs(output_dir, exist_ok=True)
    rows = load_csv(csv_path)
    print(f"[INFO] 加载 {len(rows)} 条记录")

    plot_equipment_bar(rows, output_dir)
    plot_equipment_radar(rows, output_dir)


if __name__ == "__main__":
    main()
