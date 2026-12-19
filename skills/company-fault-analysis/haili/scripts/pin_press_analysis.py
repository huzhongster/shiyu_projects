#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
壳体压销专项深度分析脚本 (Pin Pressing Deep Analysis)
============================================================
对工序1壳体压销设备的生产数据进行多维度深度分析。

分析内容：
  1. CT（节拍）多级区间分布（基于设计CT=25s的精细分段）
  2. 压机参数（压力、位移、温度）分布与统计
  3. CT 与压装参数的交叉关联分析
  4. 压装质量（OK/NG）分析及NG根因定位
  5. 时间趋势分析（CT & 质量参数按小时/按天）
  6. 深度根因分析与异常挖掘
  7. 改善建议（短期/中期/长期）
  8. 预期收益评估（CT优化 + 质量提升）

数据源：
  - 基础 Sheet（自动检测）：备注-CT, 创建时间, 停机时间, 件数
  - 压机数据 Sheet（自动检测含"压机数据"的sheet）：压机结果, 最终压力/位移/温度, 判定压力/距离等

用法:
    python pin_press_analysis.py --input "./data/工序1壳体压销.xlsx" --output "./data/壳体压销分析报告.md"
"""

import argparse
import sys
from collections import defaultdict
from datetime import datetime
from math import sqrt
from pathlib import Path
from statistics import mean, median, stdev

try:
    import openpyxl
except ImportError:
    print("错误: 需要安装 openpyxl 库。请运行: pip install openpyxl")
    sys.exit(1)


# ============================================================================
# 设备配置
# ============================================================================
DESIGN_CT = 25          # 设计节拍（秒）
CHAMBERS = 1            # 仓位数量

# CT 多级区间 — 基于设计节拍 25s 的精细分段
CT_BINS = [
    ("🟢 < 25s (≤设计节拍)",   0,      25,     "正常设计节拍内"),
    ("🟢 25-60s (正常波动)",     25,     60,     "1分钟内正常波动"),
    ("🟡 60-300s (微小延迟)",    60,     300,    "1~5分钟，通常不记录"),
    ("🟠 300-600s (短停)",       300,    600,    "5~10分钟，可记录边缘"),
    ("🔴 600-900s (中停A)",      600,    900,    "10~15分钟，需关注"),
    ("🔴 900-1800s (中停B)",     900,    1800,   "15~30分钟，需关注"),
    ("⛔ 1800-3600s (长停)",     1800,   3600,   "30~60分钟，影响产能"),
    ("⛔ > 3600s (重大停机)",    3600,   float("inf"), ">1小时，严重影响产能"),
]

# 理论产能基准
HOURLY_TARGET = 3600 / DESIGN_CT  # ≈ 144 pcs/h


# ============================================================================
# 工具函数
# ============================================================================

def load_with_headers(filepath: str, sheet_name: str = None) -> tuple:
    """加载 Excel 指定 sheet 并返回 (表头列表, 行字典列表)。"""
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


def find_col(headers: list, *candidates: str) -> str or None:
    """模糊匹配列名。"""
    for h in headers:
        for c in candidates:
            if c in h:
                return h
    return None


def safe_float(val) -> float or None:
    """安全转换为 float。"""
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def safe_datetime(val) -> datetime or None:
    """安全转换为 datetime。"""
    if isinstance(val, datetime):
        return val
    if val is None:
        return None
    try:
        return datetime.fromisoformat(str(val).strip())
    except (ValueError, TypeError):
        return None


def bar_chart(value: float, max_value: float, width: int = 30) -> str:
    """ASCII 柱状图。"""
    if max_value == 0:
        return ""
    filled = int(value / max_value * width)
    return "█" * filled + "▁" * (width - filled)


def pearson_corr(x: list, y: list) -> float:
    """计算皮尔逊相关系数。"""
    if len(x) < 3:
        return 0.0
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    mx, my = mean(x), mean(y)
    sx = stdev(x) if len(x) > 1 else 1
    sy = stdev(y) if len(y) > 1 else 1
    if sx == 0 or sy == 0:
        return 0.0
    cov = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / (n - 1)
    return cov / (sx * sy)


def classify_corr(r: float) -> str:
    """相关系数分级。"""
    ar = abs(r)
    if ar >= 0.7:
        return "🟢 强"
    elif ar >= 0.4:
        return "🟡 中等"
    else:
        return "⚪ 弱"


def find_rich_sheet(filepath: str, keyword: str) -> str or None:
    """在 Excel 中查找包含指定关键词的 sheet 名称。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    for sn in wb.sheetnames:
        if keyword in sn:
            wb.close()
            return sn
    wb.close()
    return None


