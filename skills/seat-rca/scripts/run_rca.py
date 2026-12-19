#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RCA 根因分析主入口 (一键分析)
==============================
整合数据收集→时序分析→报告生成全流程。

用法：
    python run_rca.py FS07                    # 基本 RCA
    python run_rca.py FS07 --save-report       # 保存 Markdown 报告
    python run_rca.py FS07 --pdf               # 生成 Markdown + 尝试转 PDF
    python run_rca.py FS07 --start -6h --json  # 自定义时间窗口，JSON 输出
"""

from __future__ import annotations

import os
import sys

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)            # seat-rca/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)           # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")   # skills/_shared/

for p in [_SHARED_DIR, _THIS_DIR]:
    if p not in sys.path:
        sys.path.insert(0, p)

from collect_upstream_metrics import UpstreamMetricsCollector  # noqa: E402
from rca_timeseries_analysis import RcaTimeSeriesAnalyzer  # noqa: E402
from rca_report_generator import RcaReportGenerator  # noqa: E402
from seat_topology import SeatTopology  # noqa: E402


def run_rca(
    device_id: str,
    start: str | None = None,
    end: str | None = None,
    save_report: bool = False,
    pdf: bool = False,
    output_dir: str = "/tmp",
) -> dict:
    """执行完整 RCA 流程。

    Args:
        device_id: 目标设备/工位 ID
        start/end: 时间窗口
        save_report: 是否保存 Markdown 报告
        pdf: 是否生成 PDF
        output_dir: 报告输出目录

    Returns:
        {
            "target": "...",
            "collected": {...},
            "analysis": {...},
            "report_path": "..." | None
        }
    """
    topo = SeatTopology()
    nid = topo.normalize_device_id(device_id)

    print(f"\n{'='*60}")
    print(f"🔍 座椅产线 RCA 根因分析")
    print(f"   目标: {nid} ({topo.get_name(nid)})")
    print(f"{'='*60}\n")

    # Phase 1: 数据收集
    print("📡 [1/3] 收集上游设备数据...")
    collector = UpstreamMetricsCollector()
    collected = collector.collect_summary(nid, start, end)
    print(f"   已收集 {len(collected.get('summaries', {}))} 个设备的数据")

    # 同时收集原始数据用于分析
    collected_raw = collector.collect(nid, start, end, include_aux=True)
    print(f"   原始数据: {len(collected_raw.get('devices_data', {}))} 个设备")

    # Phase 2: 时序分析
    print("🧠 [2/3] 运行时序异常分析...")
    analyzer = RcaTimeSeriesAnalyzer()
    devices_data = collected_raw.get("devices_data", {})
    upstream_chain = collected.get("upstream_chain", [])

    # 若目标为设备 ID，需映射到主工位才能在 devices_data 中找到
    analysis_target = nid
    if topo.is_equipment(nid):
        stations = topo.get_station_for_eq(nid)
        analysis_target = stations[0] if stations else nid

    analysis = analyzer.comprehensive_analysis(devices_data, upstream_chain, analysis_target)
    print(f"   发现 {analysis.get('finding_count', 0)} 项异常")

    # 补充分析结果中缺少的 target 字段
    analysis["target"] = nid

    # Phase 3: 报告生成
    report_path = None
    if save_report or pdf:
        print("📄 [3/3] 生成报告...")
        gen = RcaReportGenerator(output_dir=output_dir)
        report_path = gen.generate_and_save(analysis, collected)

        # 预览
        report_md = gen.generate(analysis, collected)
        print(report_md)
        print(f"\n📄 报告已保存至: {report_path}")

        if pdf:
            pdf_path = _convert_to_pdf(report_path)
            if pdf_path:
                print(f"📕 PDF 已生成: {pdf_path}")
    else:
        # 仅打印摘要
        _print_analysis_summary(analysis, collected)

    return {
        "target": nid,
        "collected": collected,
        "analysis": analysis,
        "report_path": report_path,
    }


def _print_analysis_summary(analysis: dict, collected: dict) -> None:
    """打印分析摘要（终端模式）。"""
    findings = analysis.get("findings", [])

    if not findings:
        print("\n✅ 未检测到显著异常，设备运行正常。")
        return

    print(f"\n{'='*60}")
    print(f"🚨 异常发现 ({len(findings)} 项)")
    print(f"{'='*60}")

    severity_emoji = {"high": "🔴", "medium": "🟡", "low": "🟢"}
    for i, f in enumerate(findings, 1):
        sev = f.get("severity", "low")
        emoji = severity_emoji.get(sev, "⚪")
        print(f"\n  {emoji} [{sev.upper()}] {f.get('message', '')}")

    # 传播路径
    prop = analysis.get("anomaly_propagation", {})
    earliest = prop.get("earliest_anomaly_device")
    if earliest:
        topo = SeatTopology()
        print(f"\n  🎯 最早异常工位: {earliest} ({topo.get_name(earliest)})")


def _convert_to_pdf(md_path: str) -> str | None:
    """尝试将 Markdown 转换为 PDF。"""
    pdf_path = md_path.replace(".md", ".pdf")

    # 尝试方法 1: md2pdf.py（项目已有）
    try:
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(_THIS_DIR)))
        md2pdf_path = os.path.join(
            project_root, "capacity-analysis", "scripts", "md2pdf.py"
        )
        if os.path.exists(md2pdf_path):
            import subprocess
            result = subprocess.run(
                ["python3", md2pdf_path, md_path, pdf_path],
                capture_output=True, text=True, timeout=60,
            )
            if result.returncode == 0:
                return pdf_path
    except Exception:
        pass

    # 尝试方法 2: pandoc
    try:
        import subprocess
        result = subprocess.run(
            ["pandoc", md_path, "-o", pdf_path, "--pdf-engine=xelatex"],
            capture_output=True, text=True, timeout=60,
        )
        if result.returncode == 0:
            return pdf_path
    except Exception:
        pass

    print(f"⚠️ PDF 转换失败，请手动转换或用 pandoc 转换 {md_path}")
    return None


# ── CLI ──
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="座椅产线 RCA 根因分析")
    parser.add_argument("device_id", help="目标设备/工位 ID")
    parser.add_argument("--start", default=None, help="起始时间")
    parser.add_argument("--end", default=None, help="结束时间")
    parser.add_argument("--save-report", action="store_true", help="保存 Markdown 报告")
    parser.add_argument("--pdf", action="store_true", help="生成 PDF 报告")
    parser.add_argument("--output-dir", default="/tmp", help="报告输出目录")
    parser.add_argument("--json", action="store_true", help="JSON 格式输出")

    args = parser.parse_args()

    result = run_rca(
        args.device_id,
        start=args.start,
        end=args.end,
        save_report=args.save_report or args.pdf,
        pdf=args.pdf,
        output_dir=args.output_dir,
    )

    if args.json:
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2, default=str))
