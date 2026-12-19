#!/usr/bin/env python3
"""从 mqtt_data bucket 查询温度分钟级趋势并导出 CSV + 生成分析图表和 PDF 报告。"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from influx_client import get_client, INFLUXDB_ORG

import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import numpy as np

# 设置中文字体
font_path = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
fm.fontManager.addfont(font_path)
plt.rcParams['font.family'] = 'Noto Sans CJK SC'
plt.rcParams['axes.unicode_minus'] = False

# ── 1. 查询分钟级温度数据 ──────────────────────────────────
flux = '''
from(bucket: "mqtt_data")
  |> range(start: 2026-07-10T07:00:00Z, stop: 2026-07-10T10:00:00Z)
  |> filter(fn: (r) => r._measurement == "temperature" and r._field == "temperature")
  |> aggregateWindow(every: 1m, fn: mean, createEmpty: false)
  |> yield(name: "mean")
'''

with get_client() as client:
    query_api = client.query_api()
    records = []
    for table in query_api.query(flux, org=INFLUXDB_ORG):
        for rec in table.records:
            records.append({
                "time": rec.get_time(),
                "temperature": rec.get_value()
            })

if not records:
    print("❌ 无数据")
    sys.exit(1)

df = pd.DataFrame(records)
df["time"] = pd.to_datetime(df["time"])
df = df.sort_values("time").reset_index(drop=True)

# 导出 CSV
csv_path = os.path.join(os.path.dirname(__file__), "..", "data", "temperature_minutely.csv")
df.to_csv(csv_path, index=False)
print(f"✅ 已导出 {len(df)} 条记录到 {csv_path}")

# ── 2. 统计摘要 ────────────────────────────────────────────
stats = {
    "数据点数": len(df),
    "时间范围": f"{df['time'].min()} ~ {df['time'].max()}",
    "平均温度": round(df["temperature"].mean(), 2),
    "最高温度": round(df["temperature"].max(), 2),
    "最低温度": round(df["temperature"].min(), 2),
    "标准差": round(df["temperature"].std(), 2),
    "中位数": round(df["temperature"].median(), 2),
    "P95": round(df["temperature"].quantile(0.95), 2),
    "P5": round(df["temperature"].quantile(0.05), 2),
}

# ── 3. 生成趋势图 ──────────────────────────────────────────
fig, axes = plt.subplots(2, 2, figsize=(14, 10))
fig.suptitle("mqtt_data Bucket 温度分钟级趋势分析", fontsize=16, fontweight="bold")

# 3a. 时序趋势
ax1 = axes[0, 0]
ax1.plot(df["time"], df["temperature"], color="#2196F3", linewidth=1.2, alpha=0.9)
ax1.axhline(y=stats["平均温度"], color="red", linestyle="--", linewidth=1, label=f'均值={stats["平均温度"]}°C')
ax1.fill_between(df["time"], df["temperature"], stats["平均温度"],
                 where=(df["temperature"] >= stats["平均温度"]),
                 color='red', alpha=0.1)
ax1.fill_between(df["time"], df["temperature"], stats["平均温度"],
                 where=(df["temperature"] < stats["平均温度"]),
                 color='blue', alpha=0.1)
ax1.set_title("温度时序趋势（1分钟聚合）")
ax1.set_ylabel("温度 (°C)")
ax1.legend(loc="upper right")
ax1.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
ax1.grid(True, alpha=0.3)

# 3b. 分布直方图
ax2 = axes[0, 1]
ax2.hist(df["temperature"], bins=20, color="#4CAF50", edgecolor="white", alpha=0.8)
ax2.axvline(x=stats["平均温度"], color="red", linestyle="--", linewidth=1.5, label=f'均值')
ax2.axvline(x=stats["中位数"], color="orange", linestyle="--", linewidth=1.5, label=f'中位数')
ax2.set_title("温度分布直方图")
ax2.set_xlabel("温度 (°C)")
ax2.set_ylabel("频次")
ax2.legend()

# 3c. 箱线图
ax3 = axes[1, 0]
bp = ax3.boxplot([df["temperature"].values], vert=True, patch_artist=True,
                  widths=0.4)
ax3.set_xticklabels(["温度"])
bp['boxes'][0].set_facecolor('#2196F3')
bp['boxes'][0].set_alpha(0.6)
ax3.set_title("温度箱线图")
ax3.set_ylabel("温度 (°C)")
ax3.grid(True, alpha=0.3)

# 3d. 统计摘要表
ax4 = axes[1, 1]
ax4.axis("off")
table_data = [[k, str(v)] for k, v in stats.items()]
table = ax4.table(cellText=table_data, colLabels=["指标", "数值"],
                  cellLoc="center", loc="center",
                  colWidths=[0.35, 0.35])
table.auto_set_font_size(False)
table.set_fontsize(10)
table.scale(1.2, 1.6)
for key, cell in table.get_celld().items():
    if key[0] == 0:
        cell.set_facecolor("#1976D2")
        cell.set_text_props(color="white", fontweight="bold")
    elif key[0] % 2 == 0:
        cell.set_facecolor("#E3F2FD")
ax4.set_title("统计摘要", fontweight="bold")

plt.tight_layout()
chart_path = os.path.join(os.path.dirname(__file__), "..", "data", "temperature_trend_chart.png")
fig.savefig(chart_path, dpi=150, bbox_inches="tight")
plt.close()
print(f"✅ 图表已保存到 {chart_path}")

# ── 4. 生成 Markdown 报告 ──────────────────────────────────
md_path = os.path.join(os.path.dirname(__file__), "..", "data", "temperature_analysis_report.md")

md = f"""# 🌡️ mqtt_data Bucket 温度分钟级趋势分析报告

