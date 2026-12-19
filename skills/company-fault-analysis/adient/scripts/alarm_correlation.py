#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
报警关联分析脚本 (Alarm Correlation Analysis)
==================================================
分析报警之间的共现关系和关联规则，包括：
  - 报警共现矩阵 (Top 20 × Top 20)
  - 关联规则挖掘 (支持度/置信度/提升度)
  - 高频报警组合 Top 15
  - 基于关联的根因推断

用法:
    python alarm_correlation.py --input "./data/故障信息.xlsx" --output "./data/报警关联分析.md"
"""

import argparse
import sys
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations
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

def get_top_alarms(data: list[dict], top_n: int = 20) -> list[tuple]:
    """获取 Top N 高频报警。"""
    counter = Counter(d["alarm_info"] for d in data if d["alarm_info"])
    return counter.most_common(top_n)


def build_cooccurrence(data: list[dict], top_alarms: list[tuple], window_minutes: int = 10) -> dict:
    """
    构建报警共现矩阵。
    在同一时间窗口内（默认10分钟）出现的报警视为共现。
    """
    alarm_names = [a for a, _ in top_alarms]
    alarm_index = {a: i for i, a in enumerate(alarm_names)}
    n = len(alarm_names)
    matrix = [[0] * n for _ in range(n)]

    # 按时间排序
    timed_data = [d for d in data if d["start_time"] and d["alarm_info"]]
    timed_data.sort(key=lambda x: x["start_time"])

    # 滑动窗口检测共现
    for i in range(len(timed_data)):
        a = timed_data[i]
        if a["alarm_info"] not in alarm_index:
            continue
        idx_a = alarm_index[a["alarm_info"]]
        matrix[idx_a][idx_a] += 1  # 自共现 = 出现次数

        # 向后搜索窗口内的其他报警
        j = i + 1
        while j < len(timed_data):
            b = timed_data[j]
            time_diff = (b["start_time"] - a["start_time"]).total_seconds() / 60
            if time_diff > window_minutes:
                break
            if b["alarm_info"] in alarm_index and b["alarm_info"] != a["alarm_info"]:
                idx_b = alarm_index[b["alarm_info"]]
                matrix[idx_a][idx_b] += 1
                matrix[idx_b][idx_a] += 1
            j += 1

    return {"matrix": matrix, "alarm_names": alarm_names, "index": alarm_index}


def mine_association_rules(cooc: dict, min_support: float = 0.01, min_confidence: float = 0.3) -> list[dict]:
    """
    挖掘关联规则。
    - support(A→B) = P(A∩B) / total_time_windows
    - confidence(A→B) = P(B|A) = cooc(A,B) / count(A)
    - lift(A→B) = confidence(A→B) / P(B)
    """
    matrix = cooc["matrix"]
    alarm_names = cooc["alarm_names"]
    n = len(alarm_names)
    rules = []

    # 总窗口数近似为总故障数
    total_events = max(sum(row) for row in matrix)  # 使用最大出现次数作为分母参考
    if total_events == 0:
        return rules

    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            cooc_count = matrix[i][j]
            count_a = matrix[i][i]
            count_b = matrix[j][j]
            if count_a == 0 or count_b == 0:
                continue

            support = cooc_count / total_events if total_events > 0 else 0
            confidence = cooc_count / count_a
            lift = confidence / (count_b / total_events) if count_b > 0 else 0

            if support >= min_support and confidence >= min_confidence:
                rules.append({
                    "from": alarm_names[i],
                    "to": alarm_names[j],
                    "cooc_count": cooc_count,
                    "support": round(support, 3),
                    "confidence": round(confidence, 3),
                    "lift": round(lift, 2),
                })

    rules.sort(key=lambda x: x["lift"], reverse=True)
    return rules


def find_frequent_combinations(data: list[dict], top_alarms: list[tuple], window_minutes: int = 10) -> list[tuple]:
    """找出高频报警组合（在同一时间窗口内出现的报警组）。"""
    top_names = set(a for a, _ in top_alarms)

    timed_data = [d for d in data if d["start_time"] and d["alarm_info"] and d["alarm_info"] in top_names]
    timed_data.sort(key=lambda x: x["start_time"])

    combo_counter = Counter()

    i = 0
    while i < len(timed_data):
        window_alarms = set()
        window_alarms.add(timed_data[i]["alarm_info"])
        j = i + 1
        while j < len(timed_data):
            time_diff = (timed_data[j]["start_time"] - timed_data[i]["start_time"]).total_seconds() / 60
            if time_diff > window_minutes:
                break
            window_alarms.add(timed_data[j]["alarm_info"])
            j += 1

        if len(window_alarms) >= 2:
            for combo in combinations(sorted(window_alarms), 2):
                combo_counter[combo] += 1
        i = j  # 跳过已处理的窗口

    return combo_counter.most_common(15)


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(data: list[dict], input_path: str) -> str:
    """生成报警关联分析报告。"""
    lines = []
    L = lines.append

    L("# 🔗 报警关联分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L("")
    L("---")
    L("")

    # 获取高频报警
    alarm_counter = Counter(d["alarm_info"] for d in data if d["alarm_info"])
    unique_alarms = len(alarm_counter)

    if unique_alarms < 5:
        L(f"## ⚠️ 报警类型过少（{unique_alarms} 种），关联分析意义有限")
        L("")
        L("建议：确认数据是否完整，或使用全维度分析 `analyze.py`。")
        return "\n".join(lines)

    matrix_size = 20 if unique_alarms >= 10 else 10
    top_alarms = get_top_alarms(data, top_n=matrix_size)

    # 1. 共现矩阵
    L("## 1. 报警共现矩阵")
    L("")
    L(f"> 在 10 分钟时间窗口内同时出现的报警视为共现。展示 Top {matrix_size} 高频报警。")
    L("")

    cooc = build_cooccurrence(data, top_alarms)
    matrix = cooc["matrix"]
    alarm_names = cooc["alarm_names"]

    L("### 矩阵热力图（文本格式）")
    L("")
    L("| 报警 \\ 报警 | " + " | ".join(f"A{i+1}" for i in range(len(alarm_names))) + " |")
    L("|" + "------|" * (len(alarm_names) + 1))
    for i, name in enumerate(alarm_names):
        row_vals = " | ".join(str(matrix[i][j]) for j in range(len(alarm_names)))
        short_name = name[:15] + "..." if len(name) > 15 else name
        L(f"| {short_name} | {row_vals} |")
    L("")
    L("### 报警编号对照表")
    L("")
    L("| 编号 | 报警信息 |")
    L("|------|----------|")
    for i, name in enumerate(alarm_names):
        L(f"| A{i+1} | {name} |")
    L("")

    L("---")
    L("")

    # 2. 关联规则
    L("## 2. 关联规则挖掘")
    L("")
    L("> 支持度 ≥ 0.01, 置信度 ≥ 0.3。按提升度(Lift)降序排列。Lift > 1 表示正相关。")
    L("")

    rules = mine_association_rules(cooc, min_support=0.01, min_confidence=0.3)
    if rules:
        L("| 规则 | 共现次数 | 支持度 | 置信度 | 提升度 |")
        L("|------|----------|--------|--------|--------|")
        for r in rules[:30]:
            from_disp = r["from"][:20] if len(r["from"]) > 20 else r["from"]
            to_disp = r["to"][:20] if len(r["to"]) > 20 else r["to"]
            lift_flag = "🔺" if r["lift"] > 1.5 else ("▶" if r["lift"] > 1 else "🔻")
            L(f"| {from_disp} → {to_disp} | {r['cooc_count']} | {r['support']} | {r['confidence']} | {lift_flag} {r['lift']} |")
    else:
        L("_未发现满足最小支持度和置信度的关联规则。_")
    L("")

    L("---")
    L("")

    # 3. 高频报警组合
    L("## 3. 高频报警组合 Top 15")
    L("")
    L("> 在 10 分钟窗口内同时出现的报警对。")
    L("")
    combos = find_frequent_combinations(data, top_alarms)
    if combos:
        L("| 排名 | 报警组合 | 共现次数 |")
        L("|------|----------|----------|")
        for i, (combo, count) in enumerate(combos, 1):
            a, b = combo
            a_disp = a[:25] + "..." if len(a) > 25 else a
            b_disp = b[:25] + "..." if len(b) > 25 else b
            L(f"| {i} | {a_disp} **&** {b_disp} | **{count}** |")
    else:
        L("_未发现显著的报警组合。_")
    L("")

    L("---")
    L("")

    # 4. 根因推断
    L("## 4. 基于关联的根因推断")
    L("")
    if rules:
        # 找出 Lift > 1.5 的关联规则
        strong_rules = [r for r in rules if r["lift"] > 1.5]
        if strong_rules:
            L("### 🔍 强关联规则（Lift > 1.5）")
            L("")
            L("以下报警之间存在强关联关系，可能互为因果：")
            L("")
            for r in strong_rules[:10]:
                L(f"- **{r['from'][:40]}** → **{r['to'][:40]}** (提升度 {r['lift']}, 置信度 {r['confidence']})")
            L("")
            L("> 💡 建议：对上述强关联报警进行 5-Why 根因分析，确定因果关系。")
        else:
            L("_未发现强关联规则 (Lift > 1.5)。_")
    else:
        L("_无足够数据用于根因推断。_")
    L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill (alarm_correlation) 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="报警关联分析 — 分析报警之间的共现关系和关联规则",
    )
    parser.add_argument("--input", "-i", required=True, help="输入的 Excel 故障数据文件路径 (.xlsx)")
    parser.add_argument("--output", "-o", default=None, help="输出的 Markdown 报告路径")
    parser.add_argument("--window", "-w", type=int, default=10, help="共现时间窗口 (分钟), 默认 10")
    args = parser.parse_args()

    input_path = Path(args.input).resolve()
    if not input_path.exists():
        print(f"❌ 错误: 输入文件不存在: {input_path}")
        sys.exit(1)

    if args.output:
        output_path = Path(args.output).resolve()
    else:
        output_path = input_path.parent / f"{input_path.stem}_报警关联分析.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))
    print(f"   ✓ 加载 {len(data)} 条记录")

    alarm_count = len(set(d["alarm_info"] for d in data if d["alarm_info"]))
    print(f"   ✓ 共 {alarm_count} 种报警类型")

    if alarm_count < 5:
        print("⚠️ 报警类型过少（<5种），关联分析意义有限。")
        # 仍然生成报告，让用户看到提示

    print("🔍 正在执行报警关联分析...")
    report = generate_report(data, str(input_path))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
