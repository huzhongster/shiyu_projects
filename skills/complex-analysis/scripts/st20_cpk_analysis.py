#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ST20 工位 CPK 过程能力分析脚本。

读取 ST20 四个关键指标（焊接电流/铆接压力/焊接电压/骨架对齐度）的原始测量数据，
计算均值、标准差、CP、CPU、CPL、CPK，生成直方图（含规格限）与时序图。
"""

import csv
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

OUT_DIR = "log/output/st20_cpk"
os.makedirs(OUT_DIR, exist_ok=True)

# 指标配置: (csv路径, 字段, 标签, 单位, USL, LSL, 目标)
METRICS = [
    ("/tmp/st20_weld_current.csv", "weld_current_a", "焊接电流", "A", 300.0, 270.0, 285.0),
    ("/tmp/st20_rivet_force.csv", "rivet_force_kn", "铆接压力", "kN", 40.0, 28.0, 34.0),
    ("/tmp/st20_weld_voltage.csv", "weld_voltage_v", "焊接电压", "V", 26.0, 22.0, 24.0),
    ("/tmp/st20_frame_alignment.csv", "frame_alignment_mm", "骨架对齐度", "mm", 0.8, None, 0.4),
]


def load_values(path, field):
    vals = []
    times = []
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                v = float(row.get("_value"))
            except (TypeError, ValueError):
                continue
            vals.append(v)
            times.append(row.get("_time", ""))
    return np.array(vals), times


def compute_cpk(vals, usl, lsl):
    n = len(vals)
    mean = float(np.mean(vals))
    sigma = float(np.std(vals, ddof=1))
    if sigma == 0:
        return None
    cpu = (usl - mean) / (3 * sigma) if usl is not None else None
    cpl = (mean - lsl) / (3 * sigma) if lsl is not None else None
    if cpu is not None and cpl is not None:
        cpk = min(cpu, cpl)
        cp = (usl - lsl) / (6 * sigma)
    elif cpu is not None:
        cpk = cpu
        cp = None
    else:
        cpk = cpl
        cp = None
    return {
        "n": n, "mean": mean, "sigma": sigma,
        "cpu": cpu, "cpl": cpl, "cpk": cpk, "cp": cp,
    }


def grade(cpk):
    if cpk is None:
        return "N/A"
    if cpk >= 1.67:
        return "优秀"
    if cpk >= 1.33:
        return "良好"
    if cpk >= 1.0:
        return "合格"
    if cpk >= 0.67:
        return "不足"
    return "严重不足"


def plot_histogram(vals, label, unit, usl, lsl, target, result, fname):
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.hist(vals, bins=40, color="#4C9BE8", edgecolor="white", alpha=0.85)
    mean = result["mean"]
    sigma = result["sigma"]
    # 规格限
    xmin, xmax = ax.get_xlim()
    if lsl is not None:
        ax.axvline(lsl, color="red", linestyle="--", linewidth=1.5, label=f"LSL={lsl}")
    if usl is not None:
        ax.axvline(usl, color="red", linestyle="--", linewidth=1.5, label=f"USL={usl}")
    ax.axvline(mean, color="green", linestyle="-", linewidth=2, label=f"均值={mean:.3f}")
    if target is not None:
        ax.axvline(target, color="orange", linestyle=":", linewidth=1.5, label=f"目标={target}")
    # 正态曲线
    xs = np.linspace(xmin, xmax, 300)
    ys = (1 / (sigma * np.sqrt(2 * np.pi))) * np.exp(-0.5 * ((xs - mean) / sigma) ** 2)
    ax2 = ax.twinx()
    ax2.plot(xs, ys * len(vals) * (xmax - xmin) / 40, color="darkblue", linewidth=2, label="正态拟合")
    ax2.set_yticks([])
    ax.set_xlabel(f"{label} ({unit})")
    ax.set_ylabel("频数")
    ax.set_title(f"ST20 {label} 分布直方图  (CPK={result['cpk']:.3f}, n={result['n']})")
    ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, fname), dpi=120)
    plt.close(fig)


def plot_timeseries(vals, times, label, unit, usl, lsl, fname):
    fig, ax = plt.subplots(figsize=(12, 4))
    xs = range(len(vals))
    ax.plot(xs, vals, color="#4C9BE8", linewidth=0.8, alpha=0.8)
    mean = float(np.mean(vals))
    ax.axhline(mean, color="green", linestyle="-", linewidth=1.5, label=f"均值={mean:.3f}")
    if lsl is not None:
        ax.axhline(lsl, color="red", linestyle="--", linewidth=1.2, label=f"LSL={lsl}")
    if usl is not None:
        ax.axhline(usl, color="red", linestyle="--", linewidth=1.2, label=f"USL={usl}")
    ax.set_xlabel("样本序号")
    ax.set_ylabel(f"{label} ({unit})")
    ax.set_title(f"ST20 {label} 时序图")
    ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(os.path.join(OUT_DIR, fname), dpi=120)
    plt.close(fig)


def main():
    summary = {}
    for path, field, label, unit, usl, lsl, target in METRICS:
        vals, times = load_values(path, field)
        result = compute_cpk(vals, usl, lsl)
        result["label"] = label
        result["unit"] = unit
        result["usl"] = usl
        result["lsl"] = lsl
        result["target"] = target
        result["grade"] = grade(result["cpk"])
        summary[field] = result
        safe = field
        plot_histogram(vals, label, unit, usl, lsl, target, result, f"hist_{safe}.png")
        plot_timeseries(vals, times, label, unit, usl, lsl, f"ts_{safe}.png")
        print(f"[{label}] n={result['n']} mean={result['mean']:.4f} sigma={result['sigma']:.4f} "
              f"CPK={result['cpk']:.4f} CP={result['cp']} grade={result['grade']}")

    with open(os.path.join(OUT_DIR, "cpk_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("DONE")


if __name__ == "__main__":
    main()
