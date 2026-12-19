#!/usr/bin/env python3
"""Generate OEE equipment ranking bar chart from CSV data."""
import csv
import os
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Noto Sans CJK SC", "WenQuanYi Micro Hei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

CSV_PATH = "/log/output/sql_result_767b1017_oee_daily_summary.csv"
OUTPUT_DIR = "/deepagent_plc/data"
os.makedirs(OUTPUT_DIR, exist_ok=True)

# Load CSV
rows = []
with open(CSV_PATH, "r", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    for r in reader:
        rows.append(r)

print(f"[INFO] Loaded {len(rows)} records")

# Aggregate by machine
by_machine = defaultdict(lambda: {"oee": [], "a": [], "p": [], "q": [], "target": [], "name": ""})
for r in rows:
    mid = r["machine_id"]
    by_machine[mid]["oee"].append(float(r.get("oee_pct", 0)))
    by_machine[mid]["a"].append(float(r.get("availability_pct", 0)))
    by_machine[mid]["p"].append(float(r.get("performance_pct", 0)))
    by_machine[mid]["q"].append(float(r.get("quality_pct", 0)))
    by_machine[mid]["target"].append(float(r.get("target_oee_pct", 0)))
    if not by_machine[mid]["name"]:
        by_machine[mid]["name"] = r.get("machine_name", mid)

# Sort by OEE descending
sorted_machines = sorted(by_machine.items(), key=lambda x: np.mean(x[1]["oee"]), reverse=True)

# Print ranking
print("\n========== OEE RANKING ==========")
for rank, (mid, data) in enumerate(sorted_machines, 1):
    avg_oee = np.mean(data["oee"])
    avg_a = np.mean(data["a"])
    avg_p = np.mean(data["p"])
    avg_q = np.mean(data["q"])
    avg_target = np.mean(data["target"])
    print(f"#{rank} {mid} ({data['name']}): OEE={avg_oee:.1f}%, A={avg_a:.1f}%, P={avg_p:.1f}%, Q={avg_q:.1f}%, Target={avg_target:.1f}%")

# ============ Chart 1: OEE Ranking Bar Chart ============
labels = [f"{mid}\n({data['name']})" for mid, data in sorted_machines]
oee_vals = [np.mean(data["oee"]) for _, data in sorted_machines]
a_vals = [np.mean(data["a"]) for _, data in sorted_machines]
p_vals = [np.mean(data["p"]) for _, data in sorted_machines]
q_vals = [np.mean(data["q"]) for _, data in sorted_machines]
target_vals = [np.mean(data["target"]) for _, data in sorted_machines]

x = np.arange(len(labels))
width = 0.18

fig, ax = plt.subplots(figsize=(14, 8))

bars1 = ax.bar(x - 1.5 * width, oee_vals, width, label="OEE (%)", color="#F44336", zorder=3)
bars2 = ax.bar(x - 0.5 * width, a_vals, width, label="可用率 (%)", color="#2196F3", zorder=3)
bars3 = ax.bar(x + 0.5 * width, p_vals, width, label="性能率 (%)", color="#FF9800", zorder=3)
bars4 = ax.bar(x + 1.5 * width, q_vals, width, label="良品率 (%)", color="#4CAF50", zorder=3)

# Target line
for i, t in enumerate(target_vals):
    ax.plot([i - 2 * width, i + 2 * width], [t, t], color="gray", linestyle="--", linewidth=1.5, alpha=0.8)
ax.plot([], [], color="gray", linestyle="--", linewidth=1.5, label="目标OEE")

# World-class line
ax.axhline(y=85, color="gold", linestyle=":", linewidth=1.2, alpha=0.8, label="世界级线 85%")

# Value labels on bars
for bar in [bars1, bars2, bars3, bars4]:
    for rect in bar:
        h = rect.get_height()
        ax.text(rect.get_x() + rect.get_width() / 2, h + 0.3, f"{h:.1f}",
                ha="center", va="bottom", fontsize=6.5, fontweight="bold")

# Highlight worst performer
worst_mid, worst_data = sorted_machines[-1]
worst_idx = len(sorted_machines) - 1
ax.annotate(f"⚠ 最差设备\n{worst_mid}\nOEE={np.mean(worst_data['oee']):.1f}%",
            xy=(worst_idx, np.mean(worst_data['oee'])),
            xytext=(worst_idx, np.mean(worst_data['oee']) - 18),
            fontsize=10, color="red", fontweight="bold",
            ha="center",
            bbox=dict(boxstyle="round,pad=0.3", facecolor="#FFEBEE", edgecolor="red", alpha=0.9),
            arrowprops=dict(arrowstyle="->", color="red", lw=2))

ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylabel("百分比 (%)", fontsize=12)
ax.set_title("过去7天设备 OEE 排名对比分析", fontsize=16, fontweight="bold")
ax.legend(loc="lower right", ncol=3, fontsize=8)
ax.set_ylim(0, 115)
ax.grid(True, alpha=0.2, axis="y")

fig.tight_layout()
path1 = os.path.join(OUTPUT_DIR, "equip_bar.png")
fig.savefig(path1, dpi=150)
plt.close(fig)
print(f"[OK] Bar chart saved: {path1}")

# ============ Chart 2: OEE-only ranking (clean version) ============
fig2, ax2 = plt.subplots(figsize=(12, 6))
colors = ["#4CAF50" if v >= 85 else "#FF9800" if v >= 75 else "#FF5722" if v >= 60 else "#F44336" 
          for v in oee_vals]
bars = ax2.bar(x, oee_vals, color=colors, edgecolor="white", linewidth=1.2, zorder=3)

# Target markers
ax2.scatter(x, target_vals, marker="_", s=400, color="black", linewidth=2, zorder=5, label="目标OEE")

for i, (bar, val, tgt) in enumerate(zip(bars, oee_vals, target_vals)):
    gap = val - tgt
    gap_text = f"+{gap:.1f}" if gap >= 0 else f"{gap:.1f}"
    color = "green" if gap >= 0 else "red"
    ax2.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 1.5,
             f"{val:.1f}%\n({gap_text})",
             ha="center", va="bottom", fontsize=9, fontweight="bold", color=color)

