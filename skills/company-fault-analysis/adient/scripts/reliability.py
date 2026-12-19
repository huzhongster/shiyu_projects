#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
可靠性分析脚本 (Reliability Analysis — MTBF / MTTR / Availability)
=====================================================================
计算设备可靠性关键指标，包括：
  - 整体 MTBF (Mean Time Between Failures)
  - 整体 MTTR (Mean Time To Repair)
  - 设备可用性 Availability = MTBF / (MTBF + MTTR)
  - 各工位 MTBF / MTTR 对比
  - 可靠性趋势（按天 MTBF 变化）

用法:
    python reliability.py --input "./data/故障信息.xlsx" --output "./data/可靠性分析.md"
"""

import argparse
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import mean, median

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

def compute_mtbf(data: list[dict]) -> dict:
    """
    计算 MTBF (Mean Time Between Failures)。
    MTBF = 总正常运行时间 / 故障次数
    总正常运行时间 = (最后故障时间 - 首次故障时间) - 总修复时间
    """
    timed_data = [d for d in data if d["start_time"] and d["end_time"]]
    if len(timed_data) < 2:
        return {"mtbf_minutes": None, "has_data": False}

    timed_data.sort(key=lambda x: x["start_time"])
    date_start = timed_data[0]["start_time"]
    date_end = timed_data[-1]["end_time"]
    total_period = (date_end - date_start).total_seconds() / 60

    # 总修复时间 = 所有 duration 之和
    total_repair = sum(d["duration_minutes"] for d in timed_data if d["duration_minutes"] is not None)
    fault_count = len(timed_data)

    # 正常运行时间
    uptime = max(0, total_period - total_repair)

    if fault_count > 1:
        mtbf = uptime / (fault_count - 1)  # MTBF = uptime / number of failures (n-1)
    elif fault_count == 1:
        mtbf = uptime
    else:
        mtbf = None

    return {
        "has_data": True,
        "mtbf_minutes": round(mtbf, 1) if mtbf else None,
        "mtbf_hours": round(mtbf / 60, 1) if mtbf else None,
        "total_period_minutes": round(total_period, 1),
        "total_uptime_minutes": round(uptime, 1),
        "total_repair_minutes": round(total_repair, 1),
        "fault_count": fault_count,
        "date_start": date_start,
        "date_end": date_end,
    }


def compute_mttr(data: list[dict]) -> dict:
    """
    计算 MTTR (Mean Time To Repair)。
    MTTR = 总修复时间 / 故障次数
    """
    durations = [d["duration_minutes"] for d in data if d["duration_minutes"] is not None]
    if not durations:
        return {"mttr_minutes": None, "has_data": False}

    return {
        "has_data": True,
        "mttr_minutes": round(mean(durations), 1),
        "mttr_median": round(median(durations), 1),
        "mttr_min": min(durations),
        "mttr_max": max(durations),
        "valid_count": len(durations),
    }


def compute_availability(mtbf_minutes: float, mttr_minutes: float) -> float:
    """计算可用性 Availability = MTBF / (MTBF + MTTR)。"""
    if mtbf_minutes is None or mttr_minutes is None or mtbf_minutes + mttr_minutes == 0:
        return None
    return round(mtbf_minutes / (mtbf_minutes + mttr_minutes) * 100, 2)


def compute_station_reliability(data: list[dict]) -> list[dict]:
    """各工位 MTBF / MTTR 对比。"""
    station_data = defaultdict(list)
    for d in data:
        if d["station"] and d["duration_minutes"] is not None:
            station_data[d["station"]].append(d)

    results = []
    for station, items in station_data.items():
        durations = [d["duration_minutes"] for d in items]
        mttr = round(mean(durations), 1)
        mttr_median = round(median(durations), 1)
        fault_count = len(items)

        # 简化 MTBF 计算
        if fault_count >= 2:
            items_sorted = sorted(items, key=lambda x: x["start_time"])
            period = (items_sorted[-1]["start_time"] - items_sorted[0]["start_time"]).total_seconds() / 60
            total_repair = sum(durations)
            uptime = max(0, period - total_repair)
            mtbf = round(uptime / (fault_count - 1), 1)
        else:
            mtbf = None

        avail = compute_availability(mtbf, mttr) if mtbf else None

        results.append({
            "station": station,
            "fault_count": fault_count,
            "mttr": mttr,
            "mttr_median": mttr_median,
            "mttr_min": min(durations),
            "mttr_max": max(durations),
            "mtbf": mtbf,
            "mtbf_hours": round(mtbf / 60, 1) if mtbf else None,
            "availability": avail,
        })

    results.sort(key=lambda x: x["fault_count"], reverse=True)
    return results


def compute_daily_mtbf(data: list[dict]) -> list[tuple]:
    """按天计算 MTBF 变化趋势。"""
    daily_data = defaultdict(list)
    for d in data:
        if d["start_time"]:
            date_key = d["start_time"].strftime("%Y-%m-%d")
            daily_data[date_key].append(d)

    daily_mtbf = []
    for date_key in sorted(daily_data.keys()):
        items = daily_data[date_key]
        durations = [d["duration_minutes"] for d in items if d["duration_minutes"] is not None]
        fault_count = len(items)

        if fault_count >= 2 and len(durations) >= 2:
            items_sorted = sorted([d for d in items if d["start_time"]], key=lambda x: x["start_time"])
            if len(items_sorted) >= 2:
                period = (items_sorted[-1]["start_time"] - items_sorted[0]["start_time"]).total_seconds() / 60
                total_repair = sum(durations)
                uptime = max(0, period - total_repair)
                mtbf = round(uptime / (fault_count - 1), 1)
                daily_mtbf.append((date_key, fault_count, mtbf))
            else:
                daily_mtbf.append((date_key, fault_count, None))
        else:
            daily_mtbf.append((date_key, fault_count, None))

    return daily_mtbf


def bar_chart(value: int, max_value: int, width: int = 30) -> str:
    """生成文本柱状图。"""
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(data: list[dict], input_path: str) -> str:
    """生成可靠性分析报告。"""
    lines = []
    L = lines.append

    L("# 📊 设备可靠性分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L("")
    L("---")
    L("")

    # 数据完整性检查
    valid_dur = [d for d in data if d["duration_minutes"] is not None]
    total = len(data)
    completeness = round(len(valid_dur) / total * 100, 1) if total > 0 else 0

    if len(valid_dur) < 10:
        L(f"## ❌ 无法计算可靠性指标")
        L("")
        L(f"有效时长记录仅 **{len(valid_dur)}** 条（占比 {completeness}%），不足10条，无法进行可靠性分析。")
        L("")
        L("> 建议：确保 Excel 数据中包含完整的开始时间和结束时间。")
        return "\n".join(lines)

    if completeness < 50:
        L(f"> ⚠️ **数据完整度不足**：仅 {completeness}% 的记录有完整的开始和结束时间，可靠性指标置信度较低。")
        L("")

    # 1. 整体指标
    L("## 1. 整体可靠性指标")
    L("")
    mtbf_result = compute_mtbf(data)
    mttr_result = compute_mttr(data)

    L("| 指标 | 数值 | 说明 |")
    L("|------|------|------|")

    if mtbf_result["has_data"] and mtbf_result["mtbf_minutes"] is not None:
        L(f"| **MTBF** (平均无故障时间) | **{mtbf_result['mtbf_hours']} 小时** ({mtbf_result['mtbf_minutes']} 分钟) | 设备平均正常运行多久才发生一次故障 |")
        L(f"| **MTTR** (平均修复时间) | **{mttr_result['mttr_minutes']} 分钟** | 故障后平均多久能修复 |")

        avail = compute_availability(mtbf_result["mtbf_minutes"], mttr_result["mttr_minutes"])
        if avail is not None:
            L(f"| **可用性** (Availability) | **{avail}%** | MTBF / (MTBF + MTTR) |")

        L(f"| 故障总次数 | **{mtbf_result['fault_count']}** 次 | 有开始和结束时间的故障记录 |")
        L(f"| 总统计周期 | {round(mtbf_result['total_period_minutes']/60, 1)} 小时 | "
          f"{mtbf_result['date_start'].strftime('%m-%d %H:%M')} ~ {mtbf_result['date_end'].strftime('%m-%d %H:%M')} |")
        L(f"| 总修复时间 | {round(mtbf_result['total_repair_minutes']/60, 1)} 小时 | {mtbf_result['total_repair_minutes']} 分钟 |")
        L(f"| 总正常运行时间 | {round(mtbf_result['total_uptime_minutes']/60, 1)} 小时 | — |")
    else:
        L("| **MTBF** | N/A | 故障记录不足2条，无法计算 |")

    L("")

    if mttr_result["has_data"]:
        L("### MTTR 分布统计")
        L("")
        L("| 统计量 | 数值 |")
        L("|--------|------|")
        L(f"| 有效记录数 | **{mttr_result['valid_count']}** 条 |")
        L(f"| 平均 MTTR | **{mttr_result['mttr_minutes']}** 分钟 |")
        L(f"| 中位数 MTTR | **{mttr_result['mttr_median']}** 分钟 |")
        L(f"| 最短修复 | **{mttr_result['mttr_min']}** 分钟 |")
        L(f"| 最长修复 | **{mttr_result['mttr_max']}** 分钟 ({round(mttr_result['mttr_max']/60, 1)} 小时) |")
        L("")

    L("---")
    L("")

    # 2. 各工位可靠性对比
    L("## 2. 各工位可靠性对比")
    L("")
    station_results = compute_station_reliability(data)
    if station_results:
        L("| 工位 | 故障次数 | MTTR(分) | MTTR中位 | MTTR范围 | MTBF(分) | MTBF(时) | 可用性 |")
        L("|------|----------|----------|----------|----------|----------|----------|--------|")
        for r in station_results:
            mtbf_str = f"{r['mtbf']:.0f}" if r['mtbf'] else "N/A"
            mtbf_h = f"{r['mtbf_hours']:.1f}" if r['mtbf_hours'] else "N/A"
            avail_str = f"{r['availability']}%" if r['availability'] else "N/A"
            L(f"| **{r['station']}** | {r['fault_count']} | {r['mttr']} | {r['mttr_median']} | "
              f"{r['mttr_min']}~{r['mttr_max']} | {mtbf_str} | {mtbf_h} | {avail_str} |")
        L("")

    L("---")
    L("")

    # 3. 可靠性趋势
    L("## 3. 每日 MTBF 趋势")
    L("")
    daily_mtbf = compute_daily_mtbf(data)
    valid_mtbf = [(d, c, m) for d, c, m in daily_mtbf if m is not None]
    if valid_mtbf:
        max_mtbf = max(m for _, _, m in valid_mtbf)
        L("| 日期 | 故障次数 | MTBF(分) | 趋势图 |")
        L("|------|----------|----------|--------|")
        for date_str, count, mtbf in daily_mtbf:
            if mtbf is not None:
                bar = bar_chart(int(mtbf), int(max_mtbf), 20)
                L(f"| {date_str} | {count} | **{mtbf:.0f}** | `{bar}` |")
            else:
                L(f"| {date_str} | {count} | N/A | — |")
        L("")
        L("> 💡 MTBF 越高说明设备越可靠，越低说明故障频繁。关注 MTBF 持续下降的日期。")
    else:
        L("_每日数据不足以计算 MTBF。_")
    L("")

    L("---")
    L("")

    # 4. 可靠性评估
    L("## 4. 可靠性评估与建议")
    L("")
    if mtbf_result["has_data"] and mtbf_result["mtbf_hours"] is not None:
        mtbf_hours = mtbf_result["mtbf_hours"]
        if avail is not None:
            if avail >= 99.9:
                L(f"🟢 设备可用性 **{avail}%**，处于**优秀**水平。")
            elif avail >= 99:
                L(f"🟡 设备可用性 **{avail}%**，处于**良好**水平，仍有提升空间。")
            elif avail >= 95:
                L(f"🟠 设备可用性 **{avail}%**，处于**一般**水平，建议加强预防性维护。")
            else:
                L(f"🔴 设备可用性 **{avail}%**，处于**较差**水平，需立即排查根本原因。")

        L("")
        L(f"- 平均修复时间 (MTTR) 为 **{mttr_result['mttr_minutes']} 分钟**，"
          f"若超过 30 分钟建议优化维修流程。")
        L(f"- 平均无故障时间 (MTBF) 为 **{mtbf_hours} 小时**，"
          f"若低于 1 小时则有严重可靠性问题。")

    L("")
    L("### 改进建议")
    L("")
    L("1. **缩短 MTTR**：建立故障快速响应机制，备好常用备件，制作标准维修作业指导书。")
    L("2. **延长 MTBF**：制定预防性维护计划，对高故障工位增加巡检频次。")
    L("3. **数据完整性**：确保所有故障记录填写完整的开始和结束时间，这是可靠性分析的基础。")
    L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill (reliability) 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="可靠性分析 — 计算 MTBF/MTTR/可用性等可靠性指标",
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
        output_path = input_path.parent / f"{input_path.stem}_可靠性分析.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))

    valid_dur = sum(1 for d in data if d["duration_minutes"] is not None)
    print(f"   ✓ 加载 {len(data)} 条记录, 有效时长记录 {valid_dur} 条")

    if valid_dur < 10:
        print(f"⚠️ 有效时长记录不足10条 ({valid_dur}条)，可靠性分析结果可信度低。")

    print("🔍 正在执行可靠性分析...")
    report = generate_report(data, str(input_path))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
