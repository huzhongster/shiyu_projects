#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
整机氦检专项分析脚本 (Helium Leak Detection Analysis)
==========================================================
对工序15整机氦检设备的生产数据进行专项深度分析。

分析内容：
  - 泄露率分布与统计
  - 氦检合格率分析
  - 真空度分析
  - 泄露率时间趋势
  - 异常检测

用法:
    python helium_leak_analysis.py --input "./data/工序15整机氦检.xlsx" --output "./data/整机氦检分析报告.md"
"""

import argparse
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
    parser = argparse.ArgumentParser(description="整机氦检专项分析")
    parser.add_argument("--input", required=True, help="工序15整机氦检.xlsx 文件路径")
    parser.add_argument("--output", required=True, help="输出 Markdown 报告路径")
    args = parser.parse_args()

    headers, data = load_with_headers(args.input)

    if not data:
        print("错误: 无有效数据行", file=sys.stderr)
        sys.exit(1)

    leak_col = find_col(headers, "泄露率", "泄漏率")
    result_col = find_col(headers, "氦检结果", "结果")
    vacuum_col = find_col(headers, "真空度")
    time_col = find_col(headers, "创建时间", "时间")
    ct_col = find_col(headers, "备注-CT", "CT")
    model_col = find_col(headers, "机种码", "机种")
    box_col = find_col(headers, "箱号")
    uid_col = find_col(headers, "唯一码")

    lines = [
        f"# 🔬 工序15 — 整机氦检专项分析报告",
        f"",
        f"> **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> **数据文件**：`{Path(args.input).name}`",
        f"> **数据行数**：{len(data)} | **列数**：{len(headers)}",
        f"",
        f"---",
        f"",
    ]

    # 泄露率分析
    if leak_col:
        leak_vals = []
        for d in data:
            v_str = str(d.get(leak_col, "")).strip()
            if v_str:
                try:
                    leak_vals.append(float(v_str))
                except ValueError:
                    pass

        if leak_vals:
            lines.append(f"## 💧 泄露率核心统计")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 检测总数 | {len(leak_vals)} |")
            lines.append(f"| 平均泄露率 | {mean(leak_vals):.3e} mbar·L/s |")
            lines.append(f"| 中位泄露率 | {median(leak_vals):.3e} mbar·L/s |")
            if len(leak_vals) > 1:
                lines.append(f"| 标准差 | {stdev(leak_vals):.3e} mbar·L/s |")
            lines.append(f"| 最小泄露率 | {min(leak_vals):.3e} mbar·L/s |")
            lines.append(f"| 最大泄露率 | {max(leak_vals):.3e} mbar·L/s |")
            lines.append(f"")

            # 泄露率分布
            lines.append(f"### 泄露率区间分布")
            lines.append(f"")
            ranges = [
                ("极低 (< 1e-8)", 0, 1e-8, "🟢"),
                ("低 (1e-8 ~ 5e-8)", 1e-8, 5e-8, "🟢"),
                ("中 (5e-8 ~ 1e-7)", 5e-8, 1e-7, "🟡"),
                ("偏高 (1e-7 ~ 5e-7)", 1e-7, 5e-7, "🟠"),
                ("高 (> 5e-7)", 5e-7, float("inf"), "🔴"),
            ]
            for label, lo, hi, icon in ranges:
                cnt = sum(1 for v in leak_vals if lo <= v < hi)
                pct = cnt / len(leak_vals) * 100
                bar = bar_chart(cnt, len(leak_vals))
                lines.append(f"| {icon} {label} | {cnt} | {pct:.1f}% | {bar} |")
            lines.append(f"")

            # 分布百分位
            sorted_leak = sorted(leak_vals)
            n = len(sorted_leak)
            lines.append(f"### 泄露率分位数")
            lines.append(f"")
            lines.append(f"| 分位数 | 泄露率 |")
            lines.append(f"|--------|--------|")
            for p in [25, 50, 75, 90, 95, 99]:
                idx = int(n * p / 100)
                lines.append(f"| P{p} | {sorted_leak[min(idx, n-1)]:.3e} |")
            lines.append(f"")

    # 氦检结果统计
    if result_col:
        result_counter = Counter()
        for d in data:
            v = str(d.get(result_col, "")).strip()
            if v:
                result_counter[v] += 1

        if result_counter:
            total = sum(result_counter.values())
            lines.append(f"## ✅ 氦检结果统计")
            lines.append(f"")
            lines.append(f"| 结果代码 | 数量 | 占比 | 可视化 |")
            lines.append(f"|----------|------|------|--------|")
            for k, cnt in result_counter.most_common():
                pct = cnt / total * 100
                bar = bar_chart(cnt, total)
                lines.append(f"| {k} | {cnt} | {pct:.1f}% | {bar} |")
            lines.append(f"")

    # 真空度分析
    if vacuum_col:
        vac_vals = [safe_float(d.get(vacuum_col)) for d in data]
        vac_vals = [v for v in vac_vals if v is not None]
        if vac_vals:
            lines.append(f"## 🌡️ 真空度分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 有效数据点 | {len(vac_vals)} |")
            lines.append(f"| 平均真空度 | {mean(vac_vals):.1f} |")
            lines.append(f"| 中位真空度 | {median(vac_vals):.1f} |")
            vac_counter = Counter(int(v) for v in vac_vals)
            lines.append(f"")
            lines.append(f"**真空度分布**：")
            for k, cnt in sorted(vac_counter.items()):
                pct = cnt / len(vac_vals) * 100
                bar = bar_chart(cnt, len(vac_vals))
                lines.append(f"- 真空度 {k}: {cnt} ({pct:.1f}%) {bar}")
            lines.append(f"")

    # 时间趋势
    if time_col and leak_col:
        timed_data = []
        for d in data:
            t = safe_datetime(d.get(time_col))
            v_str = str(d.get(leak_col, "")).strip()
            if t and v_str:
                try:
                    v = float(v_str)
                    timed_data.append((t, v))
                except ValueError:
                    pass

        if timed_data:
            timed_data.sort(key=lambda x: x[0])
            lines.append(f"## 📈 泄露率时间趋势")
            lines.append(f"")
            lines.append(f"**时间范围**：{timed_data[0][0].strftime('%Y-%m-%d %H:%M:%S')} ~ {timed_data[-1][0].strftime('%Y-%m-%d %H:%M:%S')}")
            lines.append(f"")

            hour_groups = defaultdict(list)
            for t, v in timed_data:
                hk = t.strftime("%Y-%m-%d %H:00")
                hour_groups[hk].append(v)

            lines.append(f"### 按小时平均泄露率（最近 20 个时段）")
            lines.append(f"")
            lines.append(f"| 时段 | 平均泄露率 | 最小 | 最大 | 数量 | 趋势 |")
            lines.append(f"|------|-----------|------|------|------|------|")
            for hk in sorted(hour_groups.keys())[-20:]:
                vals = hour_groups[hk]
                avg_v = mean(vals)
                trend = "🟢" if avg_v < 5e-8 else "🟡" if avg_v < 1e-7 else "🔴"
                lines.append(f"| {hk} | {avg_v:.2e} | {min(vals):.2e} | {max(vals):.2e} | {len(vals)} | {trend} |")
            lines.append(f"")

    # 产品信息
    if model_col:
        model_counter = Counter()
        for d in data:
            v = str(d.get(model_col, "")).strip()
            if v:
                model_counter[v] += 1
        if model_counter:
            lines.append(f"## 🏷️ 产品信息")
            lines.append(f"")
            for k, cnt in model_counter.most_common():
                lines.append(f"- 机种 `{k}`：{cnt} 件")
            lines.append(f"")

    # 唯一码统计
    if uid_col:
        uid_vals = set(str(d.get(uid_col, "")).strip() for d in data if d.get(uid_col))
        if uid_vals:
            lines.append(f"## 🔢 产量统计")
            lines.append(f"- 唯一产品数：{len(uid_vals)} 件")
            if ct_col:
                ct_vals2 = [safe_float(d.get(ct_col)) for d in data]
                ct_vals2 = [v for v in ct_vals2 if v is not None]
                if ct_vals2:
                    lines.append(f"- 平均 CT：{mean(ct_vals2):.2f} 秒")
            lines.append(f"")

    # 综合评估
    lines.append(f"## 💡 整机氦检设备综合评估")
    lines.append(f"")
    if leak_col and leak_vals:
        avg_leak = mean(leak_vals)
        high_leak = sum(1 for v in leak_vals if v > 1e-7)
        lines.append(f"- 平均泄露率：{avg_leak:.2e} mbar·L/s")
        lines.append(f"- 高泄露率 (>1e-7) 工件数：{high_leak} ({high_leak/len(leak_vals)*100:.1f}%)")
        if high_leak / len(leak_vals) < 0.05:
            lines.append(f"- 🟢 整体泄露控制良好，高泄露率工件占比在可接受范围")
        else:
            lines.append(f"- 🟠 需关注高泄露率工件，建议排查氦检工艺参数")
    lines.append(f"")

    report = "\n".join(lines)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    print(f"✅ 整机氦检分析报告已生成: {output_path}")


if __name__ == "__main__":
    main()
