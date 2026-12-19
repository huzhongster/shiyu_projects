#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
工位深度分析脚本 (Station Deep-Dive Analysis)
======================================================
从工位维度对故障数据进行深度分析，包括：
  - 工位故障频次 & 占比排名
  - 各工位独有报警画像 (Top 5)
  - 工位故障时长分布对比
  - 工位间故障传递关系 (上游→下游)
  - 工位综合风险评分

用法:
    python station_deep.py --input "./data/故障信息.xlsx" --output "./data/工位深度分析.md"
"""

import argparse
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime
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


def analyze_station_ranking(data: list[dict]) -> list[tuple]:
    """各工位故障频次排名。"""
    counter = Counter(d["station"] for d in data if d["station"])
    total = sum(counter.values())
    results = []
    for station, count in counter.most_common():
        pct = round(count / total * 100, 1) if total > 0 else 0
        results.append((station, count, pct))
    return results


def analyze_station_alarm_profile(data: list[dict]) -> dict:
    """各工位独有的 Top 5 报警类型 —— 工位故障画像。"""
    station_alarms = defaultdict(lambda: Counter())
    for d in data:
        if d["station"] and d["alarm_info"]:
            station_alarms[d["station"]][d["alarm_info"]] += 1

    profile = {}
    for station, alarm_counter in station_alarms.items():
        total = sum(alarm_counter.values())
        top5 = []
        for alarm, count in alarm_counter.most_common(5):
            pct = round(count / total * 100, 1) if total > 0 else 0
            top5.append((alarm, count, pct))
        profile[station] = {
            "total": total,
            "unique_alarms": len(alarm_counter),
            "top5": top5,
        }
    return profile


def analyze_station_duration_distribution(data: list[dict]) -> dict:
    """工位故障时长分布对比（箱线图文本模拟）。"""
    station_durations = defaultdict(list)
    for d in data:
        if d["station"] and d["duration_minutes"] is not None:
            station_durations[d["station"]].append(d["duration_minutes"])

    stats = {}
    for station, durs in station_durations.items():
        sorted_durs = sorted(durs)
        n = len(sorted_durs)
        if n < 3:
            continue
        stats[station] = {
            "count": n,
            "min": min(durs),
            "q1": sorted_durs[n // 4],
            "median": median(durs),
            "q3": sorted_durs[3 * n // 4],
            "max": max(durs),
            "mean": round(mean(durs), 1),
        }
    return stats


def analyze_station_transfer(data: list[dict]) -> list[dict]:
    """工位间故障传递关系分析（基于时间序列的上游→下游影响）。"""
    # 按时间排序
    timed_data = [d for d in data if d["start_time"] and d["station"]]
    timed_data.sort(key=lambda x: x["start_time"])

    # 检测：如果工位A在时间窗口内(比如5分钟)先发生故障，工位B随后发生 -> 可能是传递
    transfer_pairs = defaultdict(int)
    window_minutes = 5

    for i in range(len(timed_data) - 1):
        a = timed_data[i]
        b = timed_data[i + 1]
        if a["station"] == b["station"]:
            continue
        time_diff = (b["start_time"] - a["start_time"]).total_seconds() / 60
        if 0 < time_diff <= window_minutes:
            pair = (a["station"], b["station"])
            transfer_pairs[pair] += 1

    ranked = []
    sorted_pairs = sorted(transfer_pairs.items(), key=lambda x: x[1], reverse=True)
    for (src, dst), count in sorted_pairs[:15]:
        ranked.append({"from": src, "to": dst, "count": count})

    return ranked


def analyze_station_risk_score(ranking: list, duration_stats: dict, profile: dict) -> list[tuple]:
    """工位综合风险评分（综合考虑频次、时长、报警种类）。"""
    if not ranking:
        return []

    max_count = ranking[0][1] if ranking else 1
    max_dur = max(v["mean"] for v in duration_stats.values()) if duration_stats else 1
    max_alarms = max(v["unique_alarms"] for v in profile.values()) if profile else 1

    scores = []
    for station, count, pct in ranking:
        freq_score = count / max_count * 40  # 频次权重 40%
        dur_score = 0
        alarm_score = 0
        if station in duration_stats:
            dur_score = duration_stats[station]["mean"] / max_dur * 35  # 时长权重 35%
        if station in profile:
            alarm_score = profile[station]["unique_alarms"] / max_alarms * 25  # 种类权重 25%
        total_score = round(freq_score + dur_score + alarm_score, 1)
        scores.append((station, total_score, round(freq_score, 1), round(dur_score, 1), round(alarm_score, 1)))

    scores.sort(key=lambda x: x[1], reverse=True)
    return scores


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(data: list[dict], input_path: str) -> str:
    """生成工位深度分析报告。"""
    lines = []
    L = lines.append

    # 标题
    L("# 🏭 工位深度分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L("")
    L("---")
    L("")

    # 1. 工位排名
    ranking = analyze_station_ranking(data)
    if not ranking:
        L("## ❌ 错误：缺少工位数据，无法进行分析")
        return "\n".join(lines)

    L("## 1. 工位故障频次排名")
    L("")
    max_count = ranking[0][1]
    L("| 排名 | 工位 | 故障次数 | 占比 | 分布图 |")
    L("|------|------|----------|------|--------|")
    for i, (station, count, pct) in enumerate(ranking, 1):
        bar = bar_chart(count, max_count, 25)
        L(f"| {i} | **{station}** | {count} | {pct}% | `{bar}` |")
    L("")
    L(f"> 共 {len(ranking)} 个工位。")
    L("")

    # 边界：单工位提示
    if len(ranking) == 1:
        L("> ⚠️ **注意**：仅有 1 个工位，跳过多工位对比分析。")
        L("")
        return "\n".join(lines)

    L("---")
    L("")

    # 2. 工位故障画像
    L("## 2. 工位故障画像")
    L("")
    L("> 每个工位最多展示 Top 5 高频报警类型。")
    L("")
    profile = analyze_station_alarm_profile(data)
    for station, count, pct in ranking:
        if station not in profile:
            continue
        p = profile[station]
        L(f"### 🔹 {station}（共 {p['total']} 次故障，{p['unique_alarms']} 种报警类型）")
        L("")
        L("| 排名 | 报警信息 | 次数 | 占比 |")
        L("|------|----------|------|------|")
        for j, (alarm, cnt, apct) in enumerate(p["top5"], 1):
            display = alarm if len(alarm) <= 55 else alarm[:52] + "..."
            L(f"| {j} | {display} | **{cnt}** | {apct}% |")
        L("")
    L("---")
    L("")

    # 3. 工位故障时长分布
    L("## 3. 工位故障时长分布对比")
    L("")
    duration_stats = analyze_station_duration_distribution(data)
    if duration_stats:
        L("| 工位 | 有效记录数 | 最小(分) | Q1(分) | 中位数(分) | Q3(分) | 最大(分) | 平均(分) |")
        L("|------|-----------|----------|--------|------------|--------|----------|----------|")
        # 按平均时长排序
        sorted_stations = sorted(duration_stats.items(), key=lambda x: x[1]["mean"], reverse=True)
        for station, ds in sorted_stations:
            L(f"| **{station}** | {ds['count']} | {ds['min']} | {ds['q1']} | "
              f"**{ds['median']}** | {ds['q3']} | {ds['max']} | {ds['mean']} |")
        L("")

        # 文本箱线图模拟（Top 8）
        L("### 📊 时长分布箱线图（文本模拟，Top 8 工位）")
        L("")
        for station, ds in sorted_stations[:8]:
            global_max = max(v["max"] for v in duration_stats.values())
            bar_width = 40
            q1_pos = int(ds["q1"] / global_max * bar_width)
            med_pos = int(ds["median"] / global_max * bar_width)
            q3_pos = int(ds["q3"] / global_max * bar_width)
            max_pos = int(ds["max"] / global_max * bar_width)
            box = "─" * (q3_pos - q1_pos) if q3_pos > q1_pos else "─"
            whisker_left = "─" * q1_pos
            whisker_right = "─" * (max_pos - q3_pos)
            line = whisker_left + "[" + box + "]" + whisker_right
            L(f"**{station:8s}** |{line}  {ds['min']}← Q1={ds['q1']} M={ds['median']} Q3={ds['q3']} →{ds['max']}")
        L("")
    else:
        L("_无有效的持续时长数据。_")
    L("")

    L("---")
    L("")

    # 4. 工位间故障传递关系
    L("## 4. 工位间故障传递关系（5分钟窗口）")
    L("")
    L("> 如果工位A发生故障后5分钟内工位B也发生故障，则记为一次可能的传递。")
    L("")
    transfer = analyze_station_transfer(data)
    if transfer:
        L("| 上游工位 → 下游工位 | 传递次数 |")
        L("|---------------------|----------|")
        for t in transfer:
            L(f"| {t['from']} → {t['to']} | **{t['count']}** |")
        L("")
        L("> 💡 传递次数越高，说明上游工位故障对下游影响越大，建议重点检查瓶颈工位。")
    else:
        L("_未检测到明显的工位间故障传递关系。_")
    L("")

    L("---")
    L("")

    # 5. 综合风险评分
    L("## 5. 工位综合风险评分")
    L("")
    L("> 评分维度：频次(40%) + 平均时长(35%) + 报警多样性(25%)，满分 100。")
    L("")
    scores = analyze_station_risk_score(ranking, duration_stats, profile)
    if scores:
        L("| 排名 | 工位 | 综合评分 | 频次分(40) | 时长分(35) | 多样性分(25) | 风险等级 |")
        L("|------|------|----------|------------|------------|-------------|----------|")
        for i, (station, total, freq_s, dur_s, alm_s) in enumerate(scores, 1):
            if total >= 70:
                level = "🔴 高风险"
            elif total >= 40:
                level = "🟡 中风险"
            else:
                level = "🟢 低风险"
            L(f"| {i} | **{station}** | **{total}** | {freq_s} | {dur_s} | {alm_s} | {level} |")
        L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill (station_deep) 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="工位深度分析 — 从工位维度对故障数据进行深度分析",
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
        output_path = input_path.parent / f"{input_path.stem}_工位深度分析.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))

    stations = set(d["station"] for d in data if d["station"])
    print(f"   ✓ 加载 {len(data)} 条记录, {len(stations)} 个工位")

    if len(stations) == 0:
        print("❌ 错误: 数据中无工位信息，无法进行工位分析。")
        sys.exit(1)

    print("🔍 正在执行工位深度分析...")
    report = generate_report(data, str(input_path))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
