#!/usr/bin/env python3
"""温度分钟级趋势深度分析脚本"""
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from datetime import datetime
import json

# 读取分钟级聚合数据
import os
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
df = pd.read_csv(os.path.join(BASE, 'data', 'temp_minute_trend.csv'))
df['_time'] = pd.to_datetime(df['_time'])
df = df.sort_values('_time')
df = df.rename(columns={'_value': 'temp_mean'})

temps = df['temp_mean'].values
times = df['_time'].values

# ========== 基础统计 ==========
stats = {
    '数据点数': len(df),
    '时间范围': f"{df['_time'].min()} ~ {df['_time'].max()}",
    '设备ID': df['device_id'].iloc[0],
    'MQTT主题': df['mqtt_topic'].iloc[0],
    '均值(°C)': round(float(np.mean(temps)), 2),
    '中位数(°C)': round(float(np.median(temps)), 2),
    '标准差(°C)': round(float(np.std(temps)), 2),
    '最小值(°C)': round(float(np.min(temps)), 2),
    '最大值(°C)': round(float(np.max(temps)), 2),
    '极差(°C)': round(float(np.max(temps) - np.min(temps)), 2),
    '变异系数(%)': round(float(np.std(temps) / np.mean(temps) * 100), 2),
    'Q1(°C)': round(float(np.percentile(temps, 25)), 2),
    'Q3(°C)': round(float(np.percentile(temps, 75)), 2),
    'IQR(°C)': round(float(np.percentile(temps, 75) - np.percentile(temps, 25)), 2),
}

# ========== 趋势检测 ==========
# 简单线性回归
x = np.arange(len(temps))
slope, intercept = np.polyfit(x, temps, 1)
trend_line = slope * x + intercept
trend_direction = "上升" if slope > 0.001 else ("下降" if slope < -0.001 else "平稳")
trend_rate = round(float(slope * len(temps)), 2)  # 全程变化量

stats['趋势方向'] = trend_direction
stats['全程趋势变化(°C)'] = trend_rate

# 分段统计（每20分钟一段）
segment_size = 20
segments = []
for i in range(0, len(df), segment_size):
    seg = temps[i:i+segment_size]
    if len(seg) >= 5:
        segments.append({
            '起始时间': str(times[i]),
            '结束时间': str(times[min(i+segment_size-1, len(times)-1)]),
            '均值': round(float(np.mean(seg)), 2),
            '标准差': round(float(np.std(seg)), 2),
            '最小值': round(float(np.min(seg)), 2),
            '最大值': round(float(np.max(seg)), 2),
        })

# ========== 异常检测 (Z-Score) ==========
z_scores = np.abs((temps - np.mean(temps)) / np.std(temps))
anomalies = df[z_scores > 2].copy()
anomaly_points = []
for _, row in anomalies.iterrows():
    anomaly_points.append({
        '时间': str(row['_time']),
        '温度(°C)': round(float(row['temp_mean']), 2),
        'Z-Score': round(float(z_scores[df.index.get_loc(row.name)]), 2)
    })

# ========== 波动分析 ==========
# 逐分钟变化
minute_diff = np.diff(temps)
stats['最大分钟升幅(°C)'] = round(float(np.max(minute_diff)), 2)
stats['最大分钟降幅(°C)'] = round(float(np.min(minute_diff)), 2)
stats['平均分钟波动(°C)'] = round(float(np.mean(np.abs(minute_diff))), 2)

# ========== 可视化 ==========
fig, axes = plt.subplots(3, 2, figsize=(16, 14))
fig.suptitle('温度分钟级趋势深度分析 — sensor_001', fontsize=16, fontweight='bold')

# 图1: 分钟均值趋势 + 趋势线
ax1 = axes[0, 0]
ax1.plot(times, temps, 'b-', linewidth=1.2, alpha=0.8, label='分钟均值')
ax1.plot(times, trend_line, 'r--', linewidth=1.5, label=f'趋势线 ({trend_direction})')
ax1.fill_between(times, np.mean(temps) - np.std(temps), np.mean(temps) + np.std(temps),
                 alpha=0.15, color='blue', label='±1σ 区间')
