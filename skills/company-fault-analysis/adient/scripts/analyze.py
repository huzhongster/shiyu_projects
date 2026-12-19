#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
故障数据分析脚本 (Fault Data Analysis Script)
==============================================
从多个维度分析工业设备故障/报警 Excel 数据，生成 Markdown 分析报告。

用法:
    python analyze.py --input "./data/故障信息.xlsx" --output "./data/故障分析报告.md"
    python analyze.py --input "./data/故障信息.xlsx"  # 输出在同目录，自动命名
    python analyze.py --input "./data/故障信息.xlsx" --all  # 运行全部专项脚本
"""

import argparse
import os
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median, stdev

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


# ============================================================================
# 数据加载
# ============================================================================

def load_data(filepath: str) -> list[dict]:
    """从 Excel 文件加载故障数据，返回字典列表。"""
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

def analyze_overview(data: list[dict]) -> dict:
    """总览概览分析。"""
    total = len(data)
    stations = set(d["station"] for d in data if d["station"])
    alarms = set(d["alarm_info"] for d in data if d["alarm_info"])
    plc_locations = set(d["plc_location"] for d in data if d["plc_location"])

    valid_times = [d for d in data if d["start_time"]]
    times = [d["start_time"] for d in valid_times]
    date_range_start = min(times) if times else None
    date_range_end = max(times) if times else None

    with_end_time = sum(1 for d in data if d["end_time"])
    without_end_time = total - with_end_time
    with_duration = sum(1 for d in data if d["duration_minutes"] is not None)

    return {
        "total_records": total,
        "unique_stations": len(stations),
        "station_list": sorted(stations),
        "unique_alarms": len(alarms),
        "unique_plc": len(plc_locations),
        "date_start": date_range_start,
        "date_end": date_range_end,
        "days_span": (date_range_end - date_range_start).days + 1 if date_range_start and date_range_end else 0,
        "with_end_time": with_end_time,
        "without_end_time": without_end_time,
        "with_duration": with_duration,
    }


def analyze_by_station(data: list[dict]) -> list[tuple]:
    """按工位维度分析。"""
    counter = Counter(d["station"] for d in data if d["station"])
    total = sum(counter.values())
    results = []
    for station, count in counter.most_common():
        pct = round(count / total * 100, 1) if total > 0 else 0
        results.append((station, count, pct))
    return results


def analyze_by_alarm(data: list[dict]) -> list[tuple]:
    """按报警类型维度分析。"""
    counter = Counter(d["alarm_info"] for d in data if d["alarm_info"])
    total = sum(counter.values())
    results = []
    for alarm, count in counter.most_common():
        pct = round(count / total * 100, 1) if total > 0 else 0
        results.append((alarm, count, pct))
    return results


def analyze_time_distribution(data: list[dict]) -> dict:
    """时间分布分析——按日期和按小时。"""
    daily = Counter()
    hourly = Counter()
    valid = [d for d in data if d["start_time"]]

    for d in valid:
        daily[d["start_time"].strftime("%Y-%m-%d")] += 1
        hourly[d["start_time"].hour] += 1

    return {
        "daily": sorted(daily.items()),
        "hourly": sorted(hourly.items()),
        "peak_hour": hourly.most_common(3) if hourly else [],
        "peak_day": daily.most_common(3) if daily else [],
    }


def analyze_duration(data: list[dict]) -> dict:
    """时长维度分析。"""
    durations = [d["duration_minutes"] for d in data if d["duration_minutes"] is not None]
    if not durations:
        return {"count": 0, "has_data": False}

    sorted_durs = sorted(durations)
    # 时长区间分布
    bins = [
        ("≤1分钟", 0, 1),
        ("1-5分钟", 1, 5),
        ("5-15分钟", 5, 15),
        ("15-30分钟", 15, 30),
        ("30-60分钟", 30, 60),
        ("1-2小时", 60, 120),
        (">2小时", 120, float("inf")),
    ]
    bin_counts = []
    for label, lo, hi in bins:
        cnt = sum(1 for d in sorted_durs if lo < d <= hi)
        bin_counts.append((label, cnt, round(cnt / len(durations) * 100, 1)))

    # Top N 最长
    long_items = []
    for d in data:
        if d["duration_minutes"] is not None:
            long_items.append((d["duration_minutes"], d["station"], d["alarm_info"],
                               d["start_time"], d["end_time"], d["plc_location"]))
    long_items.sort(key=lambda x: x[0], reverse=True)

    return {
        "has_data": True,
        "count": len(durations),
        "min": min(durations),
        "max": max(durations),
        "mean": round(mean(durations), 1),
        "median": round(median(durations), 1),
        "stdev": round(stdev(durations), 1) if len(durations) > 1 else 0,
        "bins": bin_counts,
        "top_longest": long_items[:20],
    }


def analyze_plc_location(data: list[dict]) -> list[tuple]:
    """PLC 点位维度分析。"""
    counter = Counter(d["plc_location"] for d in data if d["plc_location"])
    total = sum(counter.values())
    results = []
    for plc, count in counter.most_common(25):
        pct = round(count / total * 100, 1) if total > 0 else 0
        results.append((plc, count, pct))
    return results


def analyze_plc_station(data: list[dict]) -> list[tuple]:
    """PLC 点位与工位关联分析。"""
    pairs = defaultdict(list)
    for d in data:
        if d["plc_location"] and d["station"]:
            pairs[d["plc_location"]].append(d["station"])

    results = []
    for plc, stations in pairs.items():
        station_counter = Counter(stations)
        main_station = station_counter.most_common(1)[0][0]
        results.append((plc, len(stations), main_station, station_counter.most_common(3)))

    results.sort(key=lambda x: x[1], reverse=True)
    return results[:15]


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(
    data: list[dict],
    input_path: str,
    overview: dict,
    station_stats: list,
    alarm_stats: list,
    time_dist: dict,
    duration_stats: dict,
    plc_stats: list,
    plc_station_stats: list,
) -> str:
    """生成 Markdown 格式的完整分析报告。"""

    def bar_chart(value: int, max_value: int, width: int = 30) -> str:
        """生成文本柱状图。"""
        if max_value == 0:
            return ""
        filled = int(value / max_value * width)
        return "█" * filled + "▁" * (width - filled)

    lines = []
    L = lines.append

    # === 标题 ===
    L(f"# 🔧 故障数据分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L(f"**分析工具**：fault-analysis skill v1.0")
    L("")
    L("---")
    L("")

    # === 目录 ===
    L("## 📑 目录")
    L("")
    L("1. [总览概览](#1-总览概览)")
    L("2. [工位维度分析](#2-工位维度分析)")
    L("3. [报警类型维度分析](#3-报警类型维度分析)")
    L("4. [时间分布分析](#4-时间分布分析)")
    L("5. [时长维度分析](#5-时长维度分析)")
    L("6. [PLC点位维度分析](#6-plc点位维度分析)")
    L("7. [综合洞察与建议](#7-综合洞察与建议)")
    L("")
    L("---")
    L("")

    # === 1. 总览概览 ===
    L("## 1. 总览概览")
    L("")
    L("| 指标 | 数值 |")
    L("|------|------|")
    L(f"| 📊 故障总记录数 | **{overview['total_records']}** |")
    L(f"| 🏭 涉及工位数 | **{overview['unique_stations']}** 个 |")
    L(f"| 🏷️ 报警类型数 | **{overview['unique_alarms']}** 种 |")
    L(f"| 📍 PLC点位类型数 | **{overview['unique_plc']}** 个 |")
    if overview["date_start"]:
        L(f"| 📅 数据时间范围 | {overview['date_start'].strftime('%Y-%m-%d %H:%M')} ~ {overview['date_end'].strftime('%Y-%m-%d %H:%M')} |")
        L(f"| 📆 跨越天数 | {overview['days_span']} 天 |")
    L(f"| ✅ 有结束时间的记录 | {overview['with_end_time']} 条 ({round(overview['with_end_time']/overview['total_records']*100,1) if overview['total_records'] else 0}%) |")
    L(f"| ⚠️ 无结束时间的记录 | {overview['without_end_time']} 条 |")
    L("")
    L(f"> **工位列表**：{', '.join(overview['station_list'])}")
    L("")
    L("---")
    L("")

    # === 2. 工位维度分析 ===
    L("## 2. 工位维度分析")
    L("")
    L("### 2.1 各工位故障数量排名")
    L("")
    if station_stats:
        max_count = station_stats[0][1]
        L("| 排名 | 工位 | 故障次数 | 占比 | 分布图 |")
        L("|------|------|----------|------|--------|")
        for i, (station, count, pct) in enumerate(station_stats[:20], 1):
            bar = bar_chart(count, max_count, 20)
            L(f"| {i} | **{station}** | {count} | {pct}% | `{bar}` |")
        L("")
        L(f"> 共 {len(station_stats)} 个工位，以上展示 Top 20。")
    else:
        L("_无工位数据_")
    L("")
    L("---")
    L("")

    # === 3. 报警类型维度 ===
    L("## 3. 报警类型维度分析")
    L("")
    L("### 3.1 高频报警 Top 20")
    L("")
    if alarm_stats:
        max_alarm = alarm_stats[0][1]
        L("| 排名 | 报警信息 | 次数 | 占比 |")
        L("|------|----------|------|------|")
        for i, (alarm, count, pct) in enumerate(alarm_stats[:20], 1):
            bar = bar_chart(count, max_alarm, 15)
            # 截断过长的报警信息
            display_alarm = alarm if len(alarm) <= 60 else alarm[:57] + "..."
            L(f"| {i} | {display_alarm} | **{count}** | {pct}% `{bar}` |")
        L("")
        L(f"> 共 {len(alarm_stats)} 种报警类型，以上展示 Top 20。")
    else:
        L("_无报警数据_")
    L("")
    L("---")
    L("")

    # === 4. 时间分布 ===
    L("## 4. 时间分布分析")
    L("")

    # 按日期
    L("### 4.1 按日期统计")
    L("")
    if time_dist["daily"]:
        max_daily = max(c for _, c in time_dist["daily"])
        L("| 日期 | 故障次数 | 趋势图 |")
        L("|------|----------|--------|")
        for date_str, count in time_dist["daily"]:
            bar = bar_chart(count, max_daily, 25)
            L(f"| {date_str} | **{count}** | `{bar}` |")
        L("")
        if time_dist["peak_day"]:
            L(f"> 🔴 **故障高峰日**：{time_dist['peak_day'][0][0]}，共 {time_dist['peak_day'][0][1]} 次故障。")
    else:
        L("_无时间数据_")
    L("")

    # 按小时
    L("### 4.2 按小时统计（故障高峰时段）")
    L("")
    if time_dist["hourly"]:
        max_hourly = max(c for _, c in time_dist["hourly"])
        L("| 时段 | 故障次数 | 分布图 |")
        L("|------|----------|--------|")
        for hour, count in time_dist["hourly"]:
            bar = bar_chart(count, max_hourly, 25)
            label = f"{hour:02d}:00 - {hour:02d}:59"
            L(f"| {label} | **{count}** | `{bar}` |")
        L("")
        if time_dist["peak_hour"]:
            peak_info = ", ".join(f"{h:02d}:00 时段({c}次)" for h, c in time_dist["peak_hour"])
            L(f"> 🔴 **故障高峰时段**：{peak_info}")
    else:
        L("_无时间数据_")
    L("")
    L("---")
    L("")

    # === 5. 时长维度 ===
    L("## 5. 时长维度分析")
    L("")
    if duration_stats.get("has_data"):
        ds = duration_stats
        L("### 5.1 故障持续时长概览")
        L("")
        L("| 统计量 | 数值 |")
        L("|--------|------|")
        L(f"| 有效记录数 | **{ds['count']}** 条 |")
        L(f"| 最短时长 | **{ds['min']}** 分钟 |")
        L(f"| 最长时长 | **{ds['max']}** 分钟 ({round(ds['max']/60, 1)} 小时) |")
        L(f"| 平均时长 | **{ds['mean']}** 分钟 |")
        L(f"| 中位数时长 | **{ds['median']}** 分钟 |")
        L(f"| 标准差 | {ds['stdev']} 分钟 |")
        L("")

        L("### 5.2 时长区间分布")
        L("")
        L("| 时长区间 | 故障数量 | 占比 |")
        L("|----------|----------|------|")
        for label, cnt, pct in ds["bins"]:
            L(f"| {label} | **{cnt}** | {pct}% |")
        L("")

        L("### 5.3 持续时长最长 Top 20")
        L("")
        L("| 排名 | 时长(分钟) | 工位 | 报警信息 | 开始时间 | 结束时间 |")
        L("|------|------------|------|----------|----------|----------|")
        for i, (dur, station, alarm, start, end, plc) in enumerate(ds["top_longest"], 1):
            display_alarm = alarm if len(alarm) <= 40 else alarm[:37] + "..."
            start_str = start.strftime("%m-%d %H:%M") if start else "-"
            end_str = end.strftime("%m-%d %H:%M") if end else "-"
            L(f"| {i} | **{dur}** | {station} | {display_alarm} | {start_str} | {end_str} |")
        L("")
    else:
        L("_无有效的持续时长数据（缺少开始或结束时间）_")
    L("")
    L("---")
    L("")

    # === 6. PLC 点位 ===
    L("## 6. PLC点位维度分析")
    L("")
    L("### 6.1 高频 PLC 报警点位 Top 20")
    L("")
    if plc_stats:
        max_plc = plc_stats[0][1]
        L("| 排名 | PLC 点位 | 触发次数 | 占比 |")
        L("|------|----------|----------|------|")
        for i, (plc, count, pct) in enumerate(plc_stats[:20], 1):
            bar = bar_chart(count, max_plc, 15)
            L(f"| {i} | `{plc}` | **{count}** | {pct}% `{bar}` |")
        L("")

    L("### 6.2 PLC 点位与工位关联 Top 15")
    L("")
    if plc_station_stats:
        L("| 排名 | PLC 点位 | 总次数 | 主要工位 | 关联工位分布 |")
        L("|------|----------|--------|----------|-------------|")
        for i, (plc, total, main_st, dist) in enumerate(plc_station_stats, 1):
            dist_str = ", ".join(f"{s}({c})" for s, c in dist)
            L(f"| {i} | `{plc}` | **{total}** | {main_st} | {dist_str} |")
    L("")
    L("---")
    L("")

    # === 7. 综合洞察 ===
    L("## 7. 综合洞察与建议")
    L("")

    # 自动总结
    insights = _generate_insights(data, overview, station_stats, alarm_stats, time_dist, duration_stats)
    for insight in insights:
        L(insight)
        L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


def _generate_insights(
    data, overview, station_stats, alarm_stats, time_dist, duration_stats
) -> list[str]:
    """自动生成综合洞察。"""
    insights = []

    # 1. 总体情况
    insights.append("### 📌 总体评估")
    insights.append("")
    insights.append(f"本次分析覆盖 **{overview['total_records']}** 条故障记录，"
                    f"涉及 **{overview['unique_stations']}** 个工位，"
                    f"数据时间跨度为 **{overview['days_span']}** 天。")

    # 2. 重点关注工位
    if station_stats:
        top_station = station_stats[0]
        top3_stations = station_stats[:3]
        top3_pct = sum(s[2] for s in top3_stations)
        insights.append("")
        insights.append("### 🏭 重点工位")
        insights.append("")
        insights.append(f"故障最集中的工位是 **{top_station[0]}**，发生了 **{top_station[1]}** 次故障，"
                        f"占比 **{top_station[2]}%**。")
        insights.append(f"前 3 名工位（{', '.join(s[0] for s in top3_stations)}）"
                        f"合计占比 **{round(top3_pct, 1)}%**，建议优先关注这些工位的设备状态。")

    # 3. 高频报警
    if alarm_stats:
        top_alarm = alarm_stats[0]
        insights.append("")
        insights.append("### 🚨 高频报警")
        insights.append("")
        insights.append(f"最高频报警是「**{top_alarm[0]}**」，发生了 **{top_alarm[1]}** 次，"
                        f"占比 **{top_alarm[2]}%**。")
        # 找出含"门"的报警
        door_alarms = [(a, c) for a, c, _ in alarm_stats if "门" in a]
        if door_alarms:
            door_total = sum(c for _, c in door_alarms)
            insights.append(f"与「安全门/门开关」相关的报警共 **{len(door_alarms)}** 种，"
                            f"累计 **{door_total}** 次，建议检查安全门锁机构。")

    # 4. 时间模式
    if time_dist.get("peak_hour"):
        insights.append("")
        insights.append("### ⏰ 时间规律")
        insights.append("")
        ph = time_dist["peak_hour"][0]
        insights.append(f"故障高峰时段为 **{ph[0]:02d}:00**，该时段共发生 **{ph[1]}** 次故障，"
                        f"建议在此时段加强巡检或分析是否存在换班/交接等操作因素。")

    # 5. 时长异常
    if duration_stats.get("has_data"):
        ds = duration_stats
        long_count = sum(1 for d in data if d["duration_minutes"] and d["duration_minutes"] > 60)
        insights.append("")
        insights.append("### ⏱️ 持续时长异常")
        insights.append("")
        insights.append(f"有 **{long_count}** 条故障持续超过 1 小时，占有效记录的 "
                        f"**{round(long_count/ds['count']*100, 1)}%**。")
        if ds["max"] > 120:
            insights.append(f"最长故障持续 **{round(ds['max']/60, 1)} 小时**，"
                            f"需排查是否为关键设备停机。")

    # 6. 改进建议
    insights.append("")
    insights.append("### 💡 改进建议")
    insights.append("")
    insights.append("1. **建立重点工位巡检制度**：对故障高发工位增加巡检频次，建立预防性维护计划。")
    insights.append("2. **高频报警根因分析**：对 Top 5 高频报警进行 5-Why 分析，找出根本原因并制定永久对策。")
    insights.append("3. **安全门/防护装置检查**：如果存在安全门相关报警集中，建议全面检查门锁、传感器及线路。")
    insights.append("4. **数据完整性改进**：确保每条故障记录都有明确的结束时间，便于准确计算 MTTR（平均修复时间）。")
    insights.append("5. **建立故障知识库**：将典型故障及处理方法归档，缩短同类故障的处理时间。")

    return insights


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="故障数据分析工具 — 从多维度分析 Excel 故障数据并生成 Markdown 报告",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python analyze.py --input "./data/故障信息.xlsx"
  python analyze.py --input "./data/故障信息.xlsx" --output "./reports/分析报告.md"
  python analyze.py --input "D:/data/故障信息.xlsx" --output "D:/reports/report.md"
  python analyze.py --input "./data/故障信息.xlsx" --all  # 运行全部专项分析
        """,
    )
    parser.add_argument(
        "--input", "-i",
        required=True,
        help="输入的 Excel 故障数据文件路径 (.xlsx)",
    )
    parser.add_argument(
        "--output", "-o",
        default=None,
        help="输出的 Markdown 报告路径（默认：与输入同目录，文件名为 {原文件名}_分析报告.md）",
    )
    parser.add_argument(
        "--all", "-a",
        action="store_true",
        help="批量运行全部专项分析脚本（station_deep, alarm_correlation, time_pattern, reliability, alarm_classify, plc_deep）",
    )
    args = parser.parse_args()

    # 验证输入文件
    input_path = Path(args.input).resolve()
    if not input_path.exists():
        print(f"❌ 错误: 输入文件不存在: {input_path}")
        sys.exit(1)
    if not input_path.suffix.lower() in (".xlsx",):
        print(f"❌ 错误: 仅支持 .xlsx 格式文件，当前文件: {input_path.suffix}")
        sys.exit(1)

    # 确定输出路径
    if args.output:
        output_path = Path(args.output).resolve()
    else:
        stem = input_path.stem
        output_path = input_path.parent / f"{stem}_分析报告.md"

    # 确保输出目录存在
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print()

    # --all 模式：批量运行所有专项分析脚本
    if args.all:
        print("=" * 60)
        print("🔄 批量运行全部专项分析脚本")
        print("=" * 60)
        scripts_dir = Path(__file__).parent
        script_names = [
            "station_deep.py",
            "alarm_correlation.py",
            "time_pattern.py",
            "reliability.py",
            "alarm_classify.py",
            "plc_deep.py",
        ]
        for script_name in script_names:
            script_path = scripts_dir / script_name
            if not script_path.exists():
                print(f"   ⚠️ 跳过: {script_name} (文件不存在)")
                continue
            print(f"\n{'─' * 50}")
            print(f"▶ 运行: {script_name}")
            print(f"{'─' * 50}")
            result = subprocess.run(
                [sys.executable, str(script_path), "--input", str(input_path)],
                capture_output=False,
                cwd=str(scripts_dir.parent),
            )
            if result.returncode != 0:
                print(f"   ⚠️ {script_name} 执行异常 (退出码: {result.returncode})")
        print(f"\n{'=' * 60}")
        print("✅ 全部专项分析脚本运行完成")
        print(f"{'=' * 60}")
        print()

    # 1. 加载数据
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))
    print(f"   ✓ 成功加载 {len(data)} 条故障记录")
    print()

    # 2. 各维度分析
    print("🔍 正在执行多维度分析...")
    overview = analyze_overview(data)
    print(f"   ✓ [1/6] 总览概览完成")
    station_stats = analyze_by_station(data)
    print(f"   ✓ [2/6] 工位维度分析完成 ({len(station_stats)} 个工位)")
    alarm_stats = analyze_by_alarm(data)
    print(f"   ✓ [3/6] 报警类型维度分析完成 ({len(alarm_stats)} 种报警)")
    time_dist = analyze_time_distribution(data)
    print(f"   ✓ [4/6] 时间分布分析完成")
    duration_stats = analyze_duration(data)
    print(f"   ✓ [5/6] 时长维度分析完成")
    plc_stats = analyze_plc_location(data)
    plc_station_stats = analyze_plc_station(data)
    print(f"   ✓ [6/6] PLC点位维度分析完成")
    print()

    # 3. 生成报告
    print("📝 正在生成 Markdown 报告...")
    report = generate_report(
        data, str(input_path), overview, station_stats, alarm_stats,
        time_dist, duration_stats, plc_stats, plc_station_stats,
    )

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")
    print()

    # 4. 摘要输出
    print("=" * 60)
    print("📊 分析摘要")
    print("=" * 60)
    print(f"  总记录数:     {overview['total_records']}")
    print(f"  工位数:       {overview['unique_stations']}")
    print(f"  报警类型数:   {overview['unique_alarms']}")
    if overview["date_start"]:
        print(f"  时间范围:     {overview['date_start'].strftime('%Y-%m-%d')} ~ {overview['date_end'].strftime('%Y-%m-%d')}")
    if station_stats:
        print(f"  故障最多工位: {station_stats[0][0]} ({station_stats[0][1]}次, {station_stats[0][2]}%)")
    if alarm_stats:
        top_a = alarm_stats[0]
        print(f"  最高频报警:   {top_a[0][:50]}... ({top_a[1]}次)")
    if duration_stats.get("has_data"):
        print(f"  平均持续时长: {duration_stats['mean']} 分钟")
    print("=" * 60)
    print()
    print(f"✅ 完整报告已保存至: file:///{str(output_path).replace(chr(92), '/')}")


if __name__ == "__main__":
    main()
