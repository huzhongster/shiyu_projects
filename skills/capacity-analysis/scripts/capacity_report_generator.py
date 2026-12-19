#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
产能效益分析报告生成器
=======================
汇总各分析脚本的输出结果，生成完整的 Markdown 分析报告。

用法:
    python capacity_report_generator.py --title "OEE 产能效益分析报告" \
        --start 2026-01-01 --end 2026-06-30 \
        --oee-stats '{"CNC-01": {"avg_oee": 91.8, ...}, ...}' \
        --charts-dir log/output \
        --output data/capacity_analysis_report_20260531.md

也可以作为 Python 模块导入使用:
    from capacity_report_generator import generate_report
    generate_report(title=..., start=..., end=..., oee_stats=..., charts_dir=..., output_path=...)
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path


def generate_report(
    title: str = "OEE 产能效益分析报告",
    start: str = "",
    end: str = "",
    oee_stats: dict | None = None,
    equipment_ranking: list | None = None,
    loss_summary: dict | None = None,
    quality_summary: dict | None = None,
    downtime_summary: dict | None = None,
    shift_comparison: dict | None = None,
    suggestions: list | None = None,
    charts_dir: str = "log/output",
    output_path: str = "data/capacity_analysis_report.md",
) -> str:
    """生成完整 Markdown 报告，返回报告路径"""

    lines = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ── 头部 ──
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"**生成时间**: {now_str}")
    if start and end:
        lines.append(f"**分析范围**: {start} ~ {end}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # ── 1. OEE 概览 ──
    lines.append("## 一、OEE 综合概览")
    lines.append("")
    if oee_stats:
        lines.append("| 设备 | OEE(%) | 可用率(%) | 性能率(%) | 良品率(%) | 评级 |")
        lines.append("|------|--------|-----------|-----------|-----------|------|")
        for mid, stats in oee_stats.items():
            name = stats.get("machine_name", mid)
            oee = stats.get("avg_oee", 0)
            a = stats.get("avg_availability", stats.get("avg_a", 0))
            p = stats.get("avg_performance", stats.get("avg_p", 0))
            q = stats.get("avg_quality", stats.get("avg_q", 0))
            grade = _oee_grade(oee)
            lines.append(f"| {name} | {oee:.1f} | {a:.1f} | {p:.1f} | {q:.1f} | {grade} |")
        lines.append("")

    # ── 2. 设备排名 ──
    if equipment_ranking:
        lines.append("## 二、设备 OEE 排名")
        lines.append("")
        for i, eq in enumerate(equipment_ranking):
            emoji = ["🥇", "🥈", "🥉", "4️⃣ ", "5️⃣ "][i] if i < 5 else f"{i+1}. "
            lines.append(f"- {emoji} **{eq.get('name', eq.get('machine_id', '?'))}**: "
                         f"OEE {eq.get('oee', 0):.1f}% — {_oee_grade(eq.get('oee', 0))}")
        lines.append("")

    # ── 3. OEE 趋势 ──
    lines.append("## 三、OEE 趋势分析")
    lines.append("")
    trend_path = os.path.join(charts_dir, "trend_oee.png")
    comp_path = os.path.join(charts_dir, "trend_components.png")
    if os.path.exists(trend_path):
        lines.append(f"![OEE 日趋势图]({trend_path})")
        lines.append("")
    if os.path.exists(comp_path):
        lines.append(f"![OEE 三要素趋势]({comp_path})")
        lines.append("")

    # ── 4. 设备对比 ──
    lines.append("## 四、设备对比分析")
    lines.append("")
    bar_path = os.path.join(charts_dir, "equip_bar.png")
    radar_path = os.path.join(charts_dir, "equip_radar.png")
    if os.path.exists(bar_path):
        lines.append(f"![设备 OEE 柱状图]({bar_path})")
        lines.append("")
    if os.path.exists(radar_path):
        lines.append(f"![设备 OEE 雷达图]({radar_path})")
        lines.append("")

    # ── 5. 六大损失 ──
    lines.append("## 五、六大损失分析")
    lines.append("")
    loss_path = os.path.join(charts_dir, "loss_stacked.png")
    if os.path.exists(loss_path):
        lines.append(f"![六大损失堆叠图]({loss_path})")
        lines.append("")
    if loss_summary:
        lines.append("| 设备 | 故障 | 换模 | 小停 | 降速 | 启动废品 | 生产废品 |")
        lines.append("|------|------|------|------|------|----------|----------|")
        for mid, losses in loss_summary.items():
            lines.append(f"| {mid} | {losses.get('breakdown', 0):.1f}% | {losses.get('setup', 0):.1f}% | "
                         f"{losses.get('minor_stop', 0):.1f}% | {losses.get('speed', 0):.1f}% | "
                         f"{losses.get('startup', 0):.1f}% | {losses.get('process', 0):.1f}% |")
        lines.append("")

    # ── 6. 停机分析 ──
    lines.append("## 六、停机原因分析")
    lines.append("")
    dt_pareto = os.path.join(charts_dir, "downtime_pareto.png")
    if os.path.exists(dt_pareto):
        lines.append(f"![停机帕累托图]({dt_pareto})")
        lines.append("")
    if downtime_summary:
        lines.append("| 分类 | 时长(min) | 占比 |")
        lines.append("|------|-----------|------|")
        for cat, info in downtime_summary.items():
            lines.append(f"| {cat} | {info.get('total_min', 0):.0f} | {info.get('pct', 0):.1f}% |")
        lines.append("")

    # ── 7. 质量分析 ──
    lines.append("## 七、质量缺陷分析")
    lines.append("")
    defect_pareto = os.path.join(charts_dir, "defect_pareto.png")
    defect_pie = os.path.join(charts_dir, "defect_pie.png")
    if os.path.exists(defect_pareto):
        lines.append(f"![缺陷帕累托图]({defect_pareto})")
        lines.append("")
    if os.path.exists(defect_pie):
        lines.append(f"![缺陷类型分布]({defect_pie})")
        lines.append("")
    if quality_summary:
        lines.append("| 缺陷类型 | 不良数 | 占比 | 废品率 |")
        lines.append("|----------|--------|------|--------|")
        for dtype, info in quality_summary.items():
            lines.append(f"| {dtype} | {info.get('count', 0)} | {info.get('pct', 0):.1f}% | "
                         f"{info.get('scrap_rate', 0):.1f}% |")
        lines.append("")

    # ── 8. 班次对比 ──
    if shift_comparison:
        lines.append("## 八、班次对比分析")
        lines.append("")
        lines.append("| 班次 | OEE均值 | 可用率 | 性能率 | 良品率 | 平均产量 |")
        lines.append("|------|---------|--------|--------|--------|----------|")
        for shift, info in shift_comparison.items():
            lines.append(f"| {shift} | {info.get('oee', 0):.1f}% | {info.get('a', 0):.1f}% | "
                         f"{info.get('p', 0):.1f}% | {info.get('q', 0):.1f}% | "
                         f"{info.get('output', 0):.0f}件 |")
        lines.append("")

    # ── 9. 改善建议 ──
    if suggestions:
        lines.append("## 九、产能改善建议")
        lines.append("")
        for i, sug in enumerate(suggestions):
            lines.append(f"### 建议 {i+1}: {sug.get('title', '')}")
            lines.append("")
            for line in sug.get("details", []):
                lines.append(f"- {line}")
            lines.append("")

    # ── 尾部 ──
    lines.append("---")
    lines.append(f"*报告由 OEE 产能效益分析系统自动生成 | {now_str}*")

    # 写入文件
    output_dir = os.path.dirname(output_path)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)

    content = "\n".join(lines)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(content)

    print(f"[OK] 报告已生成: {output_path} ({len(content)} 字符)")
    return output_path


