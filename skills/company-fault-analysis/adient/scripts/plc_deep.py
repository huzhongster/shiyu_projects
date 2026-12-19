#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC深度分析脚本 (PLC Deep-Dive Analysis)
=============================================
从 PLC 点位维度对故障数据进行深度分析，包括：
  - 高频 PLC 点位排名（按触发次数）
  - PLC 点位-工位映射矩阵
  - PLC 信号故障传播链推断
  - 同一 PLC 点位的报警类型分布
  - 故障传播热力图（工位×PLC）

用法:
    python plc_deep.py --input "./data/故障信息.xlsx" --output "./data/PLC深度分析.md"
"""

import argparse
import sys
from collections import Counter, defaultdict
from datetime import datetime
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


def analyze_plc_ranking(data: list[dict]) -> list[tuple]:
    """高频 PLC 点位排名。"""
    counter = Counter(d["plc_location"] for d in data if d["plc_location"])
    total = sum(counter.values())
    results = []
    for plc, count in counter.most_common(30):
        pct = round(count / total * 100, 1) if total > 0 else 0
        results.append((plc, count, pct))
    return results


def analyze_plc_station_matrix(data: list[dict]) -> dict:
    """
    PLC 点位-工位映射矩阵。
    统计每个 PLC 点位在各个工位上触发的次数。
    """
    plc_station = defaultdict(lambda: Counter())
    for d in data:
        if d["plc_location"] and d["station"]:
            plc_station[d["plc_location"]][d["station"]] += 1

    return dict(plc_station)


def analyze_plc_alarm_distribution(data: list[dict]) -> dict:
    """
    同一 PLC 点位的报警类型分布。
    对高频 PLC 点位，列出其触发的报警类型。
    """
    plc_alarms = defaultdict(lambda: Counter())
    for d in data:
        if d["plc_location"] and d["alarm_info"]:
            plc_alarms[d["plc_location"]][d["alarm_info"]] += 1
    return dict(plc_alarms)


def analyze_fault_propagation(data: list[dict]) -> list[dict]:
    """
    故障传播链推断。
    基于时间序列：如果同一 PLC 点位在短时间内连续触发→可能是故障传播。
    """
    timed_data = [d for d in data if d["start_time"] and d["plc_location"]]
    timed_data.sort(key=lambda x: x["start_time"])

    propagation_chains = []
    window_minutes = 15

    # 按 PLC 点位分组分析传播
    i = 0
    while i < len(timed_data):
        current = timed_data[i]
        chain = [current]
        j = i + 1
        while j < len(timed_data):
            next_d = timed_data[j]
            time_diff = (next_d["start_time"] - chain[-1]["start_time"]).total_seconds() / 60
            if time_diff > window_minutes:
                break
            if next_d["plc_location"] == current["plc_location"]:
                chain.append(next_d)
            j += 1

        if len(chain) >= 3:  # 至少3次连续触发才算传播链
            propagation_chains.append({
                "plc": current["plc_location"],
                "station": current["station"],
                "length": len(chain),
                "start": chain[0]["start_time"],
                "end": chain[-1]["start_time"],
                "duration_minutes": round((chain[-1]["start_time"] - chain[0]["start_time"]).total_seconds() / 60, 1),
                "alarms": [d["alarm_info"][:30] for d in chain[:5]],  # 前5个报警
            })
        i = j if j > i + 1 else i + 1

    propagation_chains.sort(key=lambda x: x["length"], reverse=True)
    return propagation_chains


def analyze_plc_station_heatmap(data: list[dict], top_plcs: list, top_stations: list) -> list[list]:
    """故障传播热力图（工位×PLC点位）。"""
    plc_names = [p[0] for p in top_plcs[:10]]
    station_names = [s for s, _ in top_stations[:10]]

    heatmap = [[0] * len(plc_names) for _ in range(len(station_names))]

    for d in data:
        if d["plc_location"] in plc_names and d["station"] in station_names:
            si = station_names.index(d["station"])
            pi = plc_names.index(d["plc_location"])
            heatmap[si][pi] += 1

    return heatmap, station_names, plc_names


def analyze_plc_coverage(data: list[dict]) -> dict:
    """PLC 数据覆盖度分析。"""
    total = len(data)
    with_plc = sum(1 for d in data if d["plc_location"])
    without_plc = total - with_plc
    unique_plc = len(set(d["plc_location"] for d in data if d["plc_location"]))
    return {
        "total": total,
        "with_plc": with_plc,
        "without_plc": without_plc,
        "coverage_pct": round(with_plc / total * 100, 1) if total > 0 else 0,
        "unique_plc": unique_plc,
    }


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(data: list[dict], input_path: str) -> str:
    """生成 PLC 深度分析报告。"""
    lines = []
    L = lines.append

    L("# 📍 PLC 深度分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L("")
    L("---")
    L("")

    # 数据覆盖度检查
    coverage = analyze_plc_coverage(data)
    L("## 0. PLC 数据覆盖度")
    L("")
    L("| 指标 | 数值 |")
    L("|------|------|")
    L(f"| 总记录数 | **{coverage['total']}** |")
    L(f"| 有 PLC 点位记录 | **{coverage['with_plc']}** ({coverage['coverage_pct']}%) |")
    L(f"| 无 PLC 点位记录 | **{coverage['without_plc']}** |")
    L(f"| 唯一 PLC 点位 | **{coverage['unique_plc']}** 个 |")
    L("")

    if coverage["coverage_pct"] < 10:
        L("## ❌ PLC 数据不足")
        L("")
        L(f"PLC 点位数据仅覆盖 **{coverage['coverage_pct']}%** 的记录（<10%），无法进行有效分析。")
        L("")
        L("> 建议：确保 Excel 数据中的 PLC 位置列有完整数据。")
        return "\n".join(lines)

    if coverage["coverage_pct"] < 50:
        L(f"> ⚠️ **注意**：PLC 数据仅覆盖 {coverage['coverage_pct']}% 的记录，分析结果可能不完整。")
        L("")

    L("---")
    L("")

    # 1. 高频 PLC 点位
    L("## 1. 高频 PLC 报警点位排名")
    L("")
    plc_ranking = analyze_plc_ranking(data)
    if plc_ranking:
        max_count = plc_ranking[0][1]
        L("| 排名 | PLC 点位 | 触发次数 | 占比 | 分布图 |")
        L("|------|----------|----------|------|--------|")
        for i, (plc, count, pct) in enumerate(plc_ranking[:20], 1):
            bar = bar_chart(count, max_count, 20)
            L(f"| {i} | `{plc}` | **{count}** | {pct}% | `{bar}` |")
        L("")
        L(f"> 共 {len(plc_ranking)} 个 PLC 点位，以上展示 Top 20。")
    else:
        L("_无 PLC 点位数据。_")
    L("")

    L("---")
    L("")

    # 2. PLC-工位映射矩阵
    L("## 2. PLC 点位-工位映射矩阵")
    L("")
    plc_station = analyze_plc_station_matrix(data)
    if plc_station:
        # 取 Top 10 PLC 和 Top 10 工位
        plc_counts = Counter()
        for plc, stations in plc_station.items():
            plc_counts[plc] = sum(stations.values())
        top_plcs = [p for p, _ in plc_counts.most_common(10)]

        station_counts = Counter(d["station"] for d in data if d["station"])
        top_stations = [s for s, _ in station_counts.most_common(10)]

        L("| PLC 点位 | " + " | ".join(top_stations) + " | 合计 |")
        L("|----------|" + "|".join(["------" for _ in top_stations]) + "|------|")
        for plc in top_plcs:
            row_vals = []
            row_total = 0
            for st in top_stations:
                val = plc_station.get(plc, {}).get(st, 0)
                row_vals.append(str(val) if val > 0 else "-")
                row_total += val
            row_vals.append(str(row_total))
            plc_short = plc[:20] + "..." if len(plc) > 20 else plc
            L(f"| `{plc_short}` | " + " | ".join(row_vals) + " |")
        L("")
        L("> 数值表示该 PLC 点位在对应工位上触发的故障次数。")
    L("")

    L("---")
    L("")

    # 3. PLC 报警类型分布
    L("## 3. PLC 点位报警类型分析")
    L("")
    plc_alarms = analyze_plc_alarm_distribution(data)
    if plc_alarms and plc_ranking:
        L("> 展示 Top 5 高频 PLC 点位的报警类型分布。")
        L("")
        for plc, count, pct in plc_ranking[:5]:
            if plc in plc_alarms:
                alarm_dist = plc_alarms[plc]
                total_plc = sum(alarm_dist.values())
                L(f"### `{plc}`（共 {total_plc} 次触发）")
                L("")
                L("| 报警信息 | 次数 | 占比 |")
                L("|----------|------|------|")
                for alarm, cnt in alarm_dist.most_common(5):
                    apct = round(cnt / total_plc * 100, 1) if total_plc > 0 else 0
                    display = alarm[:50] + "..." if len(alarm) > 50 else alarm
                    L(f"| {display} | **{cnt}** | {apct}% |")
                L("")
    L("")

    L("---")
    L("")

    # 4. 故障传播链
    L("## 4. PLC 故障传播链推断")
    L("")
    L("> 同一 PLC 点位在 15 分钟内连续触发 ≥3 次视为可能存在故障传播。")
    L("")
    chains = analyze_fault_propagation(data)
    if chains:
        L("| 排名 | PLC 点位 | 工位 | 连续触发次数 | 持续时长(分) | 时间范围 | 涉及报警 |")
        L("|------|----------|------|-------------|-------------|----------|----------|")
        for i, chain in enumerate(chains[:15], 1):
            plc_short = chain["plc"][:18] + ".." if len(chain["plc"]) > 18 else chain["plc"]
            alarms_str = " → ".join(chain["alarms"][:3])
            if len(chain["alarms"]) > 3:
                alarms_str += f" ...(+{len(chain['alarms']) - 3})"
            L(f"| {i} | `{plc_short}` | {chain['station']} | **{chain['length']}次** | "
              f"{chain['duration_minutes']}分 | {chain['start'].strftime('%H:%M')}~{chain['end'].strftime('%H:%M')} | "
              f"{alarms_str} |")
        L("")
        L(f"> 共检测到 **{len(chains)}** 条可能的故障传播链。")
    else:
        L("_未检测到明显的故障传播链。_")
    L("")

    L("---")
    L("")

    # 5. 热力图
    L("## 5. 工位×PLC 故障热力图")
    L("")
    if plc_ranking:
        top_plcs_list = plc_ranking[:10]
        station_counts = Counter(d["station"] for d in data if d["station"])
        top_stations_list = station_counts.most_common(10)

        heatmap, st_names, pl_names = analyze_plc_station_heatmap(data, top_plcs_list, top_stations_list)

        L("| 工位 \\ PLC | " + " | ".join(f"P{i+1}" for i in range(len(pl_names))) + " |")
        L("|------|" + "|".join(["------" for _ in pl_names]) + "|")
        for si, st in enumerate(st_names):
            row_vals = []
            for pi in range(len(pl_names)):
                val = heatmap[si][pi]
                # 热度等级
                if val == 0:
                    cell = "·"
                elif val < 5:
                    cell = "▏"
                elif val < 15:
                    cell = "▌"
                elif val < 30:
                    cell = "▊"
                else:
                    cell = "█"
                row_vals.append(f"{cell} {val}" if val > 0 else "·")
            L(f"| {st} | " + " | ".join(row_vals) + " |")
        L("")
        L("### PLC 编号对照")
        L("")
        for i, (plc, count, _) in enumerate(top_plcs_list[:10]):
            plc_short = plc[:30] + "..." if len(plc) > 30 else plc
            L(f"- **P{i+1}** = `{plc_short}` ({count}次)")
        L("")

    L("---")
    L("")
    L("### 💡 建议")
    L("")
    L("1. 对高频 PLC 点位进行硬件检查，排查接线松动、模块老化等问题。")
    L("2. 故障传播链涉及的点位，检查是否存在信号串联或干扰问题。")
    L("3. 完善 PLC 点位命名规范，提高可读性和可追溯性。")
    L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill (plc_deep) 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="PLC 深度分析 — 从 PLC 点位维度对故障数据进行深度分析",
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
        output_path = input_path.parent / f"{input_path.stem}_PLC深度分析.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))

    plc_count = sum(1 for d in data if d["plc_location"])
    unique_plc = len(set(d["plc_location"] for d in data if d["plc_location"]))
    coverage = round(plc_count / len(data) * 100, 1) if data else 0
    print(f"   ✓ 加载 {len(data)} 条记录, PLC 覆盖率 {coverage}% ({unique_plc} 个唯一点位)")

    if coverage < 10:
        print("⚠️ PLC 数据覆盖率不足10%，分析结果可能不可靠。")

    print("🔍 正在执行 PLC 深度分析...")
    report = generate_report(data, str(input_path))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