# ============================================================================
# 主分析逻辑
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="壳体压销专项深度分析")
    parser.add_argument("--input", required=True, help="工序1壳体压销.xlsx 文件路径")
    parser.add_argument("--output", required=True, help="输出 Markdown 报告路径")
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"错误: 文件不存在: {input_path}", file=sys.stderr)
        sys.exit(1)

    # ── 1. 加载基础 Sheet ──
    headers_base, data_base = load_with_headers(str(input_path))
    ct_col = find_col(headers_base, "备注-CT", "CT", "节拍")
    time_col = find_col(headers_base, "创建时间", "时间")
    downtime_col = find_col(headers_base, "停机时间")
    qty_col = find_col(headers_base, "件数", "数量")

    # ── 2. 加载压机数据 Rich Sheet ──
    rich_sheet = find_rich_sheet(str(input_path), "压机数据")
    headers_rich, data_rich = None, None
    press_result_col = press_final_col = dist_final_col = temp_final_col = None
    press_judge_col = dist_judge_col = rich_ct_col = rich_time_col = None
    if rich_sheet:
        headers_rich, data_rich = load_with_headers(str(input_path), rich_sheet)
        press_result_col = find_col(headers_rich, "压机结果")
        press_final_col = find_col(headers_rich, "最终压力")
        dist_final_col = find_col(headers_rich, "最终位移")
        temp_final_col = find_col(headers_rich, "最终温度")
        press_judge_col = find_col(headers_rich, "判定压力")
        dist_judge_col = find_col(headers_rich, "判定距离")
        rich_ct_col = find_col(headers_rich, "备注-CT", "CT", "节拍")
        rich_time_col = find_col(headers_rich, "创建时间", "时间")

    # ====================================================================
    # 报告开始
    # ====================================================================
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    lines = [
        f"# 🏭 工序1 — 壳体压销深度分析报告",
        f"",
        f"> **生成时间**：{now_str}",
        f"> **数据文件**：`{input_path.name}`",
        f"> **基础数据行数**：{len(data_base)} | **基础列数**：{len(headers_base)}",
        f"> **设计节拍**：{DESIGN_CT}s | **仓位**：{CHAMBERS} | **理论产能**：{HOURLY_TARGET:.0f} pcs/h",
    ]
    if rich_sheet:
        lines.append(f"> **压机参数 Sheet**：`{rich_sheet}` | **丰富数据行数**：{len(data_rich)} | **列数**：{len(headers_rich)}")
    lines.extend(["", "---", ""])

    # ====================================================================
    # 第一部分：CT 节拍分析（精细分段）
    # ====================================================================
    ct_vals_all = []
    ct_mean_val = ct_median_val = 0
    if ct_col:
        ct_vals_raw = [safe_float(d.get(ct_col)) for d in data_base]
        ct_vals_all = [v for v in ct_vals_raw if v is not None and v > 0]
        if ct_vals_all:
            n = len(ct_vals_all)
            sorted_ct = sorted(ct_vals_all)
            ct_mean_val = mean(ct_vals_all)
            ct_median_val = median(ct_vals_all)
            ct_std = stdev(ct_vals_all) if n > 1 else 0

            lines.append(f"## ⏱️ 一、节拍（CT）核心统计")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 | 说明 |")
            lines.append(f"|------|------|------|")
            lines.append(f"| 有效数据点 | {n} | — |")
            lines.append(f"| 平均 CT | {ct_mean_val:.2f}s ({ct_mean_val/60:.1f}min) | 理论 {DESIGN_CT}s，偏差 {ct_mean_val - DESIGN_CT:+.1f}s |")
            lines.append(f"| 中位 CT | {ct_median_val:.2f}s | 50% 数据点 ≤ 此值 |")
            lines.append(f"| 标准差 | {ct_std:.2f}s | 波动程度 |")
            lines.append(f"| 最小 CT | {min(ct_vals_all):.2f}s | — |")
            lines.append(f"| 最大 CT | {max(ct_vals_all):.2f}s ({max(ct_vals_all)/60:.1f}min) | 最长单次节拍 |")
            lines.append(f"| 极差 | {max(ct_vals_all) - min(ct_vals_all):.2f}s | — |")
            cv = ct_std/ct_mean_val*100 if ct_mean_val > 0 else 0
            cv_label = "🟢 稳定" if cv < 30 else ("🟡 一般" if cv < 60 else "🔴 波动大")
            lines.append(f"| 变异系数 CV | {cv:.1f}% | {cv_label} |")
            lines.append(f"")

            # ── CT 多级区间分布 ──
            lines.append(f"### 📊 CT 多级区间分布（基于设计节拍 {DESIGN_CT}s）")
            lines.append(f"")
            lines.append(f"| 区间 | 次数 | 占比 | 累计占比 | 可视化 | 解读 |")
            lines.append(f"|------|------|------|----------|--------|------|")
            cumulative = 0
            max_cnt = n
            for icon_label, lo, hi, desc in CT_BINS:
                cnt = sum(1 for v in ct_vals_all if lo <= v < hi)
                pct = cnt / max_cnt * 100
                cumulative += pct
                bar = bar_chart(cnt, max_cnt, 25)
                lines.append(f"| {icon_label} | {cnt} | {pct:.1f}% | {cumulative:.1f}% | {bar} | {desc} |")
            lines.append(f"")

            # ── 统计分位数 ──
            lines.append(f"### 📈 统计分布（分位数）")
            lines.append(f"")
            lines.append(f"| 分位数 | 数值 | 解读 |")
            lines.append(f"|--------|------|------|")
            for p in [10, 25, 50, 75, 90, 95, 99]:
                idx = min(int(n * p / 100), n - 1)
                val = sorted_ct[idx]
                comment = ""
                if p == 25: comment = "下四分位 Q1"
                elif p == 50: comment = "中位数 Q2"
                elif p == 75: comment = "上四分位 Q3"
                elif p == 90: comment = "90% 数据点 ≤ 此值"
                elif p == 95: comment = "异常阈值参考"
                lines.append(f"| P{p} | {val:.2f}s | {comment} |")
            q1 = sorted_ct[n // 4]
            q3 = sorted_ct[3 * n // 4]
            iqr = q3 - q1
            lines.append(f"| IQR (Q3-Q1) | {iqr:.2f}s | 中间 50% 数据跨度 |")
            lines.append(f"| 异常上限 (Q3+1.5×IQR) | {q3 + 1.5 * iqr:.2f}s | 统计学异常判定线 |")
            lines.append(f"")

            # ── 超出设计节拍分析 ──
            above_design = sum(1 for v in ct_vals_all if v > DESIGN_CT)
            above_pct = above_design / n * 100
            total_excess = sum(v - DESIGN_CT for v in ct_vals_all if v > DESIGN_CT)
            lines.append(f"### ⚠️ 超出设计节拍分析")
            lines.append(f"")
            lines.append(f"- **超出设计节拍次数**：{above_design} / {n} ({above_pct:.1f}%)")
            lines.append(f"- **累计超出时间**：{total_excess:.0f}s ({total_excess/3600:.1f}h)")
            lines.append(f"- **理论损失产能**：{total_excess / DESIGN_CT:.0f} pcs（按设计节拍折算）")
            lines.append(f"")

    # ====================================================================
    # 第二部分：压机参数分析（Rich Sheet）
    # ====================================================================
    ng_rate = 0
    if data_rich:
        lines.append(f"## 🔧 二、压机参数分析（Sheet: `{rich_sheet}`）")
        lines.append(f"")
        lines.append(f"> 数据源行数：{len(data_rich)} | 参数列数：{len(headers_rich)}")
        lines.append(f"")

        # ── 2.1 压装质量结果 ──
        if press_result_col:
            result_counter = defaultdict(int)
            for d in data_rich:
                v = str(d.get(press_result_col, "")).strip()
                if v:
                    result_counter[v] += 1
            if result_counter:
                total = sum(result_counter.values())
                ok_cnt = sum(cnt for k, cnt in result_counter.items() if k in ("1", "OK", "合格"))
                ng_cnt = total - ok_cnt
                ng_rate = ng_cnt / total * 100 if total > 0 else 0

                lines.append(f"### 2.1 压装质量结果统计")
                lines.append(f"")
                lines.append(f"| 结果 | 数量 | 占比 |")
                lines.append(f"|------|------|------|")
                for k in sorted(result_counter.keys()):
                    cnt = result_counter[k]
                    pct = cnt / total * 100
                    icon = "✅" if k in ("1", "OK", "合格") else "❌"
                    lines.append(f"| {icon} {k} | {cnt} | {pct:.1f}% |")
                lines.append(f"")
                lines.append(f"- **NG 率**：{ng_rate:.2f}%（{ng_cnt}/{total}）")
                lines.append(f"- **一次合格率 (FPY)**：{100 - ng_rate:.2f}%")
                lines.append(f"")

        # ── 2.2 关键参数分布 ──
        param_cols = []
        if press_final_col: param_cols.append(("最终压力", press_final_col))
        if dist_final_col: param_cols.append(("最终位移", dist_final_col))
        if temp_final_col: param_cols.append(("最终温度", temp_final_col))
        if press_judge_col: param_cols.append(("判定压力", press_judge_col))
        if dist_judge_col: param_cols.append(("判定距离", dist_judge_col))

        if param_cols:
            lines.append(f"### 2.2 关键参数分布统计")
            lines.append(f"")
            lines.append(f"| 参数 | 数据点 | 均值 | 中位 | 标准差 | 最小 | 最大 | CV |")
            lines.append(f"|------|--------|------|------|--------|------|------|----|")
            for pname, pcol in param_cols:
                pvals = [safe_float(d.get(pcol)) for d in data_rich]
                pvals = [v for v in pvals if v is not None]
                if pvals:
                    pm = mean(pvals)
                    pmed = median(pvals)
                    pstd = stdev(pvals) if len(pvals) > 1 else 0
                    pcv = pstd / pm * 100 if pm != 0 else 0
                    lines.append(f"| {pname} | {len(pvals)} | {pm:.3f} | {pmed:.3f} | {pstd:.3f} | {min(pvals):.3f} | {max(pvals):.3f} | {pcv:.1f}% |")
            lines.append(f"")

        # ── 2.3 OK vs NG 参数对比 ──
        if press_result_col and press_final_col:
            ok_vals, ng_vals = [], []
            for d in data_rich:
                r = str(d.get(press_result_col, "")).strip()
                pv = safe_float(d.get(press_final_col))
                if pv is not None:
                    if r in ("1", "OK", "合格"):
                        ok_vals.append(pv)
                    elif r:
                        ng_vals.append(pv)
            if ok_vals and ng_vals:
                lines.append(f"### 2.3 OK vs NG — 最终压力对比")
                lines.append(f"")
                lines.append(f"| 分组 | 数量 | 均值 | 中位 | 标准差 | 最小 | 最大 |")
                lines.append(f"|------|------|------|------|--------|------|------|")
                lines.append(f"| ✅ OK | {len(ok_vals)} | {mean(ok_vals):.3f} | {median(ok_vals):.3f} | {stdev(ok_vals):.3f} | {min(ok_vals):.3f} | {max(ok_vals):.3f} |")
                lines.append(f"| ❌ NG | {len(ng_vals)} | {mean(ng_vals):.3f} | {median(ng_vals):.3f} | {stdev(ng_vals):.3f} | {min(ng_vals):.3f} | {max(ng_vals):.3f} |")
                ratio = mean(ng_vals) / mean(ok_vals) if mean(ok_vals) != 0 else 0
                sig = "🔴 极显著" if ratio < 0.3 or ratio > 2.0 else ("🟡 有差异" if ratio < 0.7 or ratio > 1.3 else "🟢 不显著")
                lines.append(f"")
                lines.append(f"- **NG/OK 均值比**：{ratio:.2f}x — {sig}")
                lines.append(f"")

    # ====================================================================
    # 第三部分：CT 与压装参数的交叉关联分析
    # ====================================================================
    if data_rich and rich_ct_col and press_final_col:
        rich_ct_all = [safe_float(d.get(rich_ct_col)) for d in data_rich]
        rich_ct_all = [v for v in rich_ct_all if v is not None and v > 0]
        press_all = [safe_float(d.get(press_final_col)) for d in data_rich]
        press_filt = [v for v in press_all if v is not None]

        min_len = min(len(rich_ct_all), len(press_filt))
        ct_aligned = rich_ct_all[:min_len]
        press_aligned = press_filt[:min_len]

        ct_normal, press_normal = [], []
        ct_ng_press, press_ng_vals = [], []
        for ct_v, pr_v in zip(ct_aligned, press_aligned):
            if pr_v < 1.0:
                ct_ng_press.append(ct_v)
                press_ng_vals.append(pr_v)
            else:
                ct_normal.append(ct_v)
                press_normal.append(pr_v)

        lines.append(f"## 🔗 三、CT 与压装参数交叉关联分析")
        lines.append(f"")
        lines.append(f"> 将基础 CT 数据与压机参数数据进行**联合分析**，揭示节拍波动与工艺参数之间的内在关联。")
        lines.append(f"")

        if ct_normal and press_normal:
            r_ct_press = pearson_corr(ct_normal, press_normal)
            lines.append(f"### 3.1 CT vs 最终压力（OK品）")
            lines.append(f"")
            lines.append(f"- **皮尔逊相关系数**：{r_ct_press:.3f}（{classify_corr(r_ct_press)}）")
            lines.append(f"- **OK品 CT 均值**：{mean(ct_normal):.1f}s | **OK品 压力均值**：{mean(press_normal):.3f}")
            lines.append(f"")
            if abs(r_ct_press) >= 0.4:
                lines.append(f"> ⚠️ CT 与压力存在**{classify_corr(r_ct_press)}关联**，说明压力异常会显著影响节拍，需重点关注压力参数稳定性。")
            else:
                lines.append(f"> ℹ️ CT 与压力的线性关联较弱，节拍波动主要由非压力因素（换料、等待、设备异常等）导致。")
            lines.append(f"")

        # 其他参数关联
        corr_results = []
        for pname, pcol in [("最终位移", dist_final_col), ("最终温度", temp_final_col), ("判定压力", press_judge_col), ("判定距离", dist_judge_col)]:
            if pcol:
                pvals = [safe_float(d.get(pcol)) for d in data_rich]
                pvals = [v for v in pvals if v is not None]
                ml = min(len(rich_ct_all), len(pvals))
                if ml > 5:
                    r = pearson_corr(rich_ct_all[:ml], pvals[:ml])
                    corr_results.append((pname, r))

        if corr_results:
            lines.append(f"### 3.2 CT 与其他参数的相关系数")
            lines.append(f"")
            lines.append(f"| 参数 | 与 CT 相关系数 | 关联强度 |")
            lines.append(f"|------|---------------|----------|")
            for pname, r in sorted(corr_results, key=lambda x: abs(x[1]), reverse=True):
                lines.append(f"| {pname} | {r:.3f} | {classify_corr(r)} |")
            lines.append(f"")

        # CT by quality
        if press_result_col:
            ok_cts, ng_cts = [], []
            for i, d in enumerate(data_rich):
                r = str(d.get(press_result_col, "")).strip()
                ct_v = safe_float(d.get(rich_ct_col)) if i < len(rich_ct_all) else None
                if ct_v is not None and ct_v > 0:
                    if r in ("1", "OK", "合格"):
                        ok_cts.append(ct_v)
                    elif r:
                        ng_cts.append(ct_v)
            if ok_cts and ng_cts:
                lines.append(f"### 3.3 OK vs NG 品 CT 对比")
                lines.append(f"")
                lines.append(f"| 分组 | 数量 | 平均 CT | 中位 CT | 标准差 |")
                lines.append(f"|------|------|---------|---------|--------|")
                lines.append(f"| ✅ OK | {len(ok_cts)} | {mean(ok_cts):.1f}s | {median(ok_cts):.1f}s | {stdev(ok_cts):.1f}s |")
                lines.append(f"| ❌ NG | {len(ng_cts)} | {mean(ng_cts):.1f}s | {median(ng_cts):.1f}s | {stdev(ng_cts):.1f}s |")
                lines.append(f"")
                if mean(ng_cts) > mean(ok_cts) * 1.5:
                    lines.append(f"> ⚠️ NG 品节拍明显偏长（{mean(ng_cts)/mean(ok_cts):.1f}x），可能为**压装异常导致额外处理时间**。")
                lines.append(f"")

    # ====================================================================
    # 第四部分：时间趋势分析
    # ====================================================================
    if time_col and ct_col and ct_vals_all:
        timed_data = [(safe_datetime(d.get(time_col)), safe_float(d.get(ct_col))) for d in data_base]
        timed_data = [(t, v) for t, v in timed_data if t is not None and v is not None and v > 0]
        if timed_data:
            timed_data.sort(key=lambda x: x[0])
            t_start = timed_data[0][0]
            t_end = timed_data[-1][0]
            duration_h = (t_end - t_start).total_seconds() / 3600

            lines.append(f"## 📈 四、时间趋势分析")
            lines.append(f"")
            lines.append(f"**时间范围**：{t_start.strftime('%Y-%m-%d %H:%M:%S')} ~ {t_end.strftime('%Y-%m-%d %H:%M:%S')}（{duration_h:.1f}h）")
            lines.append(f"")

            hour_groups = defaultdict(list)
            for t, v in timed_data:
                hk = t.strftime("%Y-%m-%d %H:00")
                hour_groups[hk].append(v)

            sorted_hours = sorted(hour_groups.keys())[-24:]
            lines.append(f"### 4.1 按小时 CT 趋势（最近 24 个时段）")
            lines.append(f"")
            lines.append(f"| 时段 | 平均 CT | 中位 CT | 次数 | 超出设计比例 | 趋势 |")
            lines.append(f"|------|---------|---------|------|-------------|------|")
            for hk in sorted_hours:
                vals = hour_groups[hk]
                avg_v = mean(vals)
                med_v = median(vals)
                exceed = sum(1 for v in vals if v > DESIGN_CT) / len(vals) * 100
                trend = "🔴" if exceed > 30 else ("🟡" if exceed > 10 else "🟢")
                lines.append(f"| {hk} | {avg_v:.1f}s | {med_v:.1f}s | {len(vals)} | {exceed:.0f}% | {trend} |")
            lines.append(f"")

    # ====================================================================
    # 第五部分：停机事件分析
    # ====================================================================
    if downtime_col:
        dt_vals = [safe_float(d.get(downtime_col)) for d in data_base]
        dt_vals = [v for v in dt_vals if v is not None and v > 0]
        if dt_vals:
            total_dt = sum(dt_vals)
            lines.append(f"## 🛑 五、停机事件分析")
            lines.append(f"")
            lines.append(f"| 指标 | 数值 |")
            lines.append(f"|------|------|")
            lines.append(f"| 停机事件数 | {len(dt_vals)} |")
            lines.append(f"| 总停机时间 | {total_dt:.0f}s ({total_dt/3600:.1f}h) |")
            lines.append(f"| 平均单次停机 | {mean(dt_vals):.0f}s ({mean(dt_vals)/60:.1f}min) |")
            lines.append(f"| 最长停机 | {max(dt_vals):.0f}s ({max(dt_vals)/60:.1f}min) |")
            lines.append(f"| 最短停机 | {min(dt_vals):.0f}s |")
            if len(dt_vals) > 1:
                lines.append(f"| 停机时间标准差 | {stdev(dt_vals):.0f}s |")
            lines.append(f"")

    # ====================================================================
    # 第六部分：深度根因分析
    # ====================================================================
    lines.append(f"## 🔍 六、深度根因分析")
    lines.append(f"")

    findings_written = False

    # 6.1 CT 异常根因
    if ct_vals_all:
        above_design = sum(1 for v in ct_vals_all if v > DESIGN_CT)
        above_pct = above_design / len(ct_vals_all) * 100
        long_ct = sum(1 for v in ct_vals_all if v > 300)
        very_long_ct = sum(1 for v in ct_vals_all if v > 1800)

        findings_written = True
        if above_pct > 50:
            lines.append(f"### 🔴 6.1 节拍严重偏离设计基准")
            lines.append(f"")
            lines.append(f"- **{above_pct:.1f}%** 的 CT 超出设计节拍 {DESIGN_CT}s，说明生产过程存在系统性问题")
            lines.append(f"- 中位 CT 为 {ct_median_val:.1f}s，远高于设计值 {DESIGN_CT}s")
            lines.append(f"- **根因推测**：换料等待、上下料时间过长、设备速度未优化")
            lines.append(f"- 建议逐项排查：上下料时序 → 设备运行速度 → 外围供给节拍")
        elif above_pct > 20:
            lines.append(f"### 🟡 6.1 节拍部分偏离设计基准")
            lines.append(f"")
            lines.append(f"- **{above_pct:.1f}%** 的 CT 超出设计节拍，但多数仍在可接受范围")
            lines.append(f"- 存在 {long_ct} 次超 5 分钟异常（{long_ct/len(ct_vals_all)*100:.1f}%）")
            lines.append(f"- 建议重点分析这 {long_ct} 次异常事件的发生时间和根因")
        else:
            lines.append(f"### 🟢 6.1 节拍整体受控")
            lines.append(f"")
            lines.append(f"- 仅 {above_pct:.1f}% 超出设计节拍，CT 控制良好")
            if long_ct > 0:
                lines.append(f"- 但仍存在 {long_ct} 次超 5 分钟异常事件，建议逐一排查")
        lines.append(f"")

    # 6.2 压力参数异常
    if data_rich and press_final_col:
        press_vals_rich = [safe_float(d.get(press_final_col)) for d in data_rich]
        press_vals_rich = [v for v in press_vals_rich if v is not None]
        if press_vals_rich:
            press_mean_val = mean(press_vals_rich)
            low_press = sum(1 for v in press_vals_rich if v < press_mean_val * 0.5)
            if low_press > 0:
                findings_written = True
                lines.append(f"### ⚠️ 6.2 异常低压事件")
                lines.append(f"")
                lines.append(f"- 发现 **{low_press}** 次压力低于正常均值 50% 的事件（压力均值={press_mean_val:.2f}）")
                lines.append(f"- **根因推测**：压装不到位、工件未正确放置、液压系统不稳定、材料异常")
                lines.append(f"- 建议排查这些低压事件的时间分布，确认是否为集中爆发或渐进恶化")
                lines.append(f"")

    # 6.3 NG品根因
    if data_rich and press_result_col and press_final_col:
        ng_press_list = []
        ok_press_list = []
        for d in data_rich:
            r = str(d.get(press_result_col, "")).strip()
            pv = safe_float(d.get(press_final_col))
            if pv is not None:
                if r in ("1", "OK", "合格"):
                    ok_press_list.append(pv)
                elif r:
                    ng_press_list.append(pv)
        if ng_press_list and ok_press_list:
            findings_written = True
            lines.append(f"### 🔍 6.3 NG 品根因定位")
            lines.append(f"")
            lines.append(f"- NG 品关键特征对比分析：")
            lines.append(f"  - NG 品压力均值：{mean(ng_press_list):.3f} vs OK 品：{mean(ok_press_list):.3f}")
            if mean(ok_press_list) > 0 and mean(ng_press_list) / mean(ok_press_list) < 0.2:
                lines.append(f"  - **主因推断**：压装不到位（压力严重偏低），NG/OK 压力比仅 {mean(ng_press_list)/mean(ok_press_list):.2f}x")
                lines.append(f"  - 建议检查：工件定位夹具精度、液压缸行程是否充足、压装速度设定是否合理")
            lines.append(f"")

    if not findings_written:
        lines.append(f"> 数据量不足以进行深度根因分析。建议提供更长时间跨度的数据以获得可靠结论。")
        lines.append(f"")

    # ====================================================================
    # 第七部分：改善建议
    # ====================================================================
    lines.append(f"## 💡 七、改善建议")
    lines.append(f"")

    # 短期建议
    lines.append(f"### 🎯 短期改善（1-2 周内可执行）")
    lines.append(f"")
    short_items = [
        f"1. **建立 CT 实时监控看板**：在产线侧实时显示当前 CT 与设计节拍 {DESIGN_CT}s 的偏差，超 60s 即时预警",
        f"2. **NG 品即时分析机制**：每班次统计 NG 品参数特征（压力/位移），建立 NG 快速反馈流程，避免批量不良",
        f"3. **停机事件强制登记**：所有 >5min 停机必须登记具体原因编码，形成停机原因数据库",
    ]
    if ct_vals_all:
        exceed_rate = sum(1 for v in ct_vals_all if v > 300) / len(ct_vals_all) * 100
        if exceed_rate > 5:
            short_items.append(f"4. **排查 Top 5 长节拍事件**：对最长 CT 事件逐件追溯，定位是换料、等待还是设备故障")
    for item in short_items:
        lines.append(item)
    lines.append(f"")

    # 中期建议
    lines.append(f"### 📋 中期改善（1-3 个月）")
    lines.append(f"")
    mid_items = [
        f"1. **压力参数 SPC 控制**：基于当前 OK 品压力分布（均值±3σ），建立压装过程统计控制上下限，实时拦截异常",
        f"2. **CT 优化攻关**：目标将中位 CT 从当前水平逐步压缩至接近设计节拍 {DESIGN_CT}s",
        f"3. **预防性维护计划**：基于停机事件频率和时长分布，制定液压系统、定位夹具的定期维护周期（建议每周检查）",
        f"4. **操作员专项培训**：针对高频异常模式（如低压、超长CT）开展标准作业培训",
        f"5. **参数联动报警**：当最终压力 < 正常下限 50% 或 CT > {DESIGN_CT * 5}s 时，自动触发 ANDON 报警",
    ]
    for item in mid_items:
        lines.append(item)
    lines.append(f"")

    # 长期建议
    lines.append(f"### 🏗️ 长期优化（3-6 个月）")
    lines.append(f"")
    long_items = [
        f"1. **自动化升级评估**：评估自动上下料改造的技术可行性与投资回报率（ROI），减少人工等待时间",
        f"2. **数据驱动工艺参数优化**：积累 3 个月以上数据后，建立 CT/压力/位移的多元回归模型，量化各因子影响权重",
        f"3. **预测性维护**：基于压力趋势衰减模式，建立液压系统劣化预警模型，提前 1-2 周预判维护需求",
        f"4. **数字孪生试点**：建立压销工序的数字仿真模型，模拟不同参数组合对 CT 和质量的影响，降低试错成本",
    ]
    for item in long_items:
        lines.append(item)
    lines.append(f"")

    # ====================================================================
    # 第八部分：预期收益
    # ====================================================================
    lines.append(f"## 📊 八、预期收益评估")
    lines.append(f"")

    if ct_vals_all:
        ct_m = mean(ct_vals_all)
        lines.append(f"### 8.1 CT 优化收益")
        lines.append(f"")
        lines.append(f"| 优化场景 | 当前 CT | 目标 CT | 提升幅度 | 年化增产（按300天×16h） |")
        lines.append(f"|----------|---------|---------|----------|--------------------------|")

        normal_cts = [v for v in ct_vals_all if v <= 1800]
        if normal_cts:
            target1 = max(DESIGN_CT, median(normal_cts))
            improve1 = (ct_m - target1) / ct_m * 100
            annual1 = (ct_m - target1) / ct_m * 300 * 16 * HOURLY_TARGET
            lines.append(f"| 消除 >30min 异常 | {ct_m:.1f}s | {target1:.1f}s | +{improve1:.1f}% | +{annual1:.0f} pcs/年 |")

        target2 = DESIGN_CT
        improve2 = (ct_m - target2) / ct_m * 100
        annual2 = (ct_m - target2) / ct_m * 300 * 16 * HOURLY_TARGET
        lines.append(f"| 压缩至设计节拍 | {ct_m:.1f}s | {target2}s | +{improve2:.1f}% | +{annual2:.0f} pcs/年 |")

        target3 = sorted(ct_vals_all)[len(ct_vals_all) // 4]
        improve3 = (ct_m - target3) / ct_m * 100
        annual3 = (ct_m - target3) / ct_m * 300 * 16 * HOURLY_TARGET
        lines.append(f"| 压缩至 P25 水平 | {ct_m:.1f}s | {target3:.0f}s | +{improve3:.1f}% | +{annual3:.0f} pcs/年 |")
        lines.append(f"")

        lines.append(f"> 💰 **理论最大 CT 收益**：将平均 CT 从 {ct_m:.1f}s 压缩至设计节拍 {DESIGN_CT}s，产能可提升约 **{improve2:.1f}%**，相当于每年多生产约 **{annual2:.0f}** 件产品。")
        lines.append(f"")

    # 质量收益
    if ng_rate > 0:
        lines.append(f"### 8.2 质量提升收益")
        lines.append(f"")
        annual_prod_est = 300 * 16 * HOURLY_TARGET
        lines.append(f"| 场景 | 当前 NG 率 | 目标 NG 率 | 年减少 NG 数 | 说明 |")
        lines.append(f"|------|-----------|-----------|-------------|------|")
        lines.append(f"| 现状 | {ng_rate:.2f}% | — | — | 基准线 |")
        t_ng1 = ng_rate * 0.5
        red1 = annual_prod_est * (ng_rate - t_ng1) / 100
        lines.append(f"| 降低 50% | {ng_rate:.2f}% | {t_ng1:.2f}% | {red1:.0f} pcs/年 | 短期可达目标 |")
        t_ng2 = max(0.1, ng_rate * 0.2)
        red2 = annual_prod_est * (ng_rate - t_ng2) / 100
        lines.append(f"| 降低 80% | {ng_rate:.2f}% | {t_ng2:.2f}% | {red2:.0f} pcs/年 | 中长期目标 |")
        lines.append(f"")
        lines.append(f"> 💰 按每件返工/报废成本估算，年化质量成本节约可观。建议财务部门配合核算具体金额。")
        lines.append(f"")

    # ====================================================================
    # 第九部分：综合评估
    # ====================================================================
    lines.append(f"## 🏁 九、综合评估")
    lines.append(f"")

    evals = []
    if ct_vals_all:
        if ct_mean_val < DESIGN_CT * 2:
            evals.append(f"- 🟢 **CT 表现**：平均 {ct_mean_val:.1f}s，中位 {ct_median_val:.1f}s，整体受控")
        elif ct_mean_val < DESIGN_CT * 5:
            evals.append(f"- 🟡 **CT 表现**：平均 {ct_mean_val:.1f}s，存在优化空间，建议启动CT改善课题")
        else:
            evals.append(f"- 🔴 **CT 表现**：平均 {ct_mean_val:.1f}s，严重偏离设计节拍，亟需CT优化攻关")

        exceed_rate = sum(1 for v in ct_vals_all if v > DESIGN_CT) / len(ct_vals_all) * 100
        evals.append(f"- **设计节拍达成率**：{100 - exceed_rate:.1f}%（{DESIGN_CT}s 以内占比）")

    if ng_rate > 0:
        if ng_rate < 1.0:
            evals.append(f"- 🟢 **质量表现**：NG 率 {ng_rate:.2f}%，处于优良水平")
        elif ng_rate < 5.0:
            evals.append(f"- 🟡 **质量表现**：NG 率 {ng_rate:.2f}%，需持续监控趋势")
        else:
            evals.append(f"- 🔴 **质量表现**：NG 率 {ng_rate:.2f}%，需立即启动质量改善专项")

    for e in evals:
        lines.append(e)
    lines.append(f"")

    lines.append(f"---")
    lines.append(f"> 📝 *本报告由壳体压销深度分析脚本自动生成 ({now_str})*")
    lines.append(f"> 🎯 设计节拍：{DESIGN_CT}s | 理论产能：{HOURLY_TARGET:.0f} pcs/h | 仓位：{CHAMBERS}")
    lines.append(f"")

    # ====================================================================
    # 写入文件
    # ====================================================================
    report = "\n".join(lines)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    print(f"✅ 壳体压销深度分析报告已生成: {output_path}")


if __name__ == "__main__":
    main()