def _oee_grade(oee: float) -> str:
    if oee >= 85:
        return "世界级 ⭐"
    elif oee >= 75:
        return "良好 ✅"
    elif oee >= 60:
        return "一般 ⚠️"
    else:
        return "较差 ❌"


def main():
    import argparse

    parser = argparse.ArgumentParser(description="OEE 产能效益分析报告生成器")
    parser.add_argument("--title", default="OEE 产能效益分析报告")
    parser.add_argument("--start", default="")
    parser.add_argument("--end", default="")
    parser.add_argument("--oee-stats", default="{}", help="JSON string of OEE statistics")
    parser.add_argument("--equipment-ranking", default="[]", help="JSON array of equipment rankings")
    parser.add_argument("--loss-summary", default="{}", help="JSON object of loss summary")
    parser.add_argument("--quality-summary", default="{}", help="JSON object of quality summary")
    parser.add_argument("--downtime-summary", default="{}", help="JSON object of downtime summary")
    parser.add_argument("--shift-comparison", default="{}", help="JSON object of shift comparison")
    parser.add_argument("--suggestions", default="[]", help="JSON array of suggestions")
    parser.add_argument("--charts-dir", default="log/output")
    parser.add_argument("--output", default="data/capacity_analysis_report.md")

    args = parser.parse_args()

    generate_report(
        title=args.title,
        start=args.start,
        end=args.end,
        oee_stats=json.loads(args.oee_stats) if args.oee_stats else None,
        equipment_ranking=json.loads(args.equipment_ranking) if args.equipment_ranking else None,
        loss_summary=json.loads(args.loss_summary) if args.loss_summary else None,
        quality_summary=json.loads(args.quality_summary) if args.quality_summary else None,
        downtime_summary=json.loads(args.downtime_summary) if args.downtime_summary else None,
        shift_comparison=json.loads(args.shift_comparison) if args.shift_comparison else None,
        suggestions=json.loads(args.suggestions) if args.suggestions else None,
        charts_dir=args.charts_dir,
        output_path=args.output,
    )


if __name__ == "__main__":
    main()
