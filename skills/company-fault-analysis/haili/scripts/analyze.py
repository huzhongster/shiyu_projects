#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海力设备全维度综合分析脚本 (Haili Equipment Comprehensive Analysis)
====================================================================
对海力三台设备（壳体压销、整机氦检、电机噪音检测）的生产数据进行全维度分析。

分析维度：
  - 壳体压销 CT（节拍）分布 & 产能趋势
  - 整机氦检泄露率 & 氦检合格率 & 真空度分析
  - 电机噪音检测 CT 趋势 & 停机分析
  - 综合评估 & 改进建议

用法:
    python analyze.py --input "./data" --output "./data/海力故障分析报告.md"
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
    """从 Excel 文件加载数据，返回字典列表。自动识别列名。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    ws = wb.active

    rows = list(ws.iter_rows(min_row=2, values_only=True))
    data = []
    for row in rows:
        record = {}
        for idx, val in enumerate(row):
            record[f"col_{idx}"] = val
        data.append(record)
    wb.close()
    return data


def load_with_headers(filepath: str) -> tuple[list[str], list[dict]]:
    """加载 Excel 并返回表头和字典列表。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    ws = wb.active

    # 读取表头
    headers = []
    for cell in next(ws.iter_rows(min_row=1, max_row=1, values_only=True)):
        headers.append(str(cell).strip() if cell is not None else "")

    rows = list(ws.iter_rows(min_row=2, values_only=True))
    data = []
    for row in rows:
        record = {}
        for idx, val in enumerate(row):
            col_name = headers[idx] if idx < len(headers) else f"col_{idx}"
            record[col_name] = val
        data.append(record)
    wb.close()
    return headers, data



def find_col(headers: list[str], *candidates: str) -> str | None:
    """在表头中查找匹配的列名，返回第一个匹配。"""
    for h in headers:
        hl = h.strip()
        for c in candidates:
            if c in hl:
                return h
    return None


# ============================================================================
# 分析函数 — 通用工具
# ============================================================================

def safe_float(val) -> float | None:
    """安全转为 float。"""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def safe_datetime(val) -> datetime | None:
    """安全转为 datetime。"""
    if isinstance(val, datetime):
        return val
    if val is None:
        return None
    try:
        return datetime.fromisoformat(str(val).strip())
    except (ValueError, TypeError):
        return None


def bar_chart(value: float, max_value: float, width: int = 30) -> str:
    """生成文本柱状图。"""
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


# ============================================================================
# 工序1 — 壳体压销分析
# ============================================================================