ax2.axhline(y=85, color="gold", linestyle=":", linewidth=1.5, alpha=0.8, label="世界级线 85%")
ax2.set_xticks(x)
ax2.set_xticklabels(labels, fontsize=10)
ax2.set_ylabel("OEE (%)", fontsize=12)
ax2.set_title("过去7天设备 OEE 排名 (含目标差距)", fontsize=16, fontweight="bold")
ax2.legend(fontsize=9)
ax2.set_ylim(0, 115)
ax2.grid(True, alpha=0.2, axis="y")

fig2.tight_layout()
path2 = os.path.join(OUTPUT_DIR, "equip_oee_ranking.png")
fig2.savefig(path2, dpi=150)
plt.close(fig2)
print(f"[OK] OEE ranking chart saved: {path2}")

# ============ Chart 3: Daily OEE trend per machine ============
fig3, ax3 = plt.subplots(figsize=(14, 7))

# Group by machine and date
from collections import OrderedDict
machine_dates = defaultdict(lambda: OrderedDict())
all_dates = set()
for r in rows:
    mid = r["machine_id"]
    date = r["report_date"]
    all_dates.add(date)
    machine_dates[mid][date] = float(r.get("oee_pct", 0))

all_dates = sorted(all_dates)
date_labels = [d[-5:] for d in all_dates]  # MM-DD format

colors_line = {"CNC-01": "#4CAF50", "STP-01": "#2196F3", "CNC-02": "#FF9800", 
               "INJ-01": "#9C27B0", "ASM-01": "#F44336"}

for mid, date_dict in sorted(machine_dates.items()):
    name = by_machine[mid]["name"]
    vals = [date_dict.get(d, None) for d in all_dates]
    x_vals = [i for i, v in enumerate(vals) if v is not None]
    y_vals = [v for v in vals if v is not None]
    color = colors_line.get(mid, "#333333")
    ax3.plot(x_vals, y_vals, marker="o", linewidth=2, markersize=6, 
             label=f"{mid} ({name})", color=color)

ax3.axhline(y=85, color="gold", linestyle=":", linewidth=1, alpha=0.6, label="世界级线 85%")
ax3.set_xticks(range(len(all_dates)))
ax3.set_xticklabels(date_labels, fontsize=9)
ax3.set_ylabel("OEE (%)", fontsize=12)
ax3.set_title("过去7天各设备 OEE 日趋势", fontsize=16, fontweight="bold")
ax3.legend(loc="lower left", fontsize=8, ncol=3)
ax3.set_ylim(0, 105)
ax3.grid(True, alpha=0.2)

fig3.tight_layout()
path3 = os.path.join(OUTPUT_DIR, "equip_oee_trend.png")
fig3.savefig(path3, dpi=150)
plt.close(fig3)
print(f"[OK] Trend chart saved: {path3}")

print("\n[DONE] All charts generated successfully!")
