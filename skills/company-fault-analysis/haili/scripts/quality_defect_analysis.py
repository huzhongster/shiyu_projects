#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海力设备质量缺陷分析脚本 (Quality Defect Analysis)
=============================================================
对三台设备的质量检测数据进行 NG 率分析和参数分布分析。

分析维度：
  1. 工序1 壳体压销：压机结果（OK/NG）、判定压力 & 最终压力分布、压力-距离关联
  2. 工序15 整机氦检：氦检结果（合格/不合格）、泄露率分布、氦检压力/腔体压力等参数
  3. 工序18 出荷检测：出荷结果（OK/NG）、各子项参数合格率、噪音/振动/电气参数分布

数据源：
  - 工序1: 使用 "压机数据 (2)" sheet（含压机结果、压力、距离参数）
  - 工序15: 使用默认 sheet（含泄露率、氦检结果、压力参数）
  - 工序18: 使用 "出荷数据 (3)" sheet（含出荷结果和各测试项参数）

用法:
    python quality_defect_analysis.py --input_dir "./data" --output_dir "./data"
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


def load_sheet(filepath: str, sheet_name: str = None) -> tuple[list[str], list[dict]]:
    """加载指定 sheet。"""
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


def bar_chart(value: float, max_value: float, width: int = 25) -> str:
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


# ============================================================================
# 工序1 — 壳体压销质量分析（使用压机数据 sheet）
# ============================================================================

