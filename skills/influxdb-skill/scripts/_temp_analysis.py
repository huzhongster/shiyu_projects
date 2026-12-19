#!/usr/bin/env python3
"""mqtt_data bucket 温度分钟级趋势分析"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from influx_client import get_client, INFLUXDB_ORG

BUCKET = "mqtt_data"
MEASUREMENT = "temperature"
FIELD = "temperature"

# 1. 分钟级聚合：均值、最大值、最小值
flux_agg = f'''
from(bucket: "{BUCKET}")
  |> range(start: -30d)
  |> filter(fn: (r) => r._measurement == "{MEASUREMENT}" and r._field == "{FIELD}")
  |> aggregateWindow(every: 1m, fn: mean, createEmpty: false)
  |> yield(name: "mean")

from(bucket: "{BUCKET}")
  |> range(start: -30d)
  |> filter(fn: (r) => r._measurement == "{MEASUREMENT}" and r._field == "{FIELD}")
  |> aggregateWindow(every: 1m, fn: max, createEmpty: false)
  |> yield(name: "max")

from(bucket: "{BUCKET}")
  |> range(start: -30d)
  |> filter(fn: (r) => r._measurement == "{MEASUREMENT}" and r._field == "{FIELD}")
  |> aggregateWindow(every: 1m, fn: min, createEmpty: false)
  |> yield(name: "min")
'''

with get_client() as client:
    query_api = client.query_api()
    
    print("=" * 70)
    print("📊 mqtt_data / temperature 分钟级温度趋势分析")
    print("=" * 70)
    
    # 执行聚合查询
    tables = query_api.query(flux_agg, org=INFLUXDB_ORG)
    
    records_by_minute = {}  # {minute_ts: {"mean": ..., "max": ..., "min": ...}}
    
    for table in tables:
        for rec in table.records:
            ts = rec.get_time()
            minute_key = ts.replace(second=0, microsecond=0)
            val = rec.get_value()
            result_name = rec.values.get("result", "")
            
            if minute_key not in records_by_minute:
                records_by_minute[minute_key] = {}
            records_by_minute[minute_key][result_name] = round(val, 2)
    
    # 按时间排序
    sorted_minutes = sorted(records_by_minute.items())
    
    if not sorted_minutes:
        print("⚠️ 无数据")
        sys.exit(0)
    
    # 打印摘要
    print(f"\n📅 数据范围: {sorted_minutes[0][0]} ~ {sorted_minutes[-1][0]}")
    print(f"📈 分钟窗口数: {len(sorted_minutes)}")
    
    all_means = [v.get("mean", 0) for _, v in sorted_minutes if "mean" in v]
    if all_means:
        print(f"🌡️  温度范围: {min(all_means):.2f}°C ~ {max(all_means):.2f}°C")
        print(f"📊 整体均值: {sum(all_means)/len(all_means):.2f}°C")
    
    # 详细表格
    print(f"\n{'分钟':<22} {'均值(°C)':>10} {'最大(°C)':>10} {'最小(°C)':>10} {'波动(°C)':>10}")
    print("-" * 65)
    
    for minute_ts, vals in sorted_minutes:
        mean_v = vals.get("mean", "-")
        max_v = vals.get("max", "-")
        min_v = vals.get("min", "-")
        if isinstance(max_v, (int, float)) and isinstance(min_v, (int, float)):
            spread = round(max_v - min_v, 2)
        else:
            spread = "-"
        print(f"{str(minute_ts):<22} {str(mean_v):>10} {str(max_v):>10} {str(min_v):>10} {str(spread):>10}")
    
    # 导出 CSV
    csv_path = os.path.join(os.path.dirname(__file__), "..", "data", "temperature_minute_trend.csv")
    os.makedirs(os.path.dirname(csv_path), exist_ok=True)
    with open(csv_path, "w") as f:
        f.write("minute,mean,max,min,spread\n")
        for minute_ts, vals in sorted_minutes:
            mean_v = vals.get("mean", "")
            max_v = vals.get("max", "")
            min_v = vals.get("min", "")
            spread = round(max_v - min_v, 2) if isinstance(max_v, (int, float)) and isinstance(min_v, (int, float)) else ""
            f.write(f"{minute_ts},{mean_v},{max_v},{min_v},{spread}\n")
    
    print(f"\n✅ CSV 已导出: {csv_path}")
    
    # 趋势判断
    if len(all_means) >= 2:
        first_half = all_means[:len(all_means)//2]
        second_half = all_means[len(all_means)//2:]
        avg_first = sum(first_half) / len(first_half)
        avg_second = sum(second_half) / len(second_half)
        diff = avg_second - avg_first
        print(f"\n📈 趋势分析:")
        print(f"   前半段均值: {avg_first:.2f}°C")
        print(f"   后半段均值: {avg_second:.2f}°C")
        if diff > 0.5:
            print(f"   🔺 温度呈上升趋势 (+{diff:.2f}°C)")
        elif diff < -0.5:
            print(f"   🔻 温度呈下降趋势 ({diff:.2f}°C)")
        else:
            print(f"   ➡️  温度基本稳定 ({diff:+.2f}°C)")
