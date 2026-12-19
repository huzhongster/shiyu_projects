#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单设备 OEE 趋势分析脚本（含下降点标注）
========================================
从 oee_daily_summary 拉取的 CSV 数据生成单设备 OEE 趋势图，
自动识别并标注显著下降点（日环比下降超过阈值）。

用法:
    python capacity_single_device_trend.py <input_csv> [--output-dir <dir>] [--threshold <pct>]

输入 CSV 列:
    report_date, machine_id, machine_name, oee_pct, availability_pct,
    performance_pct, quality_pct, planned_production_min, actual_running_min,
    total_downtime_min, total_output_qty, good_output_qty, defect_output_qty,
    breakdown_min, setup_adjust_min, speed_loss_min, minor_stop_count,
    breakdown_loss_pct, setup_loss_pct, minor_stop_loss_pct, speed_loss_pct,
    startup_defect_loss_pct, process_defect_loss_pct, target_oee_pct, oee_gap_pct, oee_grade

输出:
    - trend_oee_single.png       — 单设备 OEE 日趋势图（含下降点标注）
    - trend_components_single.png — OEE 三要素分项趋势图
    - trend_loss_stacked.png     — 六大损失堆叠面积图
    - drop_points.json           — 下降点分析 JSON
"""

import csv
import json
import os
import sys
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
    rows = []
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            if "report_date" in r:
                raw = r["report_date"]
                if hasattr(raw, "strftime"):
                    r["report_date"] = raw.strftime("%Y-%m-%d")
            rows.append(r)
    return rows


def detect_drops(dates, oee_values, threshold=5.0):
    """
    检测日环比显著下降点。
    返回: [(index, date, oee, prev_oee, drop_pct), ...]
    """
    drops = []
    for i in range(1, len(oee_values)):
        prev = oee_values[i - 1]
        curr = oee_values[i]
        drop = prev - curr
        if drop >= threshold:
            drops.append({
                "index": i,
                "date": dates[i].strftime("%Y-%m-%d"),
                "oee": round(curr, 2),
                "prev_oee": round(prev, 2),
                "drop_pct": round(drop, 2),
                "prev_date": dates[i - 1].strftime("%Y-%m-%d"),
            })
    return drops


def plot_single_oee_trend(rows, output_dir, threshold=5.0):
    """绘制单设备 OEE 趋势图，标注下降点"""
    if not rows:
        print("[WARN] 无数据")
        return None

    machine_name = rows[0].get("machine_name", rows[0].get("machine_id", "Unknown"))
    machine_id = rows[0].get("machine_id", "Unknown")

    dates = []
    oee_vals = []
    a_vals = []
    p_vals = []
    q_vals = []
    downtime_vals = []
    breakdown_vals = []

    for r in rows:
        try:
            d = datetime.strptime(r["report_date"], "%Y-%m-%d")
        except (ValueError, KeyError):
            continue
        dates.append(d)
        oee_vals.append(float(r.get("oee_pct", 0)))
        a_vals.append(float(r.get("availability_pct", 0)))
        p_vals.append(float(r.get("performance_pct", 0)))
        q_vals.append(float(r.get("quality_pct", 0)))
        downtime_vals.append(float(r.get("total_downtime_min", 0)))
        breakdown_vals.append(float(r.get("breakdown_min", 0)))

    if not dates:
        print("[WARN] 无有效日期")
        return None

    # 检测下降点
    drops = detect_drops(dates, oee_vals, threshold)

    # ── 图1: OEE 趋势 + 下降点标注 ──
    fig, ax = plt.subplots(figsize=(16, 7))

    # 主趋势线
    ax.plot(dates, oee_vals, color="#2196F3", linewidth=2.5, marker="o",
            markersize=8, markerfacecolor="white", markeredgewidth=2,
            markeredgecolor="#2196F3", label="OEE (%)", zorder=3)

    # 填充区域
    ax.fill_between(dates, oee_vals, alpha=0.08, color="#2196F3")

    # 标注每个点的数值
    for d, v in zip(dates, oee_vals):
        ax.annotate(f"{v:.1f}", (d, v), textcoords="offset points",
                    xytext=(0, 12), ha="center", fontsize=8, color="#333")

    # 标注下降点
    for drop in drops:
        idx = drop["index"]
        ax.annotate(
            f"▼ -{drop['drop_pct']:.1f}%",
            (dates[idx], oee_vals[idx]),
            textcoords="offset points",
            xytext=(0, -22),
            ha="center",
            fontsize=10,
            fontweight="bold",
            color="#F44336",
            arrowprops=dict(arrowstyle="->", color="#F44336", lw=1.5),
        )
        # 高亮下降点
        ax.scatter(dates[idx], oee_vals[idx], color="#F44336", s=120,
                   zorder=5, edgecolors="white", linewidth=1.5)

    # 参考线
    target = float(rows[0].get("target_oee_pct", 80))
    ax.axhline(y=target, color="green", linestyle="--", linewidth=1, alpha=0.6,
               label=f"目标线 ({target}%)")
    ax.axhline(y=85, color="#4CAF50", linestyle=":", linewidth=0.7, alpha=0.4,
               label="世界级线 (85%)")
    ax.axhline(y=75, color="#FF9800", linestyle=":", linewidth=0.7, alpha=0.4,
               label="良好线 (75%)")
    ax.axhline(y=60, color="#F44336", linestyle=":", linewidth=0.7, alpha=0.4,
               label="一般线 (60%)")

    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax.xaxis.set_major_locator(mdates.DayLocator())
    plt.xticks(rotation=30, ha="right")
    ax.set_ylabel("OEE (%)")
    ax.set_title(f"{machine_name} ({machine_id}) OEE 日趋势 — {dates[0].strftime('%Y-%m-%d')} 至 {dates[-1].strftime('%Y-%m-%d')}")
    ax.legend(loc="lower left", fontsize=8)
    ax.set_ylim(max(0, min(oee_vals) - 15), 105)
    ax.grid(True, alpha=0.3)
    ax.set_xlim(dates[0], dates[-1])

    fig.tight_layout()
    path1 = os.path.join(output_dir, "trend_oee_single.png")
    fig.savefig(path1, dpi=150)
    plt.close(fig)
    print(f"[OK] 单设备 OEE 趋势图: {path1}")

    # ── 图2: OEE 三要素分项趋势 ──
    fig2, ax2 = plt.subplots(figsize=(16, 7))
    ax2.plot(dates, a_vals, color="#2196F3", linewidth=2, marker="s",
             markersize=6, label="可用率 (%)")
    ax2.plot(dates, p_vals, color="#FF9800", linewidth=2, marker="^",
             markersize=6, label="性能率 (%)")
    ax2.plot(dates, q_vals, color="#4CAF50", linewidth=2, marker="D",
             markersize=6, label="良品率 (%)")

    # 标注下降点对应的三要素
    for drop in drops:
        idx = drop["index"]
        ax2.axvline(x=dates[idx], color="#F44336", linestyle="--", alpha=0.4, linewidth=1)

    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax2.xaxis.set_major_locator(mdates.DayLocator())
    plt.xticks(rotation=30, ha="right")
    ax2.set_ylabel("比率 (%)")
    ax2.set_title(f"{machine_name} ({machine_id}) OEE 三要素分项趋势")
    ax2.legend(loc="lower left", fontsize=9)
    ax2.set_ylim(70, 105)
    ax2.grid(True, alpha=0.3)

    fig2.tight_layout()
    path2 = os.path.join(output_dir, "trend_components_single.png")
    fig2.savefig(path2, dpi=150)
    plt.close(fig2)
    print(f"[OK] 三要素趋势图: {path2}")

    # ── 图3: 停机时间与 OEE 对比 ──
    fig3, ax3a = plt.subplots(figsize=(16, 7))
    ax3b = ax3a.twinx()

    bars = ax3a.bar(dates, downtime_vals, color="#FF9800", alpha=0.6, label="总停机时间 (min)", width=0.6)
    ax3a.bar(dates, breakdown_vals, color="#F44336", alpha=0.8, label="故障停机 (min)", width=0.6)

    ax3b.plot(dates, oee_vals, color="#2196F3", linewidth=2.5, marker="o",
              markersize=8, label="OEE (%)")

    ax3a.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax3a.xaxis.set_major_locator(mdates.DayLocator())
    plt.xticks(rotation=30, ha="right")
    ax3a.set_ylabel("停机时间 (min)")
    ax3b.set_ylabel("OEE (%)")
    ax3a.set_title(f"{machine_name} ({machine_id}) 停机时间 vs OEE 对比")

    lines1, labels1 = ax3a.get_legend_handles_labels()
    lines2, labels2 = ax3b.get_legend_handles_labels()
    ax3a.legend(lines1 + lines2, labels1 + labels2, loc="upper right", fontsize=8)

    ax3a.grid(True, alpha=0.3)
    fig3.tight_layout()
    path3 = os.path.join(output_dir, "trend_downtime_vs_oee.png")
    fig3.savefig(path3, dpi=150)
    plt.close(fig3)
    print(f"[OK] 停机 vs OEE 图: {path3}")

    # ── 图4: 六大损失堆叠面积图 ──
    loss_labels = ["故障损失", "换模调整", "小停顿", "速度降低", "启动废品", "生产废品"]
    loss_keys = ["breakdown_loss_pct", "setup_loss_pct", "minor_stop_loss_pct",
                 "speed_loss_pct", "startup_defect_loss_pct", "process_defect_loss_pct"]
    loss_colors = ["#F44336", "#FF9800", "#FFEB3B", "#2196F3", "#9C27B0", "#795548"]

    loss_data = {k: [] for k in loss_keys}
    for r in rows:
        for k in loss_keys:
            loss_data[k].append(float(r.get(k, 0)))

    fig4, ax4 = plt.subplots(figsize=(16, 7))
    ax4.stackplot(dates,
                  [loss_data["breakdown_loss_pct"], loss_data["setup_loss_pct"],
                   loss_data["minor_stop_loss_pct"], loss_data["speed_loss_pct"],
                   loss_data["startup_defect_loss_pct"], loss_data["process_defect_loss_pct"]],
                  labels=loss_labels, colors=loss_colors, alpha=0.8)

    ax4.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    ax4.xaxis.set_major_locator(mdates.DayLocator())
    plt.xticks(rotation=30, ha="right")
    ax4.set_ylabel("损失占比 (%)")
    ax4.set_title(f"{machine_name} ({machine_id}) 六大损失堆叠图")
    ax4.legend(loc="upper right", fontsize=8)
    ax4.grid(True, alpha=0.3, axis="y")

    fig4.tight_layout()
    path4 = os.path.join(output_dir, "trend_loss_stacked.png")
    fig4.savefig(path4, dpi=150)
    plt.close(fig4)
    print(f"[OK] 六大损失堆叠图: {path4}")

    # ── 保存下降点 JSON ──
    json_path = os.path.join(output_dir, "drop_points.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({
            "machine_id": machine_id,
            "machine_name": machine_name,
            "threshold": threshold,
            "drop_count": len(drops),
            "drops": drops,
        }, f, ensure_ascii=False, indent=2)
    print(f"[OK] 下降点 JSON: {json_path}")

    return {
        "machine_id": machine_id,
        "machine_name": machine_name,
        "drops": drops,
        "oee_min": min(oee_vals),
        "oee_max": max(oee_vals),
        "oee_avg": round(np.mean(oee_vals), 2),
        "charts": {
            "trend_oee": path1,
            "trend_components": path2,
            "downtime_vs_oee": path3,
            "loss_stacked": path4,
        }
    }


def main():
    if len(sys.argv) < 2:
        print("用法: python capacity_single_device_trend.py <input_csv> [--output-dir <dir>] [--threshold <pct>]")
        sys.exit(1)

    csv_path = sys.argv[1]
    output_dir = "log/output"
    threshold = 5.0

    for i, arg in enumerate(sys.argv):
        if arg == "--output-dir" and i + 1 < len(sys.argv):
            output_dir = sys.argv[i + 1]
        if arg == "--threshold" and i + 1 < len(sys.argv):
            threshold = float(sys.argv[i + 1])

    os.makedirs(output_dir, exist_ok=True)
    rows = load_csv(csv_path)
    print(f"[INFO] 加载 {len(rows)} 条记录")

    result = plot_single_oee_trend(rows, output_dir, threshold)
    if result:
        print(f"\n[SUMMARY] {result['machine_name']}: "
              f"OEE 均值={result['oee_avg']}%, "
              f"最高={result['oee_max']}%, "
              f"最低={result['oee_min']}%, "
              f"下降点={len(result['drops'])}个")


if __name__ == "__main__":
    main()