def analyze_pin_press_quality(filepath: str) -> str:
    """分析壳体压销的压机质量数据。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    # 优先使用「压机数据 (2)」，其次「压机数据」
    sheet_name = None
    for sn in wb.sheetnames:
        if "压机数据" in sn:
            sheet_name = sn
            break
    wb.close()

    if not sheet_name:
        return "> ⚠️ 工序1：未找到「压机数据」sheet。\n"

    headers, data = load_sheet(filepath, sheet_name)

    result_col = find_col(headers, "压机结果")
    press_judge_col = find_col(headers, "判定压力")
    dist_judge_col = find_col(headers, "判定距离")
    press_final_col = find_col(headers, "最终压力")
    dist_final_col = find_col(headers, "最终距离")
    ct_col = find_col(headers, "备注-CT", "CT")
    time_col = find_col(headers, "创建时间")

    lines = [
        f"### 🏭 工序1 — 壳体压销质量分析",
        f"",
        f"- **数据源**：`{Path(filepath).name}` → Sheet `{sheet_name}`",
        f"- **数据行数**：{len(data)}",
        f"",
    ]

    # 压机结果统计
    if result_col:
        result_counter = Counter()
        for d in data:
            v = str(d.get(result_col, "")).strip()
            if v:
                result_counter[v] += 1

        if result_counter:
            total = sum(result_counter.values())
            lines.append(f"#### 压机结果统计")
            lines.append(f"")
            lines.append(f"| 结果 | 数量 | 占比 |")
            lines.append(f"|------|------|------|")
            for k, cnt in result_counter.most_common():
                pct = cnt / total * 100
                status = "✅" if k in ("1", "OK", "合格") else "❌"
                lines.append(f"| {status} {k} | {cnt} | {pct:.1f}% |")
            lines.append(f"")

            ng_count = sum(cnt for k, cnt in result_counter.items() if k not in ("1", "OK", "合格"))
            ng_rate = ng_count / total * 100
            lines.append(f"- **NG 率**：{ng_rate:.1f}%（{ng_count}/{total}）")
            lines.append(f"")

    # 判定压力分布
    if press_judge_col:
        press_vals = [safe_float(d.get(press_judge_col)) for d in data]
        press_vals = [v for v in press_vals if v is not None]
        if press_vals:
            lines.append(f"#### 判定压力分布")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 数据点数 | {len(press_vals)} |")
            lines.append(f"| 平均 | {mean(press_vals):.2f} |")
            lines.append(f"| 中位 | {median(press_vals):.2f} |")
            lines.append(f"| 最小 | {min(press_vals):.2f} |")
            lines.append(f"| 最大 | {max(press_vals):.2f} |")
            if len(press_vals) > 1:
                lines.append(f"| 标准差 | {stdev(press_vals):.2f} |")
            lines.append(f"")

    # 最终压力分布
    if press_final_col:
        press_vals = [safe_float(d.get(press_final_col)) for d in data]
        press_vals = [v for v in press_vals if v is not None]
        if press_vals:
            lines.append(f"#### 最终压力分布")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 平均 | {mean(press_vals):.2f} |")
            lines.append(f"| 中位 | {median(press_vals):.2f} |")
            lines.append(f"| 标准差 | {stdev(press_vals):.2f} |" if len(press_vals) > 1 else "")
            lines.append(f"")

    # 最终距离分布
    if dist_final_col:
        dist_vals = [safe_float(d.get(dist_final_col)) for d in data]
        dist_vals = [v for v in dist_vals if v is not None]
        if dist_vals:
            lines.append(f"#### 最终距离分布")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 平均 | {mean(dist_vals):.2f} |")
            lines.append(f"| 中位 | {median(dist_vals):.2f} |")
            lines.append(f"| 标准差 | {stdev(dist_vals):.2f} |" if len(dist_vals) > 1 else "")
            lines.append(f"")

    # NG 与参数关联
    if result_col and press_final_col:
        ng_press = []
        ok_press = []
        for d in data:
            r = str(d.get(result_col, "")).strip()
            p = safe_float(d.get(press_final_col))
            if p is not None:
                if r in ("1", "OK", "合格"):
                    ok_press.append(p)
                else:
                    ng_press.append(p)
        if ok_press and ng_press:
            lines.append(f"#### NG vs OK — 最终压力对比")
            lines.append(f"")
            lines.append(f"| 分组 | 数量 | 平均压力 | 中位压力 |")
            lines.append(f"|------|------|----------|----------|")
            lines.append(f"| ✅ OK | {len(ok_press)} | {mean(ok_press):.2f} | {median(ok_press):.2f} |")
            lines.append(f"| ❌ NG | {len(ng_press)} | {mean(ng_press):.2f} | {median(ng_press):.2f} |")
            lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现（壳体压销）")
    lines.append(f"")
    if result_col:
        ng_count = sum(1 for d in data if str(d.get(result_col, "")).strip() not in ("1", "OK", "合格", ""))
        total = len(data)
        if total > 0:
            lines.append(f"- **NG 率**：{ng_count}/{total} = {ng_count/total*100:.1f}%")
    if press_final_col and dist_final_col:
        lines.append(f"- 压力与距离参数可用于建立**过程控制上下限**，实现异常预警")
    lines.append(f"- 建议：增加压力/距离的工序能力指数（Cpk）监控")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 工序15 — 整机氦检质量分析
# ============================================================================

def analyze_helium_quality(filepath: str) -> str:
    """分析整机氦检质量数据。"""
    headers, data = load_sheet(filepath)

    result_col = find_col(headers, "氦检结果")
    leak_col = find_col(headers, "泄露率")
    press_col = find_col(headers, "氦检压力")
    chamber_col = find_col(headers, "腔体压力")
    drop_col = find_col(headers, "压降压力")
    vacuum_col = find_col(headers, "真空度")
    big_leak_col = find_col(headers, "捡大漏结果")
    fill_col = find_col(headers, "冲氦气压力")
    residual_col = find_col(headers, "残余压力")
    ct_col = find_col(headers, "备注-CT", "CT")
    time_col = find_col(headers, "创建时间")

    lines = [
        f"### 🔬 工序15 — 整机氦检质量分析",
        f"",
        f"- **数据源**：`{Path(filepath).name}`",
        f"- **数据行数**：{len(data)}",
        f"",
    ]

    # 氦检结果
    if result_col:
        result_counter = Counter()
        for d in data:
            v = str(d.get(result_col, "")).strip()
            if v:
                result_counter[v] += 1
        if result_counter:
            total = sum(result_counter.values())
            lines.append(f"#### 氦检结果统计")
            lines.append(f"")
            lines.append(f"| 结果 | 数量 | 占比 | 说明 |")
            lines.append(f"|------|------|------|------|")
            for k, cnt in result_counter.most_common():
                pct = cnt / total * 100
                desc = "✅ 合格" if k == "1" else "❌ 不合格" if k == "2" else "其他"
                lines.append(f"| {k} | {cnt} | {pct:.1f}% | {desc} |")
            lines.append(f"")

            ng_count = sum(cnt for k, cnt in result_counter.items() if k != "1")
            lines.append(f"- **NG 率**：{ng_count}/{total} = {ng_count/total*100:.1f}%")
            lines.append(f"")

    # 泄露率 NG vs OK 对比
    if result_col and leak_col:
        ok_leaks = []
        ng_leaks = []
        for d in data:
            r = str(d.get(result_col, "")).strip()
            v_str = str(d.get(leak_col, "")).strip()
            if v_str:
                try:
                    v = float(v_str)
                    if r == "1":
                        ok_leaks.append(v)
                    elif r == "2":
                        ng_leaks.append(v)
                except ValueError:
                    pass
        if ok_leaks:
            lines.append(f"#### 泄露率 — OK vs NG 对比")
            lines.append(f"")
            lines.append(f"| 分组 | 数量 | 平均泄露率 | 中位泄露率 | 最大泄露率 |")
            lines.append(f"|------|------|-----------|-----------|-----------|")
            lines.append(f"| ✅ 合格 | {len(ok_leaks)} | {mean(ok_leaks):.2e} | {median(ok_leaks):.2e} | {max(ok_leaks):.2e} |")
            if ng_leaks:
                lines.append(f"| ❌ 不合格 | {len(ng_leaks)} | {mean(ng_leaks):.2e} | {median(ng_leaks):.2e} | {max(ng_leaks):.2e} |")
            lines.append(f"")

    # 压力参数分布
    pressure_params = [
        ("氦检压力", press_col),
        ("腔体压力", chamber_col),
        ("压降压力", drop_col),
        ("冲氦气压力", fill_col),
        ("残余压力", residual_col),
    ]
    for name, col in pressure_params:
        if col:
            vals = [safe_float(d.get(col)) for d in data]
            vals = [v for v in vals if v is not None]
            if vals and len(vals) > 3:
                lines.append(f"#### {name}分布")
                lines.append(f"")
                lines.append(f"| 指标 | 数值 |")
                lines.append(f"|------|------|")
                lines.append(f"| 数据点数 | {len(vals)} |")
                lines.append(f"| 平均 | {mean(vals):.3f} |")
                lines.append(f"| 中位 | {median(vals):.3f} |")
                lines.append(f"| 最小 | {min(vals):.3f} |")
                lines.append(f"| 最大 | {max(vals):.3f} |")
                lines.append(f"| 标准差 | {stdev(vals):.3f} |")
                lines.append(f"")

    # 捡大漏结果
    if big_leak_col:
        leak_counter = Counter()
        for d in data:
            v = str(d.get(big_leak_col, "")).strip()
            if v:
                leak_counter[v] += 1
        if leak_counter:
            lines.append(f"#### 捡大漏结果")
            lines.append(f"")
            for k, cnt in leak_counter.most_common():
                pct = cnt / len(data) * 100
                lines.append(f"- {k}: {cnt} ({pct:.1f}%)")
            lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现（整机氦检）")
    lines.append(f"")
    if result_col:
        ng_count = sum(1 for d in data if str(d.get(result_col, "")).strip() == "2")
        lines.append(f"- **NG 率**：{ng_count}/{len(data)} = {ng_count/len(data)*100:.1f}%")
    if ok_leaks and ng_leaks:
        ratio = mean(ng_leaks) / mean(ok_leaks) if mean(ok_leaks) > 0 else float("inf")
        lines.append(f"- **NG 品泄露率是 OK 品的 {ratio:.0f} 倍**，泄露率是核心判别指标")
    lines.append(f"- 压力参数（氦检压力、腔体压力）可监控工艺稳定性")
    lines.append(f"- 建议：对真空度异常（非 5 级）的工件重点追踪")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 工序18 — 出荷检测质量分析（使用出荷数据 sheet）
# ============================================================================

# 工序18 结果列配置：(参数名, 结果列关键词, 判断列关键词)
MOTOR_PARAM_MAP = [
    ("LV互锁电阻", "LV互锁电阻结果", "LV互锁电阻"),
    ("HLV绝缘电阻", "HLV绝缘电阻结果", "HLV绝缘电阻"),
    ("背景噪音", "背景噪音结果", "背景噪音"),
    ("版本号", "版本号结果", "版本号"),
    ("进气方向确认", "进气方向确认结果", "进气方向确认"),
    ("运转方向确认", "运转方向确认结果", "运转方向确认"),
    ("母线电压", "母线电压结果", "母线电压"),
    ("稳态压缩机电流", "稳态压缩机电流结果", "稳态压缩机电流"),
    ("稳态压缩机转速", "稳态压缩机转速结果", "稳态压缩机转速"),
    ("控制器IPM温度", "控制器IPM温度结果", "控制器IPM温度"),
    ("稳态吸气压力", "稳态吸气压力结果", "稳态吸气压力"),
    ("稳态排气压力", "稳态排气压力结果", "稳态排气压力"),
    ("稳态吸气量", "稳态吸气量结果", "稳态吸气量"),
    ("稳态噪音值", "稳态噪音值结果", "稳态噪音值"),
    ("稳态噪音方差", "稳态噪音方差结果", "稳态噪音方差"),
    ("振动X方向", "振动X方向结果", "振动X方向"),
    ("振动Y方向", "振动Y方向判断", "振动Y方向"),
    ("振动Z方向", "振动Z方向判断", "振动Z方向"),
    ("保压吸气压差", "保压吸气压差结果", "保压吸气压差"),
    ("预启动方差", "预启动方差结果", "预启动方差"),
    ("预启动噪音", "预启动噪音结果", "预启动噪音"),
    ("降速方差", "降速方差结果", "降速方差"),
    ("降速噪音", "降速噪音结果", "降速噪音"),
    ("稳态压缩机功率", "稳态压缩机功率结果", "稳态压缩机功率"),
    ("降速压力", "降速压力判断", "降速压力"),
    ("升压时间", "升压时间判断", "升压时间"),
    ("升速噪音", "升速噪音判断", "升速噪音"),
]


def analyze_motor_quality(filepath: str) -> str:
    """分析出荷检测质量数据。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    # 优先使用「出荷数据 (3)」，其次「出荷数据 (2)」「出荷数据」
    sheet_name = None
    for sn in wb.sheetnames:
        if "出荷数据" in sn:
            sheet_name = sn
            break
    wb.close()

    if not sheet_name:
        return "> ⚠️ 工序18：未找到「出荷数据」sheet。\n"

    headers, data = load_sheet(filepath, sheet_name)

    final_result_col = find_col(headers, "出荷结果")
    ct_col = find_col(headers, "备注-CT", "CT")

    lines = [
        f"### 🔊 工序18 — 出荷检测质量分析",
        f"",
        f"- **数据源**：`{Path(filepath).name}` → Sheet `{sheet_name}`",
        f"- **数据行数**：{len(data)}",
        f"",
    ]

    # 出荷结果统计
    if final_result_col:
        result_counter = Counter()
        for d in data:
            v = str(d.get(final_result_col, "")).strip()
            if v:
                result_counter[v] += 1
        if result_counter:
            total = sum(result_counter.values())
            lines.append(f"#### 出荷综合结果")
            lines.append(f"")
            lines.append(f"| 结果 | 数量 | 占比 |")
            lines.append(f"|------|------|------|")
            for k, cnt in result_counter.most_common():
                pct = cnt / total * 100
                status = "✅" if k.upper() == "OK" else "❌"
                lines.append(f"| {status} {k} | {cnt} | {pct:.1f}% |")
            lines.append(f"")

            ng_count = sum(cnt for k, cnt in result_counter.items() if k.upper() == "NG")
            lines.append(f"- **综合 NG 率**：{ng_count}/{total} = {ng_count/total*100:.1f}%")
            lines.append(f"")

    # 各子项参数通过率
    lines.append(f"#### 各测试项通过率")
    lines.append(f"")
    lines.append(f"| 测试项 | 总检测数 | 合格数 | 不合格数 | 合格率 |")
    lines.append(f"|--------|----------|--------|----------|--------|")

    for param_name, result_keyword, _ in MOTOR_PARAM_MAP:
        result_col_found = find_col(headers, result_keyword)
        if result_col_found:
            ok_cnt = 0
            ng_cnt = 0
            for d in data:
                v = str(d.get(result_col_found, "")).strip()
                if v:
                    if v.upper() in ("OK", "1", "合格", "PASS"):
                        ok_cnt += 1
                    elif v.upper() in ("NG", "0", "不合格", "FAIL"):
                        ng_cnt += 1
            total_param = ok_cnt + ng_cnt
            if total_param > 0:
                rate = ok_cnt / total_param * 100
                icon = "✅" if rate >= 99 else "⚠️" if rate >= 95 else "❌"
                lines.append(f"| {icon} {param_name} | {total_param} | {ok_cnt} | {ng_cnt} | {rate:.1f}% |")
    lines.append(f"")

    # 关键噪音/振动参数分布
    key_numeric_params = [
        ("稳态噪音值", "稳态噪音值"),
        ("稳态噪音方差", "稳态噪音方差"),
        ("预启动噪音", "预启动噪音"),
        ("降速噪音", "降速噪音"),
        ("升速噪音", "升速噪音"),
        ("振动X方向", "振动X方向"),
        ("振动Y方向", "振动Y方向"),
        ("振动Z方向", "振动Z方向"),
    ]

    lines.append(f"#### 关键参数分布")
    lines.append(f"")
    for param_name, keyword in key_numeric_params:
        col = find_col(headers, keyword)
        if col:
            vals = [safe_float(d.get(col)) for d in data]
            vals = [v for v in vals if v is not None]
            if vals and len(vals) > 3:
                lines.append(f"**{param_name}**：均值 {mean(vals):.2f} | 中位 {median(vals):.2f} | 标准差 {stdev(vals):.2f} | 范围 [{min(vals):.2f}, {max(vals):.2f}]")
                lines.append(f"")
    lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现（出荷检测）")
    lines.append(f"")
    if final_result_col:
        ng_count = sum(1 for d in data if str(d.get(final_result_col, "")).strip().upper() == "NG")
        total = len(data)
        lines.append(f"- **综合 NG 率**：{ng_count}/{total} = {ng_count/total*100:.1f}%")
    lines.append(f"- 各子项参数合格率反映**工序能力**，低于 95% 的项需重点改善")
    lines.append(f"- 噪音和振动参数可用于建立**统计过程控制（SPC）边界**")
    lines.append(f"- 建议：跟踪各测试项参数的**时间漂移趋势**，提前预警设备老化")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="海力设备质量缺陷分析")
    parser.add_argument("--input_dir", required=True, help="数据目录")
    parser.add_argument("--output_dir", required=True, help="输出报告目录")
    args = parser.parse_args()

    data_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    report_lines = [
        f"# 📋 海力设备质量缺陷分析报告",
        f"",
        f"> **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> **分析目的**：对各设备的质量检测数据进行 NG 率统计和参数分布分析",
        f"",
        f"---",
        f"",
    ]

    # 工序1
    fp1 = data_dir / "工序1壳体压销.xlsx"
    if fp1.exists():
        report_lines.append(f"## 🏭 工序1 — 壳体压销质量分析")
        report_lines.append(f"")
        report_lines.append(analyze_pin_press_quality(str(fp1)))
        report_lines.append(f"---")
        report_lines.append(f"")

    # 工序15
    fp15 = data_dir / "工序15整机氦检.xlsx"
    if fp15.exists():
        report_lines.append(f"## 🔬 工序15 — 整机氦检质量分析")
        report_lines.append(f"")
        report_lines.append(analyze_helium_quality(str(fp15)))
        report_lines.append(f"---")
        report_lines.append(f"")

    # 工序18
    fp18 = data_dir / "工序18出荷-J.xlsx"
    if fp18.exists():
        report_lines.append(f"## 🔊 工序18 — 出荷检测质量分析")
        report_lines.append(f"")
        report_lines.append(analyze_motor_quality(str(fp18)))
        report_lines.append(f"---")
        report_lines.append(f"")

    # 综合建议
    report_lines.append(f"## 💡 综合建议")
    report_lines.append(f"")
    report_lines.append(f"1. **建立 SPC 监控**：对关键参数（压力、泄露率、噪音值）建立统计过程控制图")
    report_lines.append(f"2. **异常预警**：当参数超出 ±3σ 控制限时自动报警")
    report_lines.append(f"3. **NG 关联分析**：分析 NG 品与各参数的关联，找出导致 NG 的主因参数")
    report_lines.append(f"4. **数据追溯**：通过唯一码关联三台设备数据，实现全流程质量追溯")
    report_lines.append(f"5. **未来方向**：接入 PLC 实时数据后，可实现质量参数的实时监控与预测")
    report_lines.append(f"")

    report = "\n".join(report_lines)
    output_path = output_dir / "海力质量缺陷分析报告.md"
    output_path.write_text(report, encoding="utf-8")
    print(f"✅ 质量缺陷分析报告已生成: {output_path}")


if __name__ == "__main__":
    main()
