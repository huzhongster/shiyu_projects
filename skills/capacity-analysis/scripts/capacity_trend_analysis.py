#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OEE 趋势分析脚本
=================
从 oee_daily_summary 拉取的 CSV 数据生成 OEE 趋势折线图。

用法:
    python capacity_trend_analysis.py <input_csv> [--output-dir <dir>]

输入 CSV 列:
    report_date, machine_id, machine_name, availability_pct,
    performance_pct, quality_pct, oee_pct, oee_grade, total_output_qty

输出:
    - trend_oee.png         — 全部设备 OEE 日趋势叠加图
    - trend_components.png  — OEE 三要素分项趋势图
"""

import csv
import os
import sys
from collections import defaultdict
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np

# ── 中文字体配置 ──
plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def load_csv(csv_path: str) -> list[dict]:
    """加载 CSV 文件，自动处理日期列（datetime.date → str）"""
    rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            # 将可能为 datetime.date 的 report_date 转为字符串
            if "report_date" in r:
                raw = r["report_date"]
                if hasattr(raw, "strftime"):
                    r["report_date"] = raw.strftime("%Y-%m-%d")
            rows.append(r)
    return rows


def plot_oee_trend(rows: list[dict], output_dir: str):
    """绘制全部设备 OEE 日趋势叠加图"""
    by_machine = defaultdict(lambda: {"dates": [], "oee": []})

    for r in rows:
        mid = r["machine_id"]
        try:
            d = datetime.strptime(r["report_date"], "%Y-%m-%d")
        except (ValueError, KeyError):
            continue
        oee = float(r.get("oee_pct", 0))
        by_machine[mid]["dates"].append(d)
        by_machine[mid]["oee"].append(oee)

    if not by_machine:
        print("[WARN] 无有效数据，跳过 OEE 趋势绘图")
        return

    colors = ["#2196F3", "#4CAF50", "#FF9800", "#F44336", "#9C27B0"]
    fig, ax = plt.subplots(figsize=(16, 7))

    for idx, (mid, data) in enumerate(sorted(by_machine.items())):
        ax.plot(data["dates"], data["oee"], color=colors[idx % len(colors)],
                linewidth=1.2, alpha=0.85, label=f"{mid}")

    # 添加整体均值线
    all_oee = [v for d in by_machine.values() for v in d["oee"]]
    if all_oee:
        avg = np.mean(all_oee)
        ax.axhline(y=avg, color="gray", linestyle="--", linewidth=1, alpha=0.6,
                   label=f"均值 {avg:.1f}%")

    ax.axhline(y=85, color="green", linestyle=":", linewidth=0.7, alpha=0.5, label="世界级线 (85%)")
    ax.axhline(y=75, color="orange", linestyle=":", linewidth=0.7, alpha=0.5, label="良好线 (75%)")

    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    plt.xticks(rotation=30, ha="right")
    ax.set_ylabel("OEE (%)")
    ax.set_title("OEE 日趋势图 — 多设备叠加")
    ax.legend(loc="lower right", ncol=3, fontsize=8)
    ax.set_ylim(0, 105)
    ax.grid(True, alpha=0.3)

    fig.tight_layout()
    path = os.path.join(output_dir, "trend_oee.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] OEE 趋势图已保存: {path}")


def plot_components_trend(rows: list[dict], output_dir: str):
    """绘制 OEE 三要素（可用率/性能率/良品率）整体日均趋势"""
    by_date = defaultdict(lambda: {"a": [], "p": [], "q": []})

    for r in rows:
        try:
            d = datetime.strptime(r["report_date"], "%Y-%m-%d")
        except (ValueError, KeyError):
            continue
        by_date[d]["a"].append(float(r.get("availability_pct", 0)))
        by_date[d]["p"].append(float(r.get("performance_pct", 0)))
        by_date[d]["q"].append(float(r.get("quality_pct", 0)))

    if not by_date:
        print("[WARN] 无有效数据，跳过分项趋势绘图")
        return

    sorted_dates = sorted(by_date.keys())
    avg_a = [np.mean(by_date[d]["a"]) for d in sorted_dates]
    avg_p = [np.mean(by_date[d]["p"]) for d in sorted_dates]
    avg_q = [np.mean(by_date[d]["q"]) for d in sorted_dates]

    fig, ax = plt.subplots(figsize=(16, 7))
    ax.plot(sorted_dates, avg_a, color="#2196F3", linewidth=1.5, label="可用率(%)")
    ax.plot(sorted_dates, avg_p, color="#FF9800", linewidth=1.5, label="性能率(%)")
    ax.plot(sorted_dates, avg_q, color="#4CAF50", linewidth=1.5, label="良品率(%)")

    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    plt.xticks(rotation=30, ha="right")
    ax.set_ylabel("比率 (%)")
    ax.set_title("OEE 三要素分项趋势 (多设备日均值)")
    ax.legend(loc="lower right")
    ax.set_ylim(70, 105)
    ax.grid(True, alpha=0.3)

    fig.tight_layout()
    path = os.path.join(output_dir, "trend_components.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"[OK] OEE 分项趋势图已保存: {path}")


def main():
    if len(sys.argv) < 2:
        print("用法: python capacity_trend_analysis.py <input_csv> [--output-dir <dir>]")
        sys.exit(1)

    csv_path = sys.argv[1]
    output_dir = "log/output"

    # 解析 --output-dir
    for i, arg in enumerate(sys.argv):
        if arg == "--output-dir" and i + 1 < len(sys.argv):
            output_dir = sys.argv[i + 1]

    os.makedirs(output_dir, exist_ok=True)
    rows = load_csv(csv_path)
    print(f"[INFO] 加载 {len(rows)} 条记录")

    plot_oee_trend(rows, output_dir)
    plot_components_trend(rows, output_dir)


if __name__ == "__main__":
    main()