ax1.axhline(y=np.mean(temps), color='gray', linestyle=':', alpha=0.7, label=f'均值 {stats["均值(°C)"]}°C')
ax1.set_ylabel('温度 (°C)')
ax1.set_title('分钟均值温度趋势')
ax1.legend(loc='upper right', fontsize=8)
ax1.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
ax1.grid(True, alpha=0.3)

# 图2: Z-Score 异常检测
ax2 = axes[0, 1]
colors = ['red' if z > 2 else 'green' if z > 1.5 else 'steelblue' for z in z_scores]
ax2.bar(range(len(z_scores)), z_scores, color=colors, alpha=0.7, width=1.0)
ax2.axhline(y=2, color='red', linestyle='--', linewidth=1.5, label='异常阈值 (Z=2)')
ax2.axhline(y=1.5, color='orange', linestyle='--', linewidth=1, label='关注阈值 (Z=1.5)')
ax2.set_xlabel('分钟序号')
ax2.set_ylabel('Z-Score')
ax2.set_title(f'Z-Score 异常检测 (异常点: {len(anomaly_points)}个)')
ax2.legend(fontsize=8)
ax2.grid(True, alpha=0.3)

# 图3: 分布直方图
ax3 = axes[1, 0]
ax3.hist(temps, bins=20, color='steelblue', edgecolor='white', alpha=0.8)
ax3.axvline(x=np.mean(temps), color='red', linestyle='--', linewidth=2, label=f'均值 {stats["均值(°C)"]}°C')
ax3.axvline(x=np.median(temps), color='orange', linestyle='--', linewidth=2, label=f'中位数 {stats["中位数(°C)"]}°C')
ax3.set_xlabel('温度 (°C)')
ax3.set_ylabel('频次')
ax3.set_title('温度分布直方图')
ax3.legend(fontsize=8)
ax3.grid(True, alpha=0.3, axis='y')

# 图4: 箱线图
ax4 = axes[1, 1]
bp = ax4.boxplot(temps, vert=True, patch_artist=True, widths=0.4)
bp['boxes'][0].set_facecolor('steelblue')
bp['boxes'][0].set_alpha(0.7)
ax4.set_ylabel('温度 (°C)')
ax4.set_title(f'温度箱线图 (IQR={stats["IQR(°C)"]}°C)')
ax4.set_xticklabels(['sensor_001'])
ax4.grid(True, alpha=0.3, axis='y')

# 图5: 分钟间波动
ax5 = axes[2, 0]
ax5.bar(range(len(minute_diff)), minute_diff, 
        color=['red' if d < 0 else 'green' for d in minute_diff], 
        alpha=0.6, width=1.0)
ax5.axhline(y=0, color='black', linewidth=0.5)
ax5.axhline(y=np.mean(minute_diff), color='blue', linestyle='--', alpha=0.5)
ax5.set_xlabel('分钟序号')
ax5.set_ylabel('温度变化 (°C)')
ax5.set_title(f'逐分钟温度波动 (平均|Δ|={stats["平均分钟波动(°C)"]}°C)')
ax5.grid(True, alpha=0.3)

# 图6: 分段统计
ax6 = axes[2, 1]
seg_labels = [f"{s['起始时间'][11:16]}" for s in segments]
seg_means = [s['均值'] for s in segments]
seg_stds = [s['标准差'] for s in segments]
x_seg = range(len(segments))
ax6.bar(x_seg, seg_means, yerr=seg_stds, color='steelblue', alpha=0.7, 
        capsize=4, ecolor='red', error_kw={'linewidth': 1.5})
ax6.axhline(y=np.mean(temps), color='red', linestyle='--', alpha=0.7, label=f'全局均值 {stats["均值(°C)"]}°C')
ax6.set_xticks(x_seg)
ax6.set_xticklabels(seg_labels, rotation=45, ha='right', fontsize=7)
ax6.set_ylabel('温度 (°C)')
ax6.set_title('分段均值 ± 标准差 (每20分钟)')
ax6.legend(fontsize=8)
ax6.grid(True, alpha=0.3, axis='y')

plt.tight_layout()
plt.savefig(os.path.join(BASE, 'data', 'temp_minute_trend_chart.png'), dpi=150, bbox_inches='tight')
plt.close()

# ========== 输出结果 ==========
result = {
    '基础统计': stats,
    '分段统计': segments,
    '异常点': anomaly_points,
    '图表路径': 'skills/influxdb-skill/data/temp_minute_trend_chart.png'
}

print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
