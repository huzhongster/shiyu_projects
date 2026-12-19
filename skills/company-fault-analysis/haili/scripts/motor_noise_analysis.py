#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
电机噪音检测专项分析脚本 (Motor Noise Detection Analysis)
===============================================================
对工序18出荷电机噪音检测设备的生产数据进行专项深度分析。

分析内容：
  - CT（节拍）分布与统计
  - 时间趋势（按小时）
  - 停机事件分析
  - 产量统计

用法:
    python motor_noise_analysis.py --input "./data/工序18出荷-J.xlsx" --output "./data/电机噪音分析报告.md"
"""

import argparse
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, median, stdev

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


def load_with_headers(filepath: str) -> tuple[list[str], list[dict]]:
    wb = openpyxl.load_workbook(filepath, data_only=True)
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
        return datetime.fromisoformat(str(val).strip())
    except (ValueError, TypeError):
        return None


def bar_chart(value: float, max_value: float, width: int = 30) -> str:
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


def main():
    parser = argparse.ArgumentParser(description="电机噪音检测专项分析")
    parser.add_argument("--input", required=True, help="工序18出荷-J.xlsx 文件路径")
    parser.add_argument("--output", required=True, help="输出 Markdown 报告路径")
    args = parser.parse_args()

    headers, data = load_with_headers(args.input)

    if not data:
        print("错误: 无有效数据行", file=sys.stderr)
        sys.exit(1)

    ct_col = find_col(headers, "备注-CT", "CT", "节拍")
    time_col = find_col(headers, "采集时间", "创建时间", "时间")
    qty_col = find_col(headers, "产量", "件数", "数量")
    downtime_col = find_col(headers, "停机时间")

    lines = [
        f"# 🔊 工序18 — 出荷电机噪音检测分析报告",
        f"",
        f"> **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> **数据文件**：`{Path(args.input).name}`",
        f"> **数据行数**：{len(data)} | **列数**：{len(headers)}",
        f"",
        f"---",
        f"",
    ]

    # CT 分析
    if ct_col:
        ct_vals = [safe_float(d.get(ct_col)) for d in data]
        ct_vals = [v for v in ct_vals if v is not None]
        if ct_vals:
            lines.append(f"## ⏱️ 节拍（CT）核心统计")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 有效数据点 | {len(ct_vals)} |")
            lines.append(f"| 平均 CT | {mean(ct_vals):.2f} 秒 ({mean(ct_vals)/60:.1f} 分钟) |")
            lines.append(f"| 中位 CT | {median(ct_vals):.2f} 秒 |")
            if len(ct_vals) > 1:
                lines.append(f"| 标准差 | {stdev(ct_vals):.2f} 秒 |")
            lines.append(f"| 最小 CT | {min(ct_vals):.2f} 秒 |")
            lines.append(f"| 最大 CT | {max(ct_vals):.2f} 秒 |")
            lines.append(f"| 极差 | {max(ct_vals) - min(ct_vals):.2f} 秒 |")
            lines.append(f"")

            # CT 分布
            lines.append(f"### CT 区间分布")
            lines.append(f"")
            bins = [
                ("< 200s (快速)", 0, 200, "🟢"),
                ("200-500s", 200, 500, "🟢"),
                ("500-1000s (正常)", 500, 1000, "🟡"),
                ("1000-2000s (偏长)", 1000, 2000, "🟠"),
                ("> 2000s (异常长)", 2000, float("inf"), "🔴"),
            ]
            for label, lo, hi, icon in bins:
                cnt = sum(1 for v in ct_vals if lo <= v < hi)
                pct = cnt / len(ct_vals) * 100
                bar = bar_chart(cnt, len(ct_vals))
                lines.append(f"| {icon} {label} | {cnt} | {pct:.1f}% | {bar} |")
            lines.append(f"")

            sorted_ct = sorted(ct_vals)
            n = len(sorted_ct)
            lines.append(f"### 统计分位数")
            lines.append(f"")
            lines.append(f"| 分位数 | 数值 |")
            lines.append(f"|--------|------|")
            for p in [25, 50, 75, 90, 95]:
                lines.append(f"| P{p} | {sorted_ct[int(n*p/100)]:.2f}s |")
            lines.append(f"")

    # 产量
    if qty_col:
        qty_vals = [safe_float(d.get(qty_col)) for d in data]
        qty_vals = [v for v in qty_vals if v is not None]
        if qty_vals:
            lines.append(f"## 📦 产量统计")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 有产量数据的采集点 | {len(qty_vals)} |")
            lines.append(f"| 总产量 | {sum(qty_vals):.0f} 件 |")
            lines.append(f"| 平均产量/采集点 | {mean(qty_vals):.1f} 件 |")
            lines.append(f"")

    # 停机分析
    if downtime_col:
        dt_vals = [safe_float(d.get(downtime_col)) for d in data]
        dt_vals = [v for v in dt_vals if v is not None]
        if dt_vals:
            lines.append(f"## 🛑 停机事件分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 停机事件数 | {len(dt_vals)} |")
            lines.append(f"| 总停机时间 | {sum(dt_vals):.0f} 秒 ({sum(dt_vals)/3600:.1f} 小时) |")
            lines.append(f"| 平均单次停机 | {mean(dt_vals):.0f} 秒 ({mean(dt_vals)/60:.1f} 分钟) |")
            if len(dt_vals) > 1:
                lines.append(f"| 最长停机 | {max(dt_vals):.0f} 秒 |")
            lines.append(f"")

    # 时间趋势
    if time_col and ct_col:
        timed_data = [(safe_datetime(d.get(time_col)), safe_float(d.get(ct_col))) for d in data]
        timed_data = [(t, v) for t, v in timed_data if t is not None and v is not None]
        if timed_data:
            timed_data.sort(key=lambda x: x[0])
            lines.append(f"## 📈 CT 时间趋势")
            lines.append(f"")
            lines.append(f"**时间范围**：{timed_data[0][0].strftime('%Y-%m-%d %H:%M:%S')} ~ {timed_data[-1][0].strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"")

            hour_groups = defaultdict(list)
            for t, v in timed_data:
                hk = t.strftime("%Y-%m-%d %H:00")
                hour_groups[hk].append(v)

            lines.append(f"### 按小时汇总 CT（最近 20 个时段）")
            lines.append(f"")
            lines.append(f"| 时段 | 平均 CT | 中位 CT | 数量 | 趋势 |")
            lines.append(f"|------|---------|---------|------|------|")
            for hk in sorted(hour_groups.keys())[-20:]:
                vals = hour_groups[hk]
                avg_v = mean(vals)
                trend = "🟢" if avg_v < 500 else "🟡" if avg_v < 1000 else "🟠"
                lines.append(f"| {hk} | {avg_v:.1f}s | {median(vals):.1f}s | {len(vals)} | {trend} |")
            lines.append(f"")

    # 综合评估
    lines.append(f"## 💡 电机噪音检测综合评估")
    lines.append(f"")
    if ct_col and ct_vals:
        avg_ct = mean(ct_vals)
        if avg_ct < 500:
            lines.append(f"- 🟢 **CT 表现**：平均 {avg_ct:.1f}s，处于优良水平")
        elif avg_ct < 1000:
            lines.append(f"- 🟡 **CT 表现**：平均 {avg_ct:.1f}s，处于正常范围")
        else:
            lines.append(f"- 🟠 **CT 表现**：平均 {avg_ct:.1f}s，需关注")
    lines.append(f"")

    report = "\n".join(lines)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    print(f"✅ 电机噪音分析报告已生成: {output_path}")


if __name__ == "__main__":
    main()
