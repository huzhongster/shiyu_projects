#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
时间模式分析脚本 (Time Pattern Analysis)
=============================================
从时间维度对故障数据进行深度分析，包括：
  - 按日期统计 + 7日移动平均线
  - 按小时分布（识别班次交接高峰）
  - 工作日 vs 周末对比
  - 按周趋势（数据跨度 >7天时启用）
  - 简单线性趋势预测（未来3天）

用法:
    python time_pattern.py --input "./data/故障信息.xlsx" --output "./data/时间模式分析.md"
"""

import argparse
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


# ============================================================================
# 数据加载
# ============================================================================

def load_data(filepath: str) -> list[dict]:
    """从 Excel 文件加载故障数据。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(min_row=2, values_only=True))
    data = []
    for row in rows:
        station = str(row[0]).strip() if row[0] else ""
        alarm_info = str(row[1]).strip() if row[1] else ""
        plc_location = str(row[2]).strip() if row[2] else ""
        start_time = row[3] if isinstance(row[3], datetime) else None
        end_time = row[4] if isinstance(row[4], datetime) else None

        if not station and not alarm_info:
            continue

        duration_minutes = None
        if start_time and end_time:
            duration_minutes = round((end_time - start_time).total_seconds() / 60, 1)

        data.append({
            "station": station,
            "alarm_info": alarm_info,
            "plc_location": plc_location,
            "start_time": start_time,
            "end_time": end_time,
            "duration_minutes": duration_minutes,
        })
    wb.close()
    return data


# ============================================================================
# 分析函数
# ============================================================================

def bar_chart(value: int, max_value: int, width: int = 30) -> str:
    """生成文本柱状图。"""
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


def analyze_daily(data: list[dict]) -> list[tuple]:
    """按日期统计故障次数。"""
    counter = Counter()
    for d in data:
        if d["start_time"]:
            counter[d["start_time"].strftime("%Y-%m-%d")] += 1
    return sorted(counter.items())


def moving_average(daily: list[tuple], window: int = 7) -> list[tuple]:
    """计算移动平均线。"""
    if len(daily) < window:
        return []
    result = []
    for i in range(len(daily) - window + 1):
        avg = sum(daily[j][1] for j in range(i, i + window)) / window
        date_label = daily[i + window - 1][0]
        result.append((date_label, round(avg, 1)))
    return result


def analyze_hourly(data: list[dict]) -> list[tuple]:
    """按小时统计故障分布。"""
    counter = Counter()
    for d in data:
        if d["start_time"]:
            counter[d["start_time"].hour] += 1
    return sorted(counter.items())


def analyze_weekday_vs_weekend(data: list[dict]) -> dict:
    """工作日 vs 周末故障对比。"""
    weekday_count = 0
    weekend_count = 0
    weekday_days = set()
    weekend_days = set()

    for d in data:
        if d["start_time"]:
            day = d["start_time"].date()
            if day.weekday() < 5:  # 周一至周五
                weekday_count += 1
                weekday_days.add(day)
            else:
                weekend_count += 1
                weekend_days.add(day)

    weekday_avg = round(weekday_count / len(weekday_days), 1) if weekday_days else 0
    weekend_avg = round(weekend_count / len(weekend_days), 1) if weekend_days else 0

    return {
        "weekday_count": weekday_count,
        "weekend_count": weekend_count,
        "weekday_days": len(weekday_days),
        "weekend_days": len(weekend_days),
        "weekday_avg": weekday_avg,
        "weekend_avg": weekend_avg,
    }


def analyze_weekly_trend(data: list[dict]) -> list[tuple]:
    """按周统计故障趋势。"""
    counter = Counter()
    for d in data:
        if d["start_time"]:
            # ISO 周
            iso = d["start_time"].isocalendar()
            week_label = f"{iso[0]}W{iso[1]:02d}"
            counter[week_label] += 1
    return sorted(counter.items())


