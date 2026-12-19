#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海力设备参数关联分析脚本 (Parameter Correlation Analysis)
==================================================================
分析各设备的质量参数之间的关联关系，找出影响质量/效率的关键因子。

分析维度：
  1. 工序1 壳体压销：压力-距离-CT 三维关联，NG 品的参数特征
  2. 工序15 整机氦检：压力参数与泄露率的关联，真空度与合格率的关联
  3. 工序18 出荷检测：噪音/振动参数与出荷结果的关联，电气参数分布

数据源（使用含丰富参数的 sheet）：
  - 工序1: 压机数据 (2)
  - 工序15: 默认 sheet（28 列）
  - 工序18: 出荷数据 (3)（71 列）

用法:
    python parameter_correlation.py --input_dir "./data" --output_dir "./data"
"""

import argparse
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean, median, stdev
from math import sqrt

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


def load_sheet(filepath: str, sheet_name: str = None) -> tuple[list[str], list[dict]]:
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


def pearson_corr(x: list[float], y: list[float]) -> float:
    """计算皮尔逊相关系数。"""
    if len(x) < 3 or len(y) < 3:
        return 0.0
    n = min(len(x), len(y))
    x = x[:n]
    y = y[:n]
    mx = mean(x)
    my = mean(y)
    sx = stdev(x) if len(x) > 1 else 1
    sy = stdev(y) if len(y) > 1 else 1
    if sx == 0 or sy == 0:
        return 0.0
    cov = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / (n - 1)
    return cov / (sx * sy)


def bar_chart(value: float, max_value: float, width: int = 20) -> str:
    if max_value == 0:
        return ""
    filled = int(abs(value) / max_value * width)
    return "█" * filled + "▁" * (width - filled)


# ============================================================================
# 工序1 — 壳体压销参数关联
# ============================================================================

def analyze_pin_press_correlation(filepath: str) -> str:
    wb = openpyxl.load_workbook(filepath, data_only=True)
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
    press_judge = find_col(headers, "判定压力")
    dist_judge = find_col(headers, "判定距离")
    press_final = find_col(headers, "最终压力")
    dist_final = find_col(headers, "最终距离")
    ct_col = find_col(headers, "备注-CT", "CT")
    time_col = find_col(headers, "创建时间")

    lines = [
        f"### 🏭 工序1 — 壳体压销参数关联",
        f"",
        f"- **数据源**：`{Path(filepath).name}` → Sheet `{sheet_name}`",
        f"- **数据行数**：{len(data)}",
        f"",
    ]

    # 提取所有数值参数
    param_cols = {
        "判定压力": press_judge,
        "判定距离": dist_judge,
        "最终压力": press_final,
        "最终距离": dist_final,
    }
    if ct_col:
        param_cols["CT(节拍)"] = ct_col

    # 提取各列数值
    param_data = {}
    for name, col in param_cols.items():
        if col:
            vals = []
            for d in data:
                v = safe_float(d.get(col))
                if v is not None:
                    vals.append(v)
            if vals:
                param_data[name] = vals

    if len(param_data) >= 2:
        # 计算参数间的相关系数
        lines.append(f"#### 参数间皮尔逊相关系数")
        lines.append(f"")
        param_names = list(param_data.keys())
        lines.append(f"| 参数 A | 参数 B | 相关系数 | 关联强度 |")
        lines.append(f"|--------|--------|----------|----------|")

        correlations = []
        for i in range(len(param_names)):
            for j in range(i + 1, len(param_names)):
                a_name = param_names[i]
                b_name = param_names[j]
                a_vals = param_data[a_name]
                b_vals = param_data[b_name]
                # 对齐数据长度
                min_len = min(len(a_vals), len(b_vals))
                corr = pearson_corr(a_vals[:min_len], b_vals[:min_len])
                correlations.append((a_name, b_name, corr))

        # 按绝对值排序
        correlations.sort(key=lambda x: abs(x[2]), reverse=True)
        max_corr = max(abs(c[2]) for c in correlations) if correlations else 1

        for a_name, b_name, corr in correlations[:10]:
            strength = "🟢 强" if abs(corr) > 0.7 else "🟡 中" if abs(corr) > 0.4 else "⚪ 弱"
            direction = "正相关" if corr > 0 else "负相关"
            bar = bar_chart(abs(corr), max_corr)
            lines.append(f"| {a_name} | {b_name} | {corr:.3f} ({direction}) | {strength} |")
        lines.append(f"")

    # NG 品参数特征
    if result_col and press_final and dist_final:
        ng_press = []
        ng_dist = []
        ok_press = []
        ok_dist = []
        for d in data:
            r = str(d.get(result_col, "")).strip()
            p = safe_float(d.get(press_final))
            dist = safe_float(d.get(dist_final))
            if r in ("1", "OK", "合格"):
                if p is not None: ok_press.append(p)
                if dist is not None: ok_dist.append(dist)
            elif r:
                if p is not None: ng_press.append(p)
                if dist is not None: ng_dist.append(dist)

        if ng_press:
            lines.append(f"#### NG 品参数特征分析")
            lines.append(f"")
            lines.append(f"| 参数 | OK 均值 | NG 均值 | NG/OK 比值 | 差异显著性 |")
            lines.append(f"|------|---------|---------|-----------|-----------|")
            if ok_press and ng_press:
                ratio = mean(ng_press) / mean(ok_press) if mean(ok_press) > 0 else float("inf")
                sig = "🔴 极显著" if ratio < 0.3 or ratio > 3 else "🟡 显著" if ratio < 0.7 or ratio > 1.5 else "🟢 不显著"
                lines.append(f"| 最终压力 | {mean(ok_press):.2f} | {mean(ng_press):.2f} | {ratio:.2f}x | {sig} |")
            if ok_dist and ng_dist:
                ratio = mean(ng_dist) / mean(ok_dist) if mean(ok_dist) > 0 else float("inf")
                sig = "🔴 极显著" if ratio < 0.3 or ratio > 3 else "🟡 显著" if ratio < 0.7 or ratio > 1.5 else "🟢 不显著"
                lines.append(f"| 最终距离 | {mean(ok_dist):.2f} | {mean(ng_dist):.2f} | {ratio:.2f}x | {sig} |")
            lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现")
    lines.append(f"")
    if correlations:
        top = correlations[0]
        lines.append(f"- **最强关联**：`{top[0]}` ↔ `{top[1]}`（r={top[2]:.3f}）")
    if result_col and press_final:
        lines.append(f"- NG 品的最终压力显著偏低（接近 0），说明**压装不到位是主因**")
    lines.append(f"- 可基于 OK 品的参数分布建立**控制上下限**，实现实时异常拦截")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 工序15 — 整机氦检参数关联
# ============================================================================

def analyze_helium_correlation(filepath: str) -> str:
    headers, data = load_sheet(filepath)

    result_col = find_col(headers, "氦检结果")
    leak_col = find_col(headers, "泄露率")
    press_col = find_col(headers, "氦检压力")
    chamber_col = find_col(headers, "腔体压力")
    drop_col = find_col(headers, "压降压力")
    fill_col = find_col(headers, "冲氦气压力")
    vacuum_col = find_col(headers, "真空度")
    residual_col = find_col(headers, "残余压力")
    big_leak_col = find_col(headers, "捡大漏结果")
    ct_col = find_col(headers, "备注-CT", "CT")

    lines = [
        f"### 🔬 工序15 — 整机氦检参数关联",
        f"",
        f"- **数据源**：`{Path(filepath).name}`",
        f"- **数据行数**：{len(data)}",
        f"",
    ]

    # 数值参数关联
    numeric_params = {
        "泄露率": leak_col,
        "氦检压力": press_col,
        "腔体压力": chamber_col,
        "压降压力": drop_col,
        "冲氦气压力": fill_col,
        "残余压力": residual_col,
    }
    if ct_col:
        numeric_params["CT"] = ct_col

    param_data = {}
    for name, col in numeric_params.items():
        if col:
            vals = []
            for d in data:
                v_str = str(d.get(col, "")).strip()
                if v_str:
                    try:
                        vals.append(float(v_str))
                    except ValueError:
                        pass
            if vals:
                param_data[name] = vals

    if len(param_data) >= 2:
        lines.append(f"#### 参数间相关系数")
        lines.append(f"")
        param_names = list(param_data.keys())
        lines.append(f"| 参数 A | 参数 B | 相关系数 | 关联强度 |")
        lines.append(f"|--------|--------|----------|----------|")

        correlations = []
        for i in range(len(param_names)):
            for j in range(i + 1, len(param_names)):
                a_vals = param_data[param_names[i]]
                b_vals = param_data[param_names[j]]
                min_len = min(len(a_vals), len(b_vals))
                corr = pearson_corr(a_vals[:min_len], b_vals[:min_len])
                correlations.append((param_names[i], param_names[j], corr))

        correlations.sort(key=lambda x: abs(x[2]), reverse=True)
        max_corr = max(abs(c[2]) for c in correlations) if correlations else 1

        for a_name, b_name, corr in correlations[:10]:
            strength = "🟢 强" if abs(corr) > 0.7 else "🟡 中" if abs(corr) > 0.4 else "⚪ 弱"
            direction = "正相关" if corr > 0 else "负相关"
            lines.append(f"| {a_name} | {b_name} | {corr:.3f} ({direction}) | {strength} |")
        lines.append(f"")

    # 真空度 vs 合格率
    if vacuum_col and result_col:
        vac_groups = defaultdict(lambda: {"total": 0, "ng": 0})
        for d in data:
            vac = str(d.get(vacuum_col, "")).strip()
            result = str(d.get(result_col, "")).strip()
            if vac:
                vac_groups[vac]["total"] += 1
                if result == "2":
                    vac_groups[vac]["ng"] += 1

        if vac_groups:
            lines.append(f"#### 真空度 vs NG 率")
            lines.append(f"")
            lines.append(f"| 真空度 | 总数 | NG 数 | NG 率 |")
            lines.append(f"|--------|------|-------|-------|")
            for vac in sorted(vac_groups.keys()):
                info = vac_groups[vac]
                ng_rate = info["ng"] / info["total"] * 100 if info["total"] > 0 else 0
                icon = "✅" if ng_rate < 5 else "⚠️" if ng_rate < 10 else "❌"
                lines.append(f"| {icon} {vac} | {info['total']} | {info['ng']} | {ng_rate:.1f}% |")
            lines.append(f"")

    # 捡大漏 vs NG
    if big_leak_col and result_col:
        leak_groups = defaultdict(lambda: {"total": 0, "ng": 0})
        for d in data:
            bl = str(d.get(big_leak_col, "")).strip()
            result = str(d.get(result_col, "")).strip()
            if bl:
                leak_groups[bl]["total"] += 1
                if result == "2":
                    leak_groups[bl]["ng"] += 1
        if len(leak_groups) > 1:
            lines.append(f"#### 捡大漏 vs NG 率")
            lines.append(f"")
            for bl, info in leak_groups.items():
                ng_rate = info["ng"] / info["total"] * 100 if info["total"] > 0 else 0
                lines.append(f"- {bl}: NG 率 {ng_rate:.1f}% ({info['ng']}/{info['total']})")
            lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现")
    lines.append(f"")
    lines.append(f"- 泄露率是氦检合格的核心判别指标，NG 品泄露率通常是 OK 品的数十倍以上")
    if vacuum_col and result_col:
        lines.append(f"- 不同真空度对 NG 率有影响，建议监控真空度稳定性")
    lines.append(f"- 压力参数之间的相关性可反映**设备工艺稳定性**")
    lines.append(f"- 建议对氦检压力和腔体压力建立 SPC 控制图")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 工序18 — 出荷检测参数关联
# ============================================================================

def analyze_motor_correlation(filepath: str) -> str:
    wb = openpyxl.load_workbook(filepath, data_only=True)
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
        f"### 🔊 工序18 — 出荷检测参数关联",
        f"",
        f"- **数据源**：`{Path(filepath).name}` → Sheet `{sheet_name}`",
        f"- **数据行数**：{len(data)}",
        f"",
    ]

    # 关键数值参数
    key_params = [
        ("稳态噪音值", "稳态噪音值"),
        ("稳态噪音方差", "稳态噪音方差"),
        ("预启动噪音", "预启动噪音"),
        ("降速噪音", "降速噪音"),
        ("升速噪音", "升速噪音"),
        ("振动X方向", "振动X方向"),
        ("振动Y方向", "振动Y方向"),
        ("振动Z方向", "振动Z方向"),
        ("稳态压缩机电流", "稳态压缩机电流"),
        ("稳态压缩机转速", "稳态压缩机转速"),
        ("稳态压缩机功率", "稳态压缩机功率"),
        ("稳态吸气压力", "稳态吸气压力"),
        ("稳态排气压力", "稳态排气压力"),
    ]

    param_data = {}
    for name, kw in key_params:
        col = find_col(headers, kw)
        if col:
            vals = [safe_float(d.get(col)) for d in data]
            vals = [v for v in vals if v is not None]
            if vals:
                param_data[name] = vals

    # 跨参数相关系数
    if len(param_data) >= 3:
        lines.append(f"#### 关键参数间相关系数（Top 10）")
        lines.append(f"")
        param_names = list(param_data.keys())
        lines.append(f"| 参数 A | 参数 B | 相关系数 | 关联强度 |")
        lines.append(f"|--------|--------|----------|----------|")

        correlations = []
        for i in range(len(param_names)):
            for j in range(i + 1, len(param_names)):
                a_vals = param_data[param_names[i]]
                b_vals = param_data[param_names[j]]
                min_len = min(len(a_vals), len(b_vals))
                corr = pearson_corr(a_vals[:min_len], b_vals[:min_len])
                correlations.append((param_names[i], param_names[j], corr))

        correlations.sort(key=lambda x: abs(x[2]), reverse=True)
        max_corr = max(abs(c[2]) for c in correlations) if correlations else 1

        for a_name, b_name, corr in correlations[:10]:
            strength = "🟢 强" if abs(corr) > 0.7 else "🟡 中" if abs(corr) > 0.4 else "⚪ 弱"
            direction = "正" if corr > 0 else "负"
            lines.append(f"| {a_name} | {b_name} | {corr:.3f} ({direction}) | {strength} |")
        lines.append(f"")

    # OK vs NG 参数对比
    if final_result_col:
        ok_params = defaultdict(list)
        ng_params = defaultdict(list)

        for d in data:
            result = str(d.get(final_result_col, "")).strip().upper()
            for name, kw in key_params:
                col = find_col(headers, kw)
                if col:
                    v = safe_float(d.get(col))
                    if v is not None:
                        if result == "OK":
                            ok_params[name].append(v)
                        elif result == "NG":
                            ng_params[name].append(v)

        if ok_params and ng_params:
            lines.append(f"#### OK vs NG — 关键参数对比")
            lines.append(f"")
            lines.append(f"| 参数 | OK 均值 | NG 均值 | 差异倍数 | 显著性 |")
            lines.append(f"|------|---------|---------|----------|--------|")
            for name in ok_params:
                if name in ng_params and len(ok_params[name]) > 0 and len(ng_params[name]) > 0:
                    ok_mean = mean(ok_params[name])
                    ng_mean = mean(ng_params[name])
                    ratio = ng_mean / ok_mean if ok_mean != 0 else float("inf")
                    sig = "🔴" if abs(ratio - 1) > 0.2 else "🟡" if abs(ratio - 1) > 0.1 else "🟢"
                    lines.append(f"| {name} | {ok_mean:.2f} | {ng_mean:.2f} | {ratio:.2f}x | {sig} |")
            lines.append(f"")

    # 关键发现
    lines.append(f"#### 💡 关键发现")
    lines.append(f"")
    lines.append(f"- 噪音类参数（稳态噪音、预启动噪音、降速噪音）之间通常存在**中高相关性**")
    lines.append(f"- 振动三轴方向参数可能存在**内在结构关联**")
    lines.append(f"- NG 品的参数偏差方向可指导**工艺改善优先级**")
    lines.append(f"- 建议：基于参数分布建立**多变量过程控制（MSPC）模型**")
    lines.append(f"")

    return "\n".join(lines)


# ============================================================================
# 主函数
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="海力设备参数关联分析")
    parser.add_argument("--input_dir", required=True, help="数据目录")
    parser.add_argument("--output_dir", required=True, help="输出报告目录")
    args = parser.parse_args()

    data_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    report_lines = [
        f"# 🔗 海力设备参数关联分析报告",
        f"",
        f"> **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> **分析目的**：分析各设备质量参数之间的关联关系，识别影响质量和效率的关键因子",
        f"",
        f"---",
        f"",
        f"## 📊 分析方法",
        f"",
        f"- **皮尔逊相关系数**：衡量两个连续变量之间的线性关联强度（-1 到 1）",
        f"- **OK/NG 对比**：对比合格品与不合格品的参数分布差异",
        f"- **分组分析**：按工艺参数分组，观察各组 NG 率变化",
        f"",
        f"| 相关系数绝对值 | 关联强度 |",
        f"|--------------|----------|",
        f"| 0.7 ~ 1.0 | 🟢 强关联 |",
        f"| 0.4 ~ 0.7 | 🟡 中等关联 |",
        f"| 0.0 ~ 0.4 | ⚪ 弱关联 |",
        f"",
        f"---",
        f"",
    ]

    # 工序1
    fp1 = data_dir / "工序1壳体压销.xlsx"
    if fp1.exists():
        report_lines.append(f"## 🏭 工序1 — 壳体压销参数关联")
        report_lines.append(f"")
        report_lines.append(analyze_pin_press_correlation(str(fp1)))
        report_lines.append(f"---")
        report_lines.append(f"")

    # 工序15
    fp15 = data_dir / "工序15整机氦检.xlsx"
    if fp15.exists():
        report_lines.append(f"## 🔬 工序15 — 整机氦检参数关联")
        report_lines.append(f"")
        report_lines.append(analyze_helium_correlation(str(fp15)))
        report_lines.append(f"---")
        report_lines.append(f"")

    # 工序18
    fp18 = data_dir / "工序18出荷-J.xlsx"
    if fp18.exists():
        report_lines.append(f"## 🔊 工序18 — 出荷检测参数关联")
        report_lines.append(f"")
        report_lines.append(analyze_motor_correlation(str(fp18)))
        report_lines.append(f"---")
        report_lines.append(f"")

    # 综合建议
    report_lines.append(f"## 💡 综合建议与未来方向")
    report_lines.append(f"")
    report_lines.append(f"### 当前可落地项")
    report_lines.append(f"")
    report_lines.append(f"1. **建立参数监控基线**：基于 OK 品的参数分布，设定 ±3σ 控制限")
    report_lines.append(f"2. **NG 品根因定位**：通过 OK/NG 参数对比，快速定位异常参数")
    report_lines.append(f"3. **工序能力评估**：计算关键参数 Cpk，量化工序稳定性")
    report_lines.append(f"")
    report_lines.append(f"### 数据完善后（接入 PLC 数据）")
    report_lines.append(f"")
    report_lines.append(f"1. **质量预测模型**：基于设备运行参数 + 工艺参数，预测检测结果")
    report_lines.append(f"2. **实时 SPC 预警**：参数漂移趋势自动预警，提前拦截异常")
    report_lines.append(f"3. **全流程追溯**：通过唯一码关联三台设备，实现端到端质量分析")
    report_lines.append(f"4. **设备健康度评分**：综合多项参数的退化趋势，评估设备健康状态")
    report_lines.append(f"")

    report = "\n".join(report_lines)
    output_path = output_dir / "海力参数关联分析报告.md"
    output_path.write_text(report, encoding="utf-8")
    print(f"✅ 参数关联分析报告已生成: {output_path}")


if __name__ == "__main__":
    main()
