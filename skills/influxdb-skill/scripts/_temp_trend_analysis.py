#!/usr/bin/env python3
"""温度分钟级趋势分析脚本"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
from datetime import datetime

# 使用中文字体
font_path = '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc'
fm.fontManager.addfont(font_path)
prop = fm.FontProperties(fname=font_path)
plt.rcParams['font.family'] = prop.get_name()
plt.rcParams['axes.unicode_minus'] = False

# 读取 CSV
csv_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'temp_minute_trend.csv')
df = pd.read_csv(csv_path)

# 解析时间
df['_time'] = pd.to_datetime(df['_time'])
df = df.sort_values('_time').reset_index(drop=True)
df['temp'] = df['_value']

print("=" * 60)
print("📊 温度分钟级趋势分析报告")
print("=" * 60)
print(f"\n数据来源: mqtt_data / temperature / sensor_001")
print(f"设备: sensor_001 | MQTT主题: iot/sensors/temperature")
print(f"时间范围: {df['_time'].min()} ~ {df['_time'].max()}")
print(f"数据点数: {len(df)} 条 (分钟级均值聚合)")
print(f"采样间隔: 约2秒原始 → 1分钟窗口均值")

# 基本统计
print(f"\n{'─' * 50}")
print("📈 基本统计指标")
print(f"{'─' * 50}")
print(f"  均值 (Mean):    {df['temp'].mean():.2f} °C")
print(f"  中位数 (Median): {df['temp'].median():.2f} °C")
print(f"  标准差 (Std):    {df['temp'].std():.2f} °C")
print(f"  最小值 (Min):    {df['temp'].min():.2f} °C  (时间: {df.loc[df['temp'].idxmin(), '_time']})")
print(f"  最大值 (Max):    {df['temp'].max():.2f} °C  (时间: {df.loc[df['temp'].idxmax(), '_time']})")
print(f"  极差 (Range):    {df['temp'].max() - df['temp'].min():.2f} °C")
print(f"  变异系数 (CV):   {df['temp'].std() / df['temp'].mean() * 100:.2f}%")

# 分位数
print(f"\n  25%分位: {df['temp'].quantile(0.25):.2f} °C")
print(f"  50%分位: {df['temp'].quantile(0.50):.2f} °C")
print(f"  75%分位: {df['temp'].quantile(0.75):.2f} °C")
print(f"  90%分位: {df['temp'].quantile(0.90):.2f} °C")

# 趋势分析
print(f"\n{'─' * 50}")
print("📉 趋势分析")
print(f"{'─' * 50}")

# 线性回归
x = np.arange(len(df))
y = df['temp'].values
slope, intercept = np.polyfit(x, y, 1)
trend_line = slope * x + intercept
print(f"  线性趋势斜率: {slope:.4f} °C/分钟")
print(f"  趋势方向: {'📈 上升' if slope > 0.01 else '📉 下降' if slope < -0.01 else '➡️ 平稳'}")
print(f"  起始拟合值: {trend_line[0]:.2f} °C")
print(f"  结束拟合值: {trend_line[-1]:.2f} °C")
print(f"  整体变化量: {trend_line[-1] - trend_line[0]:.2f} °C")

# 分段统计（每15分钟一段）
print(f"\n{'─' * 50}")
print("⏱️ 分段温度变化 (每15分钟)")
print(f"{'─' * 50}")
df['segment'] = (df.index // 15).astype(str)
for seg, grp in df.groupby('segment'):
    seg_start = grp['_time'].min().strftime('%H:%M')
    seg_end = grp['_time'].max().strftime('%H:%M')
    print(f"  {seg_start}-{seg_end}: 均值={grp['temp'].mean():.2f}°C, "
          f"最低={grp['temp'].min():.2f}°C, 最高={grp['temp'].max():.2f}°C, "
          f"波动={grp['temp'].std():.2f}°C")

# 异常检测 (Z-Score)
print(f"\n{'─' * 50}")
print("⚠️ 异常值检测 (Z-Score > 2)")
print(f"{'─' * 50}")
z_scores = np.abs((df['temp'] - df['temp'].mean()) / df['temp'].std())
anomalies = df[z_scores > 2]
if len(anomalies) > 0:
    for _, row in anomalies.iterrows():
        print(f"  ⚠️ {row['_time'].strftime('%H:%M')} : {row['temp']:.2f}°C (Z-Score={z_scores[row.name]:.2f})")
else:
    print("  ✅ 未检测到显著异常值")

# 波动性分析
print(f"\n{'─' * 50}")
print("🌊 波动性分析")
print(f"{'─' * 50}")
df['diff'] = df['temp'].diff().abs()
print(f"  分钟间平均变化: {df['diff'].mean():.2f} °C")
print(f"  分钟间最大跳变: {df['diff'].max():.2f} °C (发生在 {df.loc[df['diff'].idxmax(), '_time'].strftime('%H:%M')})")
print(f"  波动标准差: {df['temp'].std():.2f} °C")

# 生成图表
fig, axes = plt.subplots(3, 1, figsize=(14, 12))
fig.suptitle('温度分钟级趋势分析 — sensor_001 (2026-07-10)', fontsize=16, fontweight='bold')

# 图1: 温度趋势 + 移动平均 + 趋势线
ax1 = axes[0]
ax1.plot(df['_time'], df['temp'], 'o-', color='#2196F3', markersize=3, linewidth=1, alpha=0.7, label='分钟均值')
ax1.plot(df['_time'], df['temp'].rolling(5, center=True).mean(), '-', color='#FF5722', linewidth=2, label='5分钟移动平均')
ax1.plot(df['_time'], trend_line, '--', color='#4CAF50', linewidth=1.5, label=f'线性趋势 (斜率={slope:.4f}°C/min)')
ax1.fill_between(df['_time'], df['temp'].rolling(5, center=True).mean() - df['temp'].rolling(5, center=True).std(),
                 df['temp'].rolling(5, center=True).mean() + df['temp'].rolling(5, center=True).std(),
                 alpha=0.15, color='#FF5722', label='±1σ 波动带')
ax1.axhline(y=df['temp'].mean(), color='gray', linestyle=':', alpha=0.7, label=f'均值 {df["temp"].mean():.1f}°C')
ax1.set_ylabel('温度 (°C)')
ax1.set_title('温度趋势 (分钟级)')
ax1.legend(loc='upper left', fontsize=8)
ax1.grid(True, alpha=0.3)
ax1.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
ax1.xaxis.set_major_locator(mdates.MinuteLocator(interval=10))

# 图2: 分钟间变化量
ax2 = axes[1]
colors = ['#F44336' if v > df['diff'].mean() + df['diff'].std() else '#4CAF50' for v in df['diff'].fillna(0)]
ax2.bar(df['_time'], df['diff'].fillna(0), color=colors, width=0.0004, alpha=0.8)
ax2.axhline(y=df['diff'].mean(), color='orange', linestyle='--', linewidth=1, label=f'平均变化 {df["diff"].mean():.2f}°C')
ax2.axhline(y=df['diff'].mean() + df['diff'].std(), color='red', linestyle=':', linewidth=1, label=f'+1σ 阈值 {df["diff"].mean()+df["diff"].std():.2f}°C')
ax2.set_ylabel('温度变化 (°C)')
ax2.set_title('分钟间温度变化量')
ax2.legend(loc='upper right', fontsize=8)
ax2.grid(True, alpha=0.3)
ax2.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
ax2.xaxis.set_major_locator(mdates.MinuteLocator(interval=10))

# 图3: 温度分布直方图
ax3 = axes[2]
n, bins, patches = ax3.hist(df['temp'], bins=20, color='#2196F3', alpha=0.7, edgecolor='white')
ax3.axvline(x=df['temp'].mean(), color='red', linestyle='--', linewidth=2, label=f'均值 {df["temp"].mean():.1f}°C')
ax3.axvline(x=df['temp'].median(), color='orange', linestyle='--', linewidth=2, label=f'中位数 {df["temp"].median():.1f}°C')
ax3.set_xlabel('温度 (°C)')
ax3.set_ylabel('频次')
ax3.set_title('温度分布直方图')
ax3.legend(loc='upper right', fontsize=8)
ax3.grid(True, alpha=0.3, axis='y')

plt.tight_layout()
chart_path = os.path.join(os.path.dirname(__file__), '..', 'data', 'temp_minute_trend_chart.png')
plt.savefig(chart_path, dpi=150, bbox_inches='tight')
print(f"\n✅ 图表已保存: {chart_path}")
plt.close()

print(f"\n{'=' * 60}")
print("分析完成")
print(f"{'=' * 60}")