def linear_trend_forecast(daily: list[tuple], forecast_days: int = 3) -> list[tuple]:
    """
    简单线性趋势预测。
    y = a * x + b, 预测未来 forecast_days 天
    """
    if len(daily) < 3:
        return []

    n = len(daily)
    x_mean = (n - 1) / 2
    y_mean = sum(c for _, c in daily) / n

    numerator = sum((i - x_mean) * (daily[i][1] - y_mean) for i in range(n))
    denominator = sum((i - x_mean) ** 2 for i in range(n))

    if denominator == 0:
        return []

    slope = numerator / denominator
    intercept = y_mean - slope * x_mean

    forecast = []
    last_date = datetime.strptime(daily[-1][0], "%Y-%m-%d")
    for i in range(1, forecast_days + 1):
        pred_date = last_date + timedelta(days=i)
        pred_value = max(0, round(slope * (n - 1 + i) + intercept, 1))
        forecast.append((pred_date.strftime("%Y-%m-%d"), pred_value))

    return forecast


def analyze_shift_pattern(hourly: list[tuple]) -> dict:
    """识别班次模式（常见班次: 早班6-14, 中班14-22, 夜班22-6）。"""
    shifts = {"早班 (06:00-14:00)": 0, "中班 (14:00-22:00)": 0, "夜班 (22:00-06:00)": 0}
    for hour, count in hourly:
        if 6 <= hour < 14:
            shifts["早班 (06:00-14:00)"] += count
        elif 14 <= hour < 22:
            shifts["中班 (14:00-22:00)"] += count
        else:
            shifts["夜班 (22:00-06:00)"] += count
    return shifts


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(data: list[dict], input_path: str) -> str:
    """生成时间模式分析报告。"""
    lines = []
    L = lines.append

    L("# ⏰ 时间模式分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L("")
    L("---")
    L("")

    # 检查数据时间跨度
    valid = [d for d in data if d["start_time"]]
    if not valid:
        L("## ❌ 错误：数据中无开始时间，无法进行时间分析。")
        return "\n".join(lines)

    date_start = min(d["start_time"] for d in valid)
    date_end = max(d["start_time"] for d in valid)
    days_span = (date_end - date_start).days + 1

    L(f"**数据时间跨度**：{date_start.strftime('%Y-%m-%d')} ~ {date_end.strftime('%Y-%m-%d')}，共 {days_span} 天。")
    L("")

    # 1. 按日期统计
    L("## 1. 按日期故障趋势")
    L("")
    daily = analyze_daily(data)
    if daily:
        max_daily = max(c for _, c in daily)
        L("| 日期 | 故障次数 | 趋势图 |")
        L("|------|----------|--------|")
        for date_str, count in daily:
            bar = bar_chart(count, max_daily, 25)
            L(f"| {date_str} | **{count}** | `{bar}` |")
        L("")

        # 移动平均线
        if days_span >= 3:
            ma = moving_average(daily, window=min(7, len(daily)))
            if ma:
                L("### 📈 移动平均线（7日窗口）")
                L("")
                L("| 日期 | 7日均值 | 趋势图 |")
                L("|------|---------|--------|")
                max_ma = max(c for _, c in ma)
                for date_str, avg in ma:
                    bar = bar_chart(int(avg), int(max_ma), 25)
                    L(f"| {date_str} | **{avg}** | `{bar}` |")
                L("")

        # 趋势预测
        if days_span >= 3:
            forecast = linear_trend_forecast(daily, forecast_days=3)
            if forecast:
                L("### 🔮 线性趋势预测（未来3天）")
                L("")
                L("| 预测日期 | 预测故障数 |")
                L("|----------|-----------|")
                for date_str, pred in forecast:
                    L(f"| {date_str} | **{pred:.0f}** |")
                L("")
                L("> ⚠️ 预测仅供参考，基于简单线性回归，未考虑季节性等因素。")
                L("")
    else:
        L("_无日期数据。_")
    L("")

    L("---")
    L("")

    # 2. 按小时分布
    L("## 2. 按小时故障分布")
    L("")
    hourly = analyze_hourly(data)
    if hourly:
        max_hourly = max(c for _, c in hourly)
        L("| 时段 | 故障次数 | 分布图 |")
        L("|------|----------|--------|")
        for hour, count in hourly:
            bar = bar_chart(count, max_hourly, 25)
            L(f"| {hour:02d}:00-{hour:02d}:59 | **{count}** | `{bar}` |")
        L("")

        # 高峰时段
        peak_hours = sorted(hourly, key=lambda x: x[1], reverse=True)[:3]
        L(f"> 🔴 **故障高峰时段**：{', '.join(f'{h:02d}:00 ({c}次)' for h, c in peak_hours)}")
        L("")

        # 班次分析
        shifts = analyze_shift_pattern(hourly)
        L("### 🏭 班次故障分布")
        L("")
        total_shift = sum(shifts.values())
        L("| 班次 | 故障次数 | 占比 |")
        L("|------|----------|------|")
        for shift_name, count in shifts.items():
            pct = round(count / total_shift * 100, 1) if total_shift > 0 else 0
            L(f"| {shift_name} | **{count}** | {pct}% |")
        L("")
    L("")

    # 3. 工作日 vs 周末
    if days_span >= 7:
        L("---")
        L("")
        L("## 3. 工作日 vs 周末对比")
        L("")
        wvsw = analyze_weekday_vs_weekend(data)
        L("| 指标 | 工作日 | 周末 |")
        L("|------|--------|------|")
        L(f"| 总故障次数 | **{wvsw['weekday_count']}** | **{wvsw['weekend_count']}** |")
        L(f"| 统计天数 | {wvsw['weekday_days']} 天 | {wvsw['weekend_days']} 天 |")
        L(f"| 日均故障 | **{wvsw['weekday_avg']}** 次/天 | **{wvsw['weekend_avg']}** 次/天 |")
        L("")
        if wvsw["weekend_days"] > 0 and wvsw["weekday_days"] > 0:
            ratio = round(wvsw["weekday_avg"] / wvsw["weekend_avg"], 1) if wvsw["weekend_avg"] > 0 else 0
            L(f"> 工作日日均故障是周末的 **{ratio}** 倍。")
        L("")

    # 4. 按周趋势
    if days_span >= 7:
        L("---")
        L("")
        L("## 4. 按周故障趋势")
        L("")
        weekly = analyze_weekly_trend(data)
        if weekly:
            max_weekly = max(c for _, c in weekly)
            L("| 周次 | 故障次数 | 趋势图 |")
            L("|------|----------|--------|")
            for week, count in weekly:
                bar = bar_chart(count, max_weekly, 25)
                L(f"| {week} | **{count}** | `{bar}` |")
            L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill (time_pattern) 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="时间模式分析 — 从时间维度分析故障趋势、周期和预测",
    )
    parser.add_argument("--input", "-i", required=True, help="输入的 Excel 故障数据文件路径 (.xlsx)")
    parser.add_argument("--output", "-o", default=None, help="输出的 Markdown 报告路径")
    args = parser.parse_args()

    input_path = Path(args.input).resolve()
    if not input_path.exists():
        print(f"❌ 错误: 输入文件不存在: {input_path}")
        sys.exit(1)

    if args.output:
        output_path = Path(args.output).resolve()
    else:
        output_path = input_path.parent / f"{input_path.stem}_时间模式分析.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))

    valid = [d for d in data if d["start_time"]]
    if not valid:
        print("❌ 错误: 数据中无开始时间，无法进行时间分析。")
        sys.exit(1)

    date_start = min(d["start_time"] for d in valid)
    date_end = max(d["start_time"] for d in valid)
    days_span = (date_end - date_start).days + 1
    print(f"   ✓ 加载 {len(data)} 条记录, 时间跨度 {days_span} 天")

    if days_span < 1:
        print("⚠️ 时间跨度不足1天，仅进行按小时分析。")

    print("🔍 正在执行时间模式分析...")
    report = generate_report(data, str(input_path))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