---

## 📊 数据概览

| 指标 | 数值 |
|------|------|
| 数据点数 | {stats['数据点数']} |
| 时间范围 | {stats['时间范围']} |
| 平均温度 | **{stats['平均温度']} °C** |
| 最高温度 | {stats['最高温度']} °C |
| 最低温度 | {stats['最低温度']} °C |
| 标准差 | {stats['标准差']} °C |
| 中位数 | {stats['中位数']} °C |
| P95 分位 | {stats['P95']} °C |
| P5 分位 | {stats['P5']} °C |

---

## 📈 趋势分析

![温度趋势图](temperature_trend_chart.png)

### 关键发现

1. **整体趋势**：温度在 {stats['最低温度']}°C ~ {stats['最高温度']}°C 之间波动，均值为 **{stats['平均温度']}°C**。

2. **波动特征**：标准差为 {stats['标准差']}°C，说明温度波动幅度{'较大' if stats['标准差'] > 3 else '适中' if stats['标准差'] > 1 else '较小'}。

3. **分布形态**：中位数 {stats['中位数']}°C {'高于' if stats['中位数'] > stats['平均温度'] else '低于' if stats['中位数'] < stats['平均温度'] else '等于'} 平均值，数据分布{'右偏（存在高温时段）' if stats['中位数'] < stats['平均温度'] else '左偏（存在低温时段）' if stats['中位数'] > stats['平均温度'] else '对称'}。

4. **极端值**：P5-P95 区间为 [{stats['P5']}, {stats['P95']}]°C，90% 的数据落在此范围内。

---

## 📋 数据来源

- **Bucket**: `mqtt_data`
- **Measurement**: `temperature`
- **字段**: `temperature`
- **聚合粒度**: 1 分钟均值
- **查询时间**: {pd.Timestamp.now().strftime('%Y-%m-%d %H:%M:%S')}

---

> 本报告由草莓AI工业智能体自动生成 🍓
"""

with open(md_path, "w", encoding="utf-8") as f:
    f.write(md)
print(f"✅ Markdown 报告已保存到 {md_path}")

# 输出 JSON 供后续使用
result = {
    "csv": csv_path,
    "chart": chart_path,
    "md": md_path,
    "stats": stats
}
print(json.dumps(result, ensure_ascii=False, default=str))