def load_rich_sheet(filepath: str) -> tuple[list[str], list[dict]]:
    """加载含丰富参数的数据 sheet（压机数据/出荷数据等）。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    # 优先查找含丰富数据的 sheet
    rich_keywords = ["压机数据", "出荷数据"]
    sheet_name = None
    for sn in wb.sheetnames:
        for kw in rich_keywords:
            if kw in sn:
                sheet_name = sn
                break
        if sheet_name:
            break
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


def analyze_pin_press(filepath: str) -> str:
    """分析壳体压销数据。"""
    headers, data = load_with_headers(filepath)

    # 识别列
    ct_col = find_col(headers, "备注-CT", "CT", "节拍")
    time_col = find_col(headers, "创建时间", "时间", "采集时间")
    downtime_col = find_col(headers, "停机时间")
    qty_col = find_col(headers, "件数", "数量", "产量")

    if not headers:
        return "> ⚠️ 工序1壳体压销：文件为空或无法读取。\n"

    lines = [
        f"## 🏭 工序1 — 壳体压销分析",
        f"",
        f"**文件**：`{Path(filepath).name}` | **数据行数**：{len(data)} | **列数**：{len(headers)}",
        f"**表头**：{', '.join(h for h in headers if h)}",
        f"",
    ]

    # --- 尝试加载压机数据 sheet 获取质量信息 ---
    rich_headers, rich_data = load_rich_sheet(filepath)
    has_rich = len(rich_headers) > len(headers)
    if has_rich:
        lines.append(f"> 📋 已加载压机参数数据：{len(rich_data)} 行，{len(rich_headers)} 列")
        lines.append(f"")

    # CT 分析
    if ct_col:
        ct_values = []
        for d in data:
            v = safe_float(d.get(ct_col))
            if v is not None:
                ct_values.append(v)

        if ct_values:
            lines.append(f"### ⏱️ 节拍（CT）分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 数据点数 | {len(ct_values)} |")
            lines.append(f"| 平均 CT | {mean(ct_values):.2f} 秒 |")
            lines.append(f"| 中位 CT | {median(ct_values):.2f} 秒 |")
            if len(ct_values) > 1:
                lines.append(f"| 标准差 | {stdev(ct_values):.2f} 秒 |")
            lines.append(f"| 最小 CT | {min(ct_values):.2f} 秒 |")
            lines.append(f"| 最大 CT | {max(ct_values):.2f} 秒 |")
            lines.append(f"| 极差 | {max(ct_values) - min(ct_values):.2f} 秒 |")
            lines.append(f"")

            # CT 分布区间
            bins = [
                ("0-500s", 0, 500),
                ("500-1000s", 500, 1000),
                ("1000-2000s", 1000, 2000),
                ("2000-5000s", 2000, 5000),
                (">5000s", 5000, float("inf")),
            ]
            lines.append(f"**CT 分布区间**：")
            lines.append(f"")
            for label, lo, hi in bins:
                cnt = sum(1 for v in ct_values if lo <= v < hi)
                pct = cnt / len(ct_values) * 100
                bar = bar_chart(cnt, len(ct_values))
                lines.append(f"- {label}: {cnt} 次 ({pct:.1f}%) {bar}")
            lines.append(f"")

    # 时间趋势
    if time_col and ct_col:
        timed_data = []
        for d in data:
            t = safe_datetime(d.get(time_col))
            v = safe_float(d.get(ct_col))
            if t and v is not None:
                timed_data.append((t, v))
        if timed_data:
            timed_data.sort(key=lambda x: x[0])
            lines.append(f"### 📈 CT 时间趋势")
            lines.append(f"")
            lines.append(f"**时间范围**：{timed_data[0][0]} ~ {timed_data[-1][0]}")
            lines.append(f"")

            # 按小时分组
            hour_groups = defaultdict(list)
            for t, v in timed_data:
                hour_key = t.strftime("%Y-%m-%d %H:00")
                hour_groups[hour_key].append(v)

            lines.append(f"**按小时平均 CT（最近 20 个时段）**：")
            lines.append(f"")
            lines.append(f"| 时段 | 平均 CT | 数量 |")
            lines.append(f"|------|---------|------|")
            for hk in sorted(hour_groups.keys())[-20:]:
                vals = hour_groups[hk]
                lines.append(f"| {hk} | {mean(vals):.1f}s | {len(vals)} |")
            lines.append(f"")

    # 停机时间
    if downtime_col:
        downtime_vals = []
        for d in data:
            v = safe_float(d.get(downtime_col))
            if v is not None:
                downtime_vals.append(v)
        if downtime_vals:
            lines.append(f"### 🛑 停机分析")
            lines.append(f"")
            lines.append(f"- 停机事件数：{len(downtime_vals)}")
            lines.append(f"- 总停机时间：{sum(downtime_vals):.0f} 秒 ({sum(downtime_vals)/3600:.1f} 小时)")
            lines.append(f"- 平均单次停机：{mean(downtime_vals):.0f} 秒")
            if len(downtime_vals) > 1:
                lines.append(f"- 最长停机：{max(downtime_vals):.0f} 秒")
            lines.append(f"")

    # --- 质量结果（来自压机数据 sheet） ---
    if has_rich:
        result_col = find_col(rich_headers, "压机结果")
        if result_col:
            result_counter = Counter()
            for d in rich_data:
                v = str(d.get(result_col, "")).strip()
                if v:
                    result_counter[v] += 1
            if result_counter:
                total = sum(result_counter.values())
                ng_count = sum(cnt for k, cnt in result_counter.items() if k not in ("1", "OK", "合格"))
                lines.append(f"### ✅ 压机质量结果")
                lines.append(f"")
                lines.append(f"- OK 数：{total - ng_count} | NG 数：{ng_count} | NG 率：{ng_count/total*100:.1f}%")
                lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 工序15 — 整机氦检分析
# ============================================================================

def analyze_helium_leak(filepath: str) -> str:
    """分析整机氦检数据。"""
    headers, data = load_with_headers(filepath)

    if not headers:
        return "> ⚠️ 工序15整机氦检：文件为空或无法读取。\n"

    lines = [
        f"## 🔬 工序15 — 整机氦检分析",
        f"",
        f"**文件**：`{Path(filepath).name}` | **数据行数**：{len(data)} | **列数**：{len(headers)}",
        f"",
    ]

    # 识别关键列
    leak_col = find_col(headers, "泄露率", "泄漏率", "leak")
    result_col = find_col(headers, "氦检结果", "结果", "result")
    vacuum_col = find_col(headers, "真空度")
    time_col = find_col(headers, "创建时间", "时间")
    ct_col = find_col(headers, "备注-CT", "CT")
    model_col = find_col(headers, "机种码", "机种", "型号")
    order_col = find_col(headers, "工单编号", "工单")
    chamber_press_col = find_col(headers, "腔体压力")
    helium_press_col = find_col(headers, "氦检压力")
    fill_press_col = find_col(headers, "冲氦气压力")
    big_leak_col = find_col(headers, "捡大漏结果")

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
            lines.append(f"### 💧 泄露率分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 检测数量 | {len(leak_vals)} |")
            lines.append(f"| 平均泄露率 | {mean(leak_vals):.2e} |")
            lines.append(f"| 中位泄露率 | {median(leak_vals):.2e} |")
            if len(leak_vals) > 1:
                lines.append(f"| 标准差 | {stdev(leak_vals):.2e} |")
            lines.append(f"| 最小泄露率 | {min(leak_vals):.2e} |")
            lines.append(f"| 最大泄露率 | {max(leak_vals):.2e} |")
            lines.append(f"")

            # 泄露率分布
            lines.append(f"**泄露率分布**：")
            lines.append(f"")
            ranges = [
                ("<1e-8", 0, 1e-8),
                ("1e-8 ~ 5e-8", 1e-8, 5e-8),
                ("5e-8 ~ 1e-7", 5e-8, 1e-7),
                ("1e-7 ~ 5e-7", 1e-7, 5e-7),
                (">5e-7", 5e-7, float("inf")),
            ]
            for label, lo, hi in ranges:
                cnt = sum(1 for v in leak_vals if lo <= v < hi)
                pct = cnt / len(leak_vals) * 100
                bar = bar_chart(cnt, len(leak_vals))
                lines.append(f"- {label}: {cnt} ({pct:.1f}%) {bar}")
            lines.append(f"")

    # 氦检结果统计
    if result_col:
        result_counter = Counter()
        for d in data:
            v = str(d.get(result_col, "")).strip()
            if v:
                result_counter[v] += 1

        if result_counter:
            lines.append(f"### ✅ 氦检结果统计")
            lines.append(f"")
            lines.append(f"| 结果 | 数量 | 占比 |")
            lines.append(f"|------|------|------|")
            total = sum(result_counter.values())
            for k, cnt in result_counter.most_common():
                lines.append(f"| {k} | {cnt} | {cnt/total*100:.1f}% |")
            lines.append(f"")

    # 真空度分析
    if vacuum_col:
        vac_vals = []
        for d in data:
            v = safe_float(d.get(vacuum_col))
            if v is not None:
                vac_vals.append(v)
        if vac_vals:
            lines.append(f"### 🌡️ 真空度分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 平均真空度 | {mean(vac_vals):.1f} |")
            lines.append(f"| 中位真空度 | {median(vac_vals):.1f} |")
            vac_counter = Counter(str(int(v)) for v in vac_vals)
            lines.append(f"| 分布 | {dict(vac_counter.most_common())} |")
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
            lines.append(f"### 📈 泄露率时间趋势")
            lines.append(f"")
            lines.append(f"**时间范围**：{timed_data[0][0]} ~ {timed_data[-1][0]}")
            lines.append(f"")

            hour_groups = defaultdict(list)
            for t, v in timed_data:
                hour_key = t.strftime("%Y-%m-%d %H:00")
                hour_groups[hour_key].append(v)

            lines.append(f"**按小时平均泄露率（最近 20 个时段）**：")
            lines.append(f"")
            lines.append(f"| 时段 | 平均泄露率 | 数量 |")
            lines.append(f"|------|-----------|------|")
            for hk in sorted(hour_groups.keys())[-20:]:
                vals = hour_groups[hk]
                lines.append(f"| {hk} | {mean(vals):.2e} | {len(vals)} |")
            lines.append(f"")

    # 腔体压力 & 氦检压力 分布
    for pname, pcol in [("腔体压力", chamber_press_col), ("氦检压力", helium_press_col), ("冲氦气压力", fill_press_col)]:
        if pcol:
            pvals = [safe_float(d.get(pcol)) for d in data]
            pvals = [v for v in pvals if v is not None]
            if pvals and len(pvals) > 3:
                lines.append(f"### 📊 {pname}分析")
                lines.append(f"")
                lines.append(f"| 指标 | 数值 |")
                lines.append(f"|------|------|")
                lines.append(f"| 平均 | {mean(pvals):.3f} |")
                lines.append(f"| 中位 | {median(pvals):.3f} |")
                lines.append(f"| 最小 | {min(pvals):.3f} |")
                lines.append(f"| 最大 | {max(pvals):.3f} |")
                lines.append(f"| 标准差 | {stdev(pvals):.3f} |")
                lines.append(f"")

    # 捡大漏结果
    if big_leak_col:
        bl_counter = Counter()
        for d in data:
            v = str(d.get(big_leak_col, "")).strip()
            if v:
                bl_counter[v] += 1
        if bl_counter:
            lines.append(f"### 🔍 捡大漏结果")
            for k, cnt in bl_counter.most_common():
                lines.append(f"- {k}: {cnt} ({cnt/len(data)*100:.1f}%)")
            lines.append(f"")

    # 工序名称
    process_col = find_col(headers, "工序名称")
    if process_col:
        process_vals = Counter()
        for d in data:
            v = str(d.get(process_col, "")).strip()
            if v:
                process_vals[v] += 1
        if process_vals:
            lines.append(f"### 🏷️ 工序信息")
            for k, cnt in process_vals.most_common():
                lines.append(f"- {k}: {cnt} 条")
            lines.append(f"")

    # 唯一码统计
    uid_col = find_col(headers, "唯一码")
    if uid_col:
        uid_vals = set()
        for d in data:
            v = str(d.get(uid_col, "")).strip()
            if v:
                uid_vals.add(v)
        if uid_vals:
            lines.append(f"### 🔢 产量统计")
            lines.append(f"- 唯一产品数：{len(uid_vals)} 个")
            if ct_col:
                ct_vals2 = [safe_float(d.get(ct_col)) for d in data if safe_float(d.get(ct_col)) is not None]
                if ct_vals2:
                    lines.append(f"- 平均 CT：{mean(ct_vals2):.2f} 秒")
            lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 工序18 — 出荷电机噪音检测分析
# ============================================================================

def analyze_motor_noise(filepath: str) -> str:
    """分析电机噪音检测数据。"""
    headers, data = load_with_headers(filepath)

    if not headers:
        return "> ⚠️ 工序18出荷电机噪音：文件为空或无法读取。\n"

    lines = [
        f"## 🔊 工序18 — 出荷电机噪音检测分析",
        f"",
        f"**文件**：`{Path(filepath).name}` | **数据行数**：{len(data)} | **列数**：{len(headers)}",
        f"",
    ]

    # --- 尝试加载出荷数据 sheet 获取质量信息 ---
    rich_headers, rich_data = load_rich_sheet(filepath)
    has_rich = len(rich_headers) > len(headers)
    if has_rich:
        lines.append(f"> 📋 已加载出荷检测参数数据：{len(rich_data)} 行，{len(rich_headers)} 列")
        lines.append(f"")

    ct_col = find_col(headers, "备注-CT", "CT", "节拍")
    time_col = find_col(headers, "采集时间", "创建时间", "时间")
    qty_col = find_col(headers, "产量", "件数", "数量")
    downtime_col = find_col(headers, "停机时间")

    # CT 分析
    if ct_col:
        ct_values = [safe_float(d.get(ct_col)) for d in data]
        ct_values = [v for v in ct_values if v is not None]

        if ct_values:
            lines.append(f"### ⏱️ 节拍（CT）分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 数据点数 | {len(ct_values)} |")
            lines.append(f"| 平均 CT | {mean(ct_values):.2f} 秒 |")
            lines.append(f"| 中位 CT | {median(ct_values):.2f} 秒 |")
            if len(ct_values) > 1:
                lines.append(f"| 标准差 | {stdev(ct_values):.2f} 秒 |")
            lines.append(f"| 最小 CT | {min(ct_values):.2f} 秒 |")
            lines.append(f"| 最大 CT | {max(ct_values):.2f} 秒 |")
            lines.append(f"| 极差 | {max(ct_values) - min(ct_values):.2f} 秒 |")
            lines.append(f"")

            # CT 分布区间
            bins = [
                ("0-200s", 0, 200),
                ("200-500s", 200, 500),
                ("500-1000s", 500, 1000),
                ("1000-2000s", 1000, 2000),
                (">2000s", 2000, float("inf")),
            ]
            lines.append(f"**CT 分布区间**：")
            lines.append(f"")
            for label, lo, hi in bins:
                cnt = sum(1 for v in ct_values if lo <= v < hi)
                pct = cnt / len(ct_values) * 100
                bar = bar_chart(cnt, len(ct_values))
                lines.append(f"- {label}: {cnt} 次 ({pct:.1f}%) {bar}")
            lines.append(f"")

    # 产量
    if qty_col:
        qty_vals = [safe_float(d.get(qty_col)) for d in data]
        qty_vals = [v for v in qty_vals if v is not None]
        if qty_vals:
            lines.append(f"### 📦 产量统计")
            lines.append(f"")
            lines.append(f"- 记录产量数据点：{len(qty_vals)}")
            lines.append(f"- 总产量：{sum(qty_vals):.0f} 件")
            lines.append(f"- 平均单次产量：{mean(qty_vals):.1f} 件")
            lines.append(f"")

    # 停机分析
    if downtime_col:
        dt_vals = [safe_float(d.get(downtime_col)) for d in data]
        dt_vals = [v for v in dt_vals if v is not None]
        if dt_vals:
            lines.append(f"### 🛑 停机分析")
            lines.append(f"")
            lines.append(f"- 停机事件数：{len(dt_vals)}")
            lines.append(f"- 总停机时间：{sum(dt_vals):.0f} 秒 ({sum(dt_vals)/3600:.1f} 小时)")
            lines.append(f"- 平均单次停机：{mean(dt_vals):.0f} 秒")
            if len(dt_vals) > 1:
                lines.append(f"- 最长停机：{max(dt_vals):.0f} 秒")
            lines.append(f"")

    # --- 质量结果（来自出荷数据 sheet） ---
    if has_rich:
        final_result_col = find_col(rich_headers, "出荷结果")
        if final_result_col:
            result_counter = Counter()
            for d in rich_data:
                v = str(d.get(final_result_col, "")).strip()
                if v:
                    result_counter[v] += 1
            if result_counter:
                total = sum(result_counter.values())
                ng_count = sum(cnt for k, cnt in result_counter.items() if k.upper() == "NG")
                lines.append(f"### ✅ 出荷质量结果")
                lines.append(f"")
                lines.append(f"- OK 数：{total - ng_count} | NG 数：{ng_count} | NG 率：{ng_count/total*100:.1f}%")
                lines.append(f"")

        # 关键参数摘要
        for pname in ["稳态噪音值", "稳态噪音方差", "稳态压缩机电流", "稳态压缩机功率"]:
            pcol = find_col(rich_headers, pname)
            if pcol:
                pvals = [safe_float(d.get(pcol)) for d in rich_data]
                pvals = [v for v in pvals if v is not None]
                if pvals and len(pvals) > 3:
                    lines.append(f"- {pname}：均值 {mean(pvals):.2f} | 中位 {median(pvals):.2f} | σ {stdev(pvals):.2f}")
        if has_rich:
            lines.append(f"")

    # 时间趋势
    if time_col and ct_col:
        timed_data = []
        for d in data:
            t = safe_datetime(d.get(time_col))
            v = safe_float(d.get(ct_col))
            if t and v is not None:
                timed_data.append((t, v))
        if timed_data:
            timed_data.sort(key=lambda x: x[0])
            lines.append(f"### 📈 CT 时间趋势")
            lines.append(f"")
            lines.append(f"**时间范围**：{timed_data[0][0]} ~ {timed_data[-1][0]}")
            lines.append(f"")

            hour_groups = defaultdict(list)
            for t, v in timed_data:
                hour_key = t.strftime("%Y-%m-%d %H:00")
                hour_groups[hour_key].append(v)

            lines.append(f"**按小时平均 CT（最近 20 个时段）**：")
            lines.append(f"")
            lines.append(f"| 时段 | 平均 CT | 数量 |")
            lines.append(f"|------|---------|------|")
            for hk in sorted(hour_groups.keys())[-20:]:
                vals = hour_groups[hk]
                lines.append(f"| {hk} | {mean(vals):.1f}s | {len(vals)} |")
            lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 综合评估
# ============================================================================

def generate_summary(pin_press_file: str, helium_file: str, motor_file: str) -> str:
    """生成三台设备的综合评估。"""
    lines = [
        f"# 🔧 海力设备综合分析报告",
        f"",
        f"> **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> **分析范围**：工序1壳体压销 + 工序15整机氦检 + 工序18出荷电机噪音检测",
        f"",
        f"---",
        f"",
        f"## 📊 综合概览",
        f"",
        f"| 工序 | 设备 | 数据文件 | 数据量 |",
        f"|------|------|----------|--------|",
    ]

    for label, equip_name, fpath in [
        ("工序1", "壳体压销机", pin_press_file),
        ("工序15", "整机氦检设备", helium_file),
        ("工序18", "电机噪音检测", motor_file),
    ]:
        if Path(fpath).exists():
            _, data = load_with_headers(fpath)
            lines.append(f"| {label} | {equip_name} | `{Path(fpath).name}` | {len(data)} 行 |")
        else:
            lines.append(f"| {label} | {equip_name} | `{Path(fpath).name}` | ❌ 缺失 |")

    lines.append(f"")
    lines.append(f"---")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 主入口
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="海力设备全维度综合分析")
    parser.add_argument("--input", required=True, help="数据文件目录路径（包含三个 Excel 文件）")
    parser.add_argument("--output", required=True, help="输出 Markdown 报告路径")
    args = parser.parse_args()

    input_dir = Path(args.input)
    if not input_dir.is_dir():
        print(f"错误: {args.input} 不是一个目录", file=sys.stderr)
        sys.exit(1)

    pin_press_file = input_dir / "工序1壳体压销.xlsx"
    helium_file = input_dir / "工序15整机氦检.xlsx"
    motor_file = input_dir / "工序18出荷-J.xlsx"

    # 收集所有报告章节
    sections = []

    # 综合概览
    sections.append(generate_summary(str(pin_press_file), str(helium_file), str(motor_file)))

    # 工序1 — 壳体压销
    if pin_press_file.exists():
        sections.append(analyze_pin_press(str(pin_press_file)))
        sections.append("\n---\n")
    else:
        sections.append(f"> ⚠️ 工序1壳体压销文件缺失：`{pin_press_file}`\n")

    # 工序15 — 整机氦检
    if helium_file.exists():
        sections.append(analyze_helium_leak(str(helium_file)))
        sections.append("\n---\n")
    else:
        sections.append(f"> ⚠️ 工序15整机氦检文件缺失：`{helium_file}`\n")

    # 工序18 — 电机噪音检测
    if motor_file.exists():
        sections.append(analyze_motor_noise(str(motor_file)))
        sections.append("\n---\n")
    else:
        sections.append(f"> ⚠️ 工序18电机噪音检测文件缺失：`{motor_file}`\n")

    # 综合建议
    sections.append(f"## � 停机分级概览")
    sections.append(f"")
    sections.append(f"> 基于各设备理论节拍，对 CT 数据进行多级停机分类。详见[停机分级分析报告](./海力停机分级分析报告.md)。")
    sections.append(f"")
    sections.append(f"| 设备 | 理论节拍 | 仓位 | 微小停机阈值 | 可记录停机阈值 |")
    sections.append(f"|------|----------|------|-------------|---------------|")
    sections.append(f"| 壳体压销 | 25s | 1 | 25~300s | >300s (5min) |")
    sections.append(f"| 整机氦检 | 50s | 2 | 50~300s | >300s (5min) |")
    sections.append(f"| 出荷检测 | 80s | 3 | 80~300s | >300s (5min) |")
    sections.append(f"")
    sections.append(f"---")
    sections.append(f"")
    sections.append(f"## 💡 综合建议与注意事项")
    sections.append(f"")
    sections.append(f"1. **停机分级管理**：区分微小停机（<5min，现场不记录）和可记录停机（≥5min），关注微小停机的累积损失")
    sections.append(f"2. **质量 SPC 监控**：基于 OK 品参数分布建立控制限，实现异常实时预警")
    sections.append(f"3. **氦检质量管理**：持续监控泄露率趋势，关注压力参数的工艺稳定性")
    sections.append(f"4. **参数关联分析**：利用皮尔逊相关系数找出影响 NG 的关键参数，指导工艺改善")
    sections.append(f"5. **数据完善方向**：争取接入 PLC 运行数据（停机代码、设备状态），可做更精准的 OEE 分析和预测性维护")
    sections.append(f"")

    report = "\n".join(sections)

    # 写入输出文件
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")

    print(f"✅ 海力综合分析报告已生成: {output_path}")
    print(f"   文件大小: {output_path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
