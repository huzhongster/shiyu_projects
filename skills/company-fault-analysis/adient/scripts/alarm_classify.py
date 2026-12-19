#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
报警分类与帕累托分析脚本 (Alarm Classification & Pareto Analysis)
=====================================================================
对报警信息进行自动分类和帕累托分析，包括：
  - 自动关键词分类（安全门类、RFID类、气缸类、电缸类、传感器类等）
  - 各分类占比与排名
  - 帕累托图（文本模拟）：识别占 80% 故障的关键 20% 报警
  - ABC 分类：A类(关键少数) / B类 / C类(次要多数)

用法:
    python alarm_classify.py --input "./data/故障信息.xlsx" --output "./data/报警分类分析.md"
"""

import argparse
import sys
import re
from collections import Counter, defaultdict, OrderedDict
from datetime import datetime
from pathlib import Path

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


# ============================================================================
# 分类规则定义
# ============================================================================

# 报警分类关键词映射表（可根据安道拓场景自定义扩展）
ALARM_CATEGORIES = OrderedDict([
    ("安全门/防护装置", ["安全门", "门被打开", "门开关", "防护门", "光栅", "安全光幕", "急停", "安全锁", "安全联锁"]),
    ("RFID读写", ["RFID", "读写头", "读头", "射频", "电子标签"]),
    ("气缸/气动", ["气缸", "气动", "挡停气缸", "夹紧气缸", "活塞", "气阀", "电磁阀"]),
    ("电缸/伺服", ["电缸", "伺服", "压装电缸", "电子压机", "EDC", "压装", "压机"]),
    ("传感器/检测", ["传感器", "检测", "未检测到", "接近开关", "光电", "光纤", "限位", "不到位", "不在位"]),
    ("电机/驱动", ["电机", "马达", "变频器", "驱动", "转矩", "过热", "过载", "供电异常"]),
    ("通信/网络", ["通信", "通讯", "网络", "总线", "Profi", "DeviceNet", "Ethernet", "IO", "节点", "掉线", "断开"]),
    ("托盘/物流", ["托盘", "积放", "放行", "阻挡", "物流", "传输", "辊道", "传送", "Block"]),
    ("机器人/机械手", ["机器人", "机械手", "Robot", "抓手", "夹爪"]),
    ("液压", ["液压", "油压", "泵", "压力低", "液位"]),
    ("转台/分度", ["转台", "分度", "旋转", "Indexer"]),
    ("工具/刀具", ["工具", "刀具", "磨损", "断裂", "寿命"]),
    ("上位/软件", ["软件", "上位", "HMI", "死机", "卡死", "重启", "超时"]),
    ("其他/未分类", []),  # fallback
])


def classify_alarm(alarm_info: str) -> str:
    """根据关键词自动分类报警信息。"""
    if not alarm_info:
        return "其他/未分类"

    alarm_lower = alarm_info.lower()
    matched_categories = []

    for category, keywords in ALARM_CATEGORIES.items():
        if category == "其他/未分类":
            continue
        for kw in keywords:
            if kw.lower() in alarm_lower:
                matched_categories.append(category)
                break  # 每类只匹配一次

    if matched_categories:
        # 如果匹配多个分类，返回第一个（优先级最高的）
        return matched_categories[0]

    return "其他/未分类"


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


def analyze_category_distribution(data: list[dict]) -> list[tuple]:
    """分析各类报警的分布。"""
    category_counter = Counter()
    category_alarms = defaultdict(list)

    for d in data:
        if d["alarm_info"]:
            cat = classify_alarm(d["alarm_info"])
            category_counter[cat] += 1
            category_alarms[cat].append(d["alarm_info"])

    total = sum(category_counter.values())
    results = []
    for cat, count in category_counter.most_common():
        pct = round(count / total * 100, 1) if total > 0 else 0
        unique_alarms = len(set(category_alarms[cat]))
        results.append((cat, count, pct, unique_alarms))

    return results


def analyze_pareto(data: list[dict]) -> list[dict]:
    """
    帕累托分析：找出占80%故障的少数关键报警。
    """
    alarm_counter = Counter(d["alarm_info"] for d in data if d["alarm_info"])
    total = sum(alarm_counter.values())
    sorted_alarms = alarm_counter.most_common()

    cumulative = 0
    results = []
    for alarm, count in sorted_alarms:
        pct = round(count / total * 100, 1) if total > 0 else 0
        cumulative += pct
        results.append({
            "alarm": alarm,
            "count": count,
            "pct": pct,
            "cumulative": round(cumulative, 1),
        })

    return results


def abc_classify(pareto_results: list[dict]) -> dict:
    """
    ABC 分类：
    - A类：累计占比 0%~80%（关键少数）
    - B类：累计占比 80%~95%
    - C类：累计占比 95%~100%（次要多数）
    """
    abc = {"A": [], "B": [], "C": []}
    for item in pareto_results:
        if item["cumulative"] <= 80:
            abc["A"].append(item)
        elif item["cumulative"] <= 95:
            abc["B"].append(item)
        else:
            abc["C"].append(item)
    return abc


def analyze_category_by_station(data: list[dict]) -> dict:
    """各工位的报警类别分布。"""
    station_cat = defaultdict(lambda: Counter())
    for d in data:
        if d["station"] and d["alarm_info"]:
            cat = classify_alarm(d["alarm_info"])
            station_cat[d["station"]][cat] += 1
    return dict(station_cat)


# ============================================================================
# 报告生成
# ============================================================================

def generate_report(data: list[dict], input_path: str) -> str:
    """生成报警分类与帕累托分析报告。"""
    lines = []
    L = lines.append

    L("# 📊 报警分类与帕累托分析报告")
    L("")
    L(f"**数据文件**：`{Path(input_path).name}`")
    L(f"**生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    L("")
    L("---")
    L("")

    # 数据检查
    unique_alarms = len(set(d["alarm_info"] for d in data if d["alarm_info"]))
    if unique_alarms < 3:
        L(f"## ⚠️ 报警类型过少（{unique_alarms} 种），无需分类分析。")
        return "\n".join(lines)

    # 1. 自动分类结果
    L("## 1. 报警自动分类结果")
    L("")
    L("> 基于关键词规则自动将报警信息归类到以下预定义类别中。")
    L("")
    cat_dist = analyze_category_distribution(data)
    if cat_dist:
        max_count = cat_dist[0][1]
        L("| 类别 | 故障次数 | 占比 | 报警种类数 | 分布图 |")
        L("|------|----------|------|-----------|--------|")
        for cat, count, pct, unique_cnt in cat_dist:
            bar = bar_chart(count, max_count, 20)
            L(f"| **{cat}** | {count} | {pct}% | {unique_cnt} | `{bar}` |")
        L("")

        # 显示分类最多的类别
        top_cat = cat_dist[0]
        L(f"> 🔍 故障最集中于「**{top_cat[0]}**」类别，共 **{top_cat[1]}** 次（占比 {top_cat[2]}%）。")
    L("")

    L("---")
    L("")

    # 2. 帕累托分析
    L("## 2. 帕累托分析（二八原则）")
    L("")
    pareto = analyze_pareto(data)
    total_alarms = len(pareto)

    # 找到累计达到80%的位置
    vital_few_count = 0
    for item in pareto:
        vital_few_count += 1
        if item["cumulative"] >= 80:
            break

    L(f"共有 **{total_alarms}** 种报警类型。前 **{vital_few_count}** 种报警（占 **{round(vital_few_count/total_alarms*100, 1)}%**）"
      f"贡献了约 **80%** 的故障次数。")
    L("")

    L("### 帕累托表（Top 30）")
    L("")
    L("| 排名 | 报警信息 | 次数 | 占比 | 累计占比 | 帕累托条 |")
    L("|------|----------|------|------|----------|----------|")
    max_count = pareto[0]["count"] if pareto else 1
    for i, item in enumerate(pareto[:30], 1):
        bar = bar_chart(item["count"], max_count, 20)
        display = item["alarm"][:45] + "..." if len(item["alarm"]) > 45 else item["alarm"]
        # 标识 ABC 类
        if item["cumulative"] <= 80:
            marker = "🔴 A"
        elif item["cumulative"] <= 95:
            marker = "🟡 B"
        else:
            marker = "🟢 C"
        L(f"| {i} | {display} | **{item['count']}** | {item['pct']}% | {item['cumulative']}% | `{bar}` {marker} |")
    L("")

    # 帕累托文本图
    L("### 帕累托图（文本模拟）")
    L("")
    L("```")
    L("100% ┤")
    cumul = 0
    for i, item in enumerate(pareto[:25]):
        cumul = item["cumulative"]
        bar_len = int(item["pct"] / max(p["pct"] for p in pareto[:25]) * 40) if pareto[:25] else 0
        marker = "█" * bar_len
        L(f" {str(cumul).rjust(5)}% ┤{marker} {item['alarm'][:20]}")
    L("  0% ┴" + "─" * 45)
    L("```")
    L("")

    L("---")
    L("")

    # 3. ABC 分类
    L("## 3. ABC 分类")
    L("")
    abc = abc_classify(pareto)

    total_count = sum(item["count"] for item in pareto)

    for label, items in abc.items():
        item_count = len(items)
        fault_sum = sum(item["count"] for item in items)
        pct_type = round(item_count / total_alarms * 100, 1) if total_alarms > 0 else 0
        pct_fault = round(fault_sum / total_count * 100, 1) if total_count > 0 else 0

        icon = {"A": "🔴", "B": "🟡", "C": "🟢"}[label]
        desc = {"A": "关键少数 — 重点管控对象", "B": "次要关注 — 常规监控", "C": "一般多数 — 记录即可"}[label]

        L(f"### {icon} {label}类 — {desc}")
        L("")
        L(f"| 指标 | 数值 |")
        L(f"|------|------|")
        L(f"| 报警类型数 | **{item_count}** 种 ({pct_type}%) |")
        L(f"| 故障总次数 | **{fault_sum}** 次 ({pct_fault}%) |")
        L("")

        if items and label == "A":
            L("**A类报警详情：**")
            L("")
            L("| 报警信息 | 次数 | 占比 |")
            L("|----------|------|------|")
            for item in items:
                display = item["alarm"][:50] + "..." if len(item["alarm"]) > 50 else item["alarm"]
                L(f"| {display} | **{item['count']}** | {item['pct']}% |")
            L("")
    L("")

    L("---")
    L("")

    # 4. 分类×工位交叉
    L("## 4. 各工位报警类别分布")
    L("")
    station_cat = analyze_category_by_station(data)
    if station_cat and cat_dist:
        categories = [cat for cat, _, _, _ in cat_dist if cat != "其他/未分类"]
        top_categories = categories[:5]  # Top 5 分类

        L("| 工位 | " + " | ".join(top_categories) + " |")
        L("|------|" + "|".join(["------" for _ in top_categories]) + "|")
        for station in sorted(station_cat.keys(), key=lambda s: sum(station_cat[s].values()), reverse=True):
            row_vals = []
            for cat in top_categories:
                val = station_cat[station].get(cat, 0)
                row_vals.append(str(val) if val > 0 else "-")
            L(f"| {station} | " + " | ".join(row_vals) + " |")
        L("")

    L("---")
    L("")
    L("### 💡 建议")
    L("")
    L(f"1. **A类报警**是改进的重中之重，优先成立专项小组攻关。")
    L(f"2. 对「**{cat_dist[0][0] if cat_dist else 'N/A'}**」类别进行根因分析，制定永久对策。")
    L(f"3. 定期更新分类关键词库，提高自动分类准确率。")
    L("")

    L("---")
    L("")
    L(f"*报告由 fault-analysis skill (alarm_classify) 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    L("")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="报警分类与帕累托分析 — 自动分类报警信息并进行帕累托/ABC分析",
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
        output_path = input_path.parent / f"{input_path.stem}_报警分类分析.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"📂 输入文件: {input_path}")
    print(f"📝 输出报告: {output_path}")
    print("⏳ 正在加载数据...")
    data = load_data(str(input_path))
    print(f"   ✓ 加载 {len(data)} 条记录")

    unique_alarms = len(set(d["alarm_info"] for d in data if d["alarm_info"]))
    print(f"   ✓ 共 {unique_alarms} 种报警类型")

    if unique_alarms < 3:
        print("⚠️ 报警类型过少（<3种），分类分析意义有限。")

    print("🔍 正在执行报警分类与帕累托分析...")
    report = generate_report(data, str(input_path))

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"   ✓ 报告已生成: {output_path}")


if __name__ == "__main__":
    main()
