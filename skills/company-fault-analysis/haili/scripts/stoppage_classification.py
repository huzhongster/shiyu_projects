#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海力设备停机分级分析脚本 (Stoppage Classification Analysis)
================================================================
对三台设备的 CT（节拍）数据进行多级停机分类分析。

核心概念：
  - 理论节拍 (Ideal CT)：设备在无停机/无异常时的标准加工时间
  - 微小停机 (Micro Stoppage)：超过理论节拍但很短的延迟，通常现场不记录
  - 可记录停机 (Recordable Stoppage)：超过 5 分钟的中断，现场通常会记录

分析方法：
  1. 基于各设备理论节拍 + 仓位数量，计算单仓位理论节拍
  2. 对每条记录的 CT 进行分级：正常 / 微小停机 / 短停机 / 中停机 / 重大停机
  3. 统计各级别的次数占比、时间占比
  4. 生成饼图数据（文本 Mermaid 饼图）和时间趋势

设备参数：
  - 工序1 壳体压销：单仓位，理论节拍 25s
  - 工序15 整机氦检：双仓位，单仓位理论节拍 50s
  - 工序18 出荷检测：三仓位，单仓位理论节拍 80s

用法:
    python stoppage_classification.py --input_dir "./data" --output_dir "./data"
"""

import argparse
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, median

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


# ============================================================================
# 设备配置：理论节拍 + 分级阈值
# ============================================================================

# 分级阈值（单位：秒，CT 值）
STATION_CONFIG = {
    "工序1_壳体压销": {
        "file": "工序1壳体压销.xlsx",
        "ideal_ct": 25,       # 单仓位理论节拍
        "chambers": 1,
        "tiers": [
            ("🟢 正常",      0,   25),
            ("🟡 微小停机",  25,  60),    # 25s ~ 1min
            ("🟠 短停机",    60,  180),   # 1min ~ 3min
            ("🔴 中停机",    180, 300),   # 3min ~ 5min
            ("⛔ 重大停机",  300, float("inf")),  # >5min (可记录)
        ],
    },
    "工序15_整机氦检": {
        "file": "工序15整机氦检.xlsx",
        "ideal_ct": 50,       # 单仓位理论节拍 (2仓 x 25s)
        "chambers": 2,
        "tiers": [
            ("🟢 正常",      0,   50),
            ("🟡 微小停机",  50,  120),   # 50s ~ 2min
            ("🟠 短停机",    120, 300),   # 2min ~ 5min
            ("⛔ 重大停机",  300, float("inf")),  # >5min
        ],
    },
    "工序18_出荷检测": {
        "file": "工序18出荷-J.xlsx",
        "ideal_ct": 80,       # 单仓位理论节拍 (3仓 x ~27s, 实际约80s)
        "chambers": 3,
        "tiers": [
            ("🟢 正常",      0,   80),
            ("🟡 微小停机",  80,  120),   # 80s ~ 2min
            ("🟠 短停机",    120, 300),   # 2min ~ 5min
            ("⛔ 重大停机",  300, float("inf")),  # >5min
        ],
    },
}


def load_with_headers(filepath: str, sheet_name: str = None) -> tuple[list[str], list[dict]]:
    """加载 Excel 并返回表头和字典列表。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    if sheet_name:
        ws = wb[sheet_name]
    else:
        ws = wb.active
    headers = [str(c).strip() if c is not None else "" for c in next(ws.iter_rows(min_row=1, max_row=1, values_only=True))]
    data = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        record = {headers[i] if i < len(headers) else f"col_{i}": v for i, v in enumerate(row)}
        data.append(record)
    wb.close()
    return headers, data


def find_col(headers: list[str], *candidates: str) -> str | None:
    for h in headers:
        for c in candidates:
            if c in h:
                return h
    return None


def safe_float(val) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def safe_datetime(val) -> datetime | None:
    if isinstance(val, datetime):
        return val
    if val is None:
        return None
    try:
        from datetime import datetime as dt
        val_str = str(val).strip()
        # Try common formats
        for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"]:
            try:
                return dt.strptime(val_str, fmt)
            except ValueError:
                continue
        return dt.fromisoformat(val_str)
    except (ValueError, TypeError):
        return None


def classify_ct(ct: float, tiers: list[tuple]) -> tuple[str, str, str]:
    """将 CT 值分级，返回 (等级标签, 等级图标, 等级颜色)。"""
    for label, lo, hi in tiers:
        if lo <= ct < hi:
            return label, label.split()[0], label.split()[1] if len(label.split()) > 1 else ""
    return "未知", "❓", ""


def generate_mermaid_pie(title: str, items: list[tuple[str, float]]) -> str:
    """生成 Mermaid 饼图标记。"""
    lines = ["```mermaid", "pie showData", f"    title {title}"]
    for label, val in items:
        if val > 0:
            lines.append(f'    "{label}": {val:.1f}')
    lines.append("```")
    return "\n".join(lines)


