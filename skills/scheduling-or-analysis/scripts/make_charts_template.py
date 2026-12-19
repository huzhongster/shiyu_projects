# -*- coding: utf-8 -*-
"""
排产分析图表模板（读取 scheduling_model 输出的 scenario_results.json）
用法: python make_charts_template.py <scenario_results.json路径> <输出目录>
生成4张图: 需求vs产能 / 人员敏感性曲线 / 资源利用率 / 情景欠产对比
中文字体: Windows 用 Microsoft YaHei; 其他平台按需改 rcParams
"""
import sys, io, json, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

def main(json_path, outdir):
    with open(json_path, encoding="utf-8") as f:
        D = json.load(f)
    os.makedirs(outdir, exist_ok=True)
    DAYS, DEMAND, LC, BC, RES = D["days"], D["demand"], D["line_cap"], D["bench_cap"], D["results"]
    MN = [f"{i+1}月" for i in range(12)]
    dem_month = [sum(DEMAND[p][m] for p in DEMAND) for m in range(12)]
    cap_month = [sum(LC[l][m] for l in LC) for m in range(12)]

    # 图1: 需求 vs 产能
    fig, ax = plt.subplots(figsize=(10, 4.8)); x = np.arange(12)
    ax.bar(x - 0.2, dem_month, 0.4, label="月度订单需求", color="#C00000", alpha=0.85)
    ax.bar(x + 0.2, cap_month, 0.4, label="最大产能", color="#2E75B6", alpha=0.85)
    ax.set_xticks(x); ax.set_xticklabels(MN); ax.set_ylabel("台/月")
    ax.set_title("月度订单需求 vs 最大产能"); ax.legend(); ax.grid(axis="y", alpha=0.3)
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "chart1_demand_vs_capacity.png"), dpi=130); plt.close(fig)

    # 图2: 人员敏感性（自动识别纯人员情景: label 形如 "NN人"）
    sens = sorted([r for r in RES if r["label"].endswith("人") and r["label"][:-1].isdigit()],
                  key=lambda r: r["workers"])
    if sens:
        fig, ax = plt.subplots(figsize=(9, 5))
        ax.plot([r["workers"] for r in sens], [r["fulfillment"] for r in sens],
                "o-", color="#C00000", lw=2.5, ms=8)
        for r in sens:
            ax.annotate(f"{r['fulfillment']}%", (r["workers"], r["fulfillment"]),
                        textcoords="offset points", xytext=(0, 12), ha="center", fontsize=10, fontweight="bold")
        ax.set_xlabel("可用人数"); ax.set_ylabel("年订单交付率 (%)")
        ax.set_title("人员变动对排产交付率的影响（MILP）"); ax.grid(alpha=0.3)
        fig.tight_layout(); fig.savefig(os.path.join(outdir, "chart2_workforce_sensitivity.png"), dpi=130); plt.close(fig)

    # 图3: 基准情景资源利用率（取人员最多的人员情景作基准）
    base = max((r for r in sens), key=lambda r: r["workers"], default=RES[0])
    fig, ax = plt.subplots(figsize=(10, 5)); wd = 0.8 / (len(LC) + len(BC))
    series = [(l, base["line_use"][l], LC[l]) for l in LC] + \
             [(b, base["bench_use"][b], BC[b]) for b in BC if b in base.get("bench_use", {})]
    colors = ["#2E75B6", "#70AD47", "#C00000", "#ED7D31", "#7030A0"]
    for i, (name, use, cap) in enumerate(series):
        ax.bar(x + (i - (len(series) - 1) / 2) * wd,
               [100 * use[m] / cap[m] for m in range(12)], wd, label=name,
               color=colors[i % len(colors)], alpha=0.85)
    ax.axhline(100, color="gray", ls="--", lw=1)
    ax.set_xticks(x); ax.set_xticklabels(MN); ax.set_ylabel("资源利用率 (%)"); ax.set_ylim(0, 118)
    ax.set_title(f"基准情景({base['label']}) 各资源月度利用率"); ax.legend(ncol=len(series)); ax.grid(axis="y", alpha=0.3)
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "chart3_resource_utilization.png"), dpi=130); plt.close(fig)

    # 图4: 情景欠产堆叠对比
    labels = [r["label"] for r in RES]
    prods = list(DEMAND.keys())
    pcolors = ["#C00000", "#ED7D31", "#FFC000", "#70AD47", "#2E75B6", "#7030A0"]
    fig, ax = plt.subplots(figsize=(max(8, 1.6 * len(labels)), 5.2))
    xx = np.arange(len(labels)); bottom = np.zeros(len(labels))
    for i, p in enumerate(prods):
        vals = [r["backlog"].get(p, 0) for r in RES]
        ax.bar(xx, vals, 0.55, bottom=bottom, label=f"{p}欠产", color=pcolors[i % len(pcolors)], alpha=0.88)
        bottom += np.array(vals, dtype=float)
    for i, r in enumerate(RES):
        ax.text(i, bottom[i] + max(bottom) * 0.01, f"{r['fulfillment']}%", ha="center", fontsize=9, fontweight="bold")
    ax.set_xticks(xx); ax.set_xticklabels(labels, fontsize=9, rotation=15)
    ax.set_ylabel("年欠产量"); ax.set_title("情景对比（欠产越低越好）")
    ax.legend(ncol=min(6, len(prods)), fontsize=9); ax.grid(axis="y", alpha=0.3)
    fig.tight_layout(); fig.savefig(os.path.join(outdir, "chart4_scenario_comparison.png"), dpi=130); plt.close(fig)
    print(f"图表已输出到 {outdir}")

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