def bar_chart(value: float, max_value: float, width: int = 30) -> str:
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


def analyze_station(data_dir: str, station_name: str, config: dict) -> str:
    """对单个设备进行停机分级分析。"""
    filepath = Path(data_dir) / config["file"]
    if not filepath.exists():
        return f"> ⚠️ 文件不存在：{filepath}\n"

    headers, data = load_with_headers(str(filepath))
    ideal_ct = config["ideal_ct"]
    tiers = config["tiers"]

    ct_col = find_col(headers, "备注-CT", "CT", "节拍")
    time_col = find_col(headers, "创建时间", "采集时间", "时间")

    if not ct_col:
        return f"> ⚠️ {station_name}：未找到 CT 列。\n"

    ct_values = []
    timed_data = []
    for d in data:
        v = safe_float(d.get(ct_col))
        if v is not None and v > 0:
            ct_values.append(v)
            if time_col:
                t = safe_datetime(d.get(time_col))
                if t:
                    timed_data.append((t, v))

    if not ct_values:
        return f"> ⚠️ {station_name}：无有效 CT 数据。\n"

    lines = [
        f"### {station_name}",
        f"",
        f"- **数据点数**：{len(ct_values)}",
        f"- **理论节拍**：{ideal_ct}s（{config['chambers']} 仓位）",
        f"- **实际平均 CT**：{mean(ct_values):.1f}s",
        f"- **实际中位 CT**：{median(ct_values):.1f}s",
        f"",
    ]

    # 分级统计
    tier_counts = defaultdict(int)
    tier_ct_sum = defaultdict(float)
    for ct in ct_values:
        label, icon, _ = classify_ct(ct, tiers)
        tier_counts[label] += 1
        tier_ct_sum[label] += ct

    total = len(ct_values)
    total_ct = sum(ct_values)

    # 停机分级表
    lines.append(f"#### 停机分级统计")
    lines.append(f"")
    lines.append(f"| 级别 | 次数 | 次数占比 | 累计时间 | 时间占比 | 平均 CT | 可视化 |")
    lines.append(f"|------|------|----------|----------|----------|---------|--------|")
    max_cnt = max(tier_counts.values()) if tier_counts else 1
    for label, lo, hi in tiers:
        cnt = tier_counts[label]
        ct_sum = tier_ct_sum[label]
        pct_cnt = cnt / total * 100
        pct_time = ct_sum / total_ct * 100 if total_ct > 0 else 0
        avg_ct = ct_sum / cnt if cnt > 0 else 0
        bar = bar_chart(cnt, max_cnt, 25)
        lines.append(f"| {label} | {cnt} | {pct_cnt:.1f}% | {ct_sum:.0f}s ({ct_sum/3600:.1f}h) | {pct_time:.1f}% | {avg_ct:.0f}s | {bar} |")
    lines.append(f"")

    # 微小停机 vs 可记录停机 汇总
    micro_count = tier_counts["🟡 微小停机"] + tier_counts.get("🟠 短停机", 0) + tier_counts.get("🟠 短停机", 0)
    major_count = tier_counts.get("🔴 中停机", 0) + tier_counts.get("⛔ 重大停机", 0)
    normal_count = tier_counts["🟢 正常"]

    # Recalculate properly
    all_stoppage = total - normal_count
    micro_ct = sum(tier_ct_sum.get(t, 0) for t in ["🟡 微小停机", "🟠 短停机"])
    major_ct = sum(tier_ct_sum.get(t, 0) for t in ["🔴 中停机", "⛔ 重大停机"])
    
    # Better: compute from tiers directly
    micro_total = 0
    micro_time = 0.0
    major_total = 0
    major_time = 0.0
    for label, lo, hi in tiers:
        cnt = tier_counts[label]
        ct_sum = tier_ct_sum[label]
        if label == "🟢 正常":
            normal_count = cnt
            normal_time = ct_sum
        elif label in ("🟡 微小停机", "🟠 短停机"):
            micro_total += cnt
            micro_time += ct_sum
        elif label in ("🔴 中停机", "⛔ 重大停机"):
            major_total += cnt
            major_time += ct_sum

    lines.append(f"#### 综合停机概览")
    lines.append(f"")
    lines.append(f"| 分类 | 次数 | 次数占比 | 累计时间 | 时间占比 |")
    lines.append(f"|------|------|----------|----------|----------|")
    lines.append(f"| 🟢 正常生产 | {normal_count} | {normal_count/total*100:.1f}% | {normal_time:.0f}s ({normal_time/3600:.1f}h) | {normal_time/total_ct*100:.1f}% |")
    lines.append(f"| 🟡 微小停机（<5min，通常不记录） | {micro_total} | {micro_total/total*100:.1f}% | {micro_time:.0f}s ({micro_time/3600:.1f}h) | {micro_time/total_ct*100:.1f}% |")
    lines.append(f"| 🔴 可记录停机（≥5min，现场记录） | {major_total} | {major_total/total*100:.1f}% | {major_time:.0f}s ({major_time/3600:.1f}h) | {major_time/total_ct*100:.1f}% |")
    lines.append(f"")

    # Mermaid 饼图 — 次数占比
    pie_items = []
    for label, lo, hi in tiers:
        cnt = tier_counts[label]
        if cnt > 0:
            pie_items.append((label.split(maxsplit=1)[1] if len(label.split()) > 1 else label, cnt))
    lines.append(f"#### 停机级别分布（次数饼图）")
    lines.append(f"")
    lines.append(generate_mermaid_pie(f"{station_name} - 停机次数分布", pie_items))
    lines.append(f"")

    # 时间占比饼图
    pie_items_time = []
    for label, lo, hi in tiers:
        ct_sum = tier_ct_sum[label]
        if ct_sum > 0:
            pie_items_time.append((label.split(maxsplit=1)[1] if len(label.split()) > 1 else label, ct_sum / 3600))
    lines.append(f"#### 停机级别分布（时间占比饼图，单位：小时）")
    lines.append(f"")
    lines.append(generate_mermaid_pie(f"{station_name} - 时间分布", pie_items_time))
    lines.append(f"")

    # 时间趋势：按小时统计各级别数量
    if timed_data:
        timed_data.sort(key=lambda x: x[0])
        lines.append(f"#### 停机时间趋势（按小时汇总）")
        lines.append(f"")
        lines.append(f"**时间范围**：{timed_data[0][0].strftime('%Y-%m-%d %H:%M')} ~ {timed_data[-1][0].strftime('%Y-%m-%d %H:%M')}")
        lines.append(f"")

        # 按小时分组统计各级别
        hour_tiers = defaultdict(lambda: defaultdict(int))
        for t, v in timed_data:
            hk = t.strftime("%Y-%m-%d %H:00")
            label, _, _ = classify_ct(v, tiers)
            # Simplify label
            if "正常" in label:
                tier_short = "正常"
            elif "微小" in label:
                tier_short = "微小停机"
            elif "短停" in label:
                tier_short = "短停机"
            elif "中停" in label:
                tier_short = "中停机"
            elif "重大" in label:
                tier_short = "重大停机"
            else:
                tier_short = "未知"
            hour_tiers[hk][tier_short] += 1

        lines.append(f"| 时段 | 总次数 | 正常 | 微小停机 | 短停机 | 中停机 | 重大停机 | 停机率 |")
        lines.append(f"|------|--------|------|----------|--------|--------|----------|--------|")
        for hk in sorted(hour_tiers.keys())[-20:]:
            hdata = hour_tiers[hk]
            total_h = sum(hdata.values())
            normal_h = hdata.get("正常", 0)
            micro_h = hdata.get("微小停机", 0)
            short_h = hdata.get("短停机", 0)
            mid_h = hdata.get("中停机", 0)
            major_h = hdata.get("重大停机", 0)
            stoppage_rate = (total_h - normal_h) / total_h * 100 if total_h > 0 else 0
            lines.append(f"| {hk} | {total_h} | {normal_h} | {micro_h} | {short_h} | {mid_h} | {major_h} | {stoppage_rate:.1f}% |")
        lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现")
    lines.append(f"")
    stoppage_pct = (total - normal_count) / total * 100
    lines.append(f"- **总停机率**：{stoppage_pct:.1f}%（{total - normal_count}/{total} 次）")
    lines.append(f"- **微小停机占比**：{micro_total}/{total - normal_count} = {micro_total/(total - normal_count)*100 if (total - normal_count) > 0 else 0:.1f}%（通常不记录）")
    lines.append(f"- **可记录停机占比**：{major_total}/{total - normal_count} = {major_total/(total - normal_count)*100 if (total - normal_count) > 0 else 0:.1f}%")
    if micro_total > major_total:
        lines.append(f"- ⚠️ **微小停机远多于可记录停机**，大量生产损失被忽视")
    if micro_time > major_time:
        lines.append(f"- ⚠️ **微小停机累计时间（{micro_time/3600:.1f}h）超过重大停机（{major_time/3600:.1f}h）**，累积效应显著")
    lines.append(f"")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="海力设备停机分级分析")
    parser.add_argument("--input_dir", required=True, help="数据目录，包含三个 Excel 文件")
    parser.add_argument("--output_dir", required=True, help="输出 Markdown 报告目录")
    args = parser.parse_args()

    data_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    report_lines = [
        f"# 🛑 海力设备停机分级分析报告",
        f"",
        f"> **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> **分析目的**：对三台设备的 CT 数据进行多级停机分类，区分微小停机与可记录停机",
        f"",
        f"---",
        f"",
        f"## 📊 分析方法",
        f"",
        f"每条生产记录的 CT（节拍时间）超过设备理论节拍的部分即视为「停机」。",
        f"按超出幅度分为多级：",
        f"",
        f"| 级别 | 说明 | 现场管理特征 |",
        f"|------|------|-------------|",
        f"| 🟢 正常 | CT ≤ 理论节拍 | 正常生产 |",
        f"| 🟡 微小停机 | 超出理论节拍但 < 1~2min | **通常不记录**，但累积损失大 |",
        f"| 🟠 短停机 | 1~5min | 部分记录，影响产能 |",
        f"| 🔴 中停机 | 3~5min | 临界可记录 |",
        f"| ⛔ 重大停机 | >5min | **可记录停机**，现场必须记录原因 |",
        f"",
        f"> ⚠️ 核心洞察：通常现场只记录 5 分钟以上的「可记录停机」，但大量微小停机的累计时间往往超过重大停机。",
        f"",
        f"---",
        f"",
    ]

    # 分析每台设备
    report_lines.append(f"## 🏭 工序1 — 壳体压销停机分级")
    report_lines.append(f"")
    report_lines.append(analyze_station(str(data_dir), "工序1_壳体压销", STATION_CONFIG["工序1_壳体压销"]))
    report_lines.append(f"---")
    report_lines.append(f"")

    report_lines.append(f"## 🔬 工序15 — 整机氦检停机分级")
    report_lines.append(f"")
    report_lines.append(analyze_station(str(data_dir), "工序15_整机氦检", STATION_CONFIG["工序15_整机氦检"]))
    report_lines.append(f"---")
    report_lines.append(f"")

    report_lines.append(f"## 🔊 工序18 — 出荷检测停机分级")
    report_lines.append(f"")
    report_lines.append(analyze_station(str(data_dir), "工序18_出荷检测", STATION_CONFIG["工序18_出荷检测"]))
    report_lines.append(f"---")
    report_lines.append(f"")

    # 横向对比
    report_lines.append(f"## 📊 三台设备横向对比")
    report_lines.append(f"")
    report_lines.append(f"| 设备 | 理论节拍 | 数据量 | 平均 CT | 停机率(次数) | 微小停机率 | 重大停机率 |")
    report_lines.append(f"|------|----------|--------|---------|-------------|-----------|-----------|")
    for name, cfg in STATION_CONFIG.items():
        fp = data_dir / cfg["file"]
        if fp.exists():
            headers, data = load_with_headers(str(fp))
            ct_col = find_col(headers, "备注-CT", "CT", "节拍")
            if ct_col:
                ct_vals = [safe_float(d.get(ct_col)) for d in data]
                ct_vals = [v for v in ct_vals if v is not None and v > 0]
                if ct_vals:
                    tiers = cfg["tiers"]
                    tier_counts = defaultdict(int)
                    for ct in ct_vals:
                        label, _, _ = classify_ct(ct, tiers)
                        tier_counts[label] += 1
                    total = len(ct_vals)
                    normal = tier_counts.get("🟢 正常", 0)
                    micro = sum(tier_counts.get(t, 0) for t in ["🟡 微小停机", "🟠 短停机"])
                    major = sum(tier_counts.get(t, 0) for t in ["🔴 中停机", "⛔ 重大停机"])
                    report_lines.append(
                        f"| {name} | {cfg['ideal_ct']}s | {total} | {mean(ct_vals):.1f}s | "
                        f"{(total-normal)/total*100:.1f}% | {micro/total*100:.1f}% | {major/total*100:.1f}% |"
                    )
    report_lines.append(f"")

    report_lines.append(f"## 💡 综合建议")
    report_lines.append(f"")
    report_lines.append(f"1. **建立微小停机监控**：当前只记录 5 分钟以上的停机，建议增加微小停机（<5min）的自动统计")
    report_lines.append(f"2. **停机原因采集**：建议在采集 CT 数据的同时，采集 PLC 停机故障代码，以便关联分析")
    report_lines.append(f"3. **重点关注**：微小停机累计时间占比高的设备，往往是产能提升的隐藏空间")
    report_lines.append(f"4. **数据完善方向**：争取采集设备 PLC 运行数据（停机代码、运行状态），可做更精准的 OEE 分析")
    report_lines.append(f"")

    report = "\n".join(report_lines)
    output_path = output_dir / "海力停机分级分析报告.md"
    output_path.write_text(report, encoding="utf-8")
    print(f"✅ 停机分级分析报告已生成: {output_path}")


if __name__ == "__main__":
    main()
