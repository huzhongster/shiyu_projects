#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RCA 报告生成器
===============
根据分析结果自动生成 Markdown 格式的根因分析报告，并可选转换为 PDF。

报告结构：
  1. 报告概览（时间、目标设备、分析窗口）
  2. 拓扑上下文（上下游关系、设备关联）
  3. 异常发现（排序后的 findings）
  4. 上游设备指标摘要
  5. 异常传播路径
  6. 建议措施
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

# 路径设置
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)            # seat-rca/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)           # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")   # skills/_shared/

if _SHARED_DIR not in sys.path:
    sys.path.insert(0, _SHARED_DIR)

from seat_topology import SeatTopology  # noqa: E402


class RcaReportGenerator:
    """RCA 报告生成器。"""

    def __init__(self, output_dir: str = "/tmp"):
        self._topo = SeatTopology()
        self._output_dir = output_dir

    def generate(
        self,
        analysis_result: Dict[str, Any],
        collected_data: Optional[Dict[str, Any]] = None,
        include_raw_data: bool = False,
    ) -> str:
        """生成 Markdown 格式的 RCA 报告。

        Args:
            analysis_result: 来自 RcaTimeSeriesAnalyzer 的分析结果
            collected_data: 来自 UpstreamMetricsCollector 的收集数据
            include_raw_data: 是否包含原始数据表格

        Returns:
            Markdown 格式的报告文本。
        """
        target = analysis_result.get("target", "Unknown")
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        lines = []
        lines.extend(self._build_header(target, now, collected_data))
        lines.extend(self._build_topology_context(target, collected_data))
        lines.extend(self._build_findings(analysis_result))
        lines.extend(self._build_upstream_summary(collected_data))
        lines.extend(self._build_propagation(analysis_result))
        lines.extend(self._build_recommendations(analysis_result))

        if include_raw_data and collected_data:
            lines.extend(self._build_raw_data(collected_data))

        lines.extend(self._build_footer(now))

        return "\n".join(lines)

    def generate_and_save(
        self,
        analysis_result: Dict[str, Any],
        collected_data: Optional[Dict[str, Any]] = None,
        filename: Optional[str] = None,
        include_raw_data: bool = False,
    ) -> str:
        """生成并保存报告到文件。

        Returns:
            报告文件路径。
        """
        md_content = self.generate(analysis_result, collected_data, include_raw_data)

        if filename is None:
            target = analysis_result.get("target", "unknown")
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"rca_report_{target}_{ts}.md"

        filepath = os.path.join(self._output_dir, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(md_content)

        return filepath

    # ------------------------------------------------------------------
    # 报告各部分构建
    # ------------------------------------------------------------------
    def _build_header(
        self, target: str, now: str, collected_data: Optional[Dict]
    ) -> List[str]:
        target_name = self._topo.get_name(target) if target else ""
        tw = ""
        if collected_data and "time_window" in collected_data:
            tw_raw = collected_data["time_window"]
            if isinstance(tw_raw, dict):
                tw = tw_raw.get("display", "")
            else:
                tw = str(tw_raw)

        return [
            f"# 🔍 座椅产线根因分析报告 (RCA)",
            "",
            f"| 项目 | 内容 |",
            f"|------|------|",
            f"| 报告时间 | {now} |",
            f"| 目标设备 | **{target}** ({target_name}) |",
            f"| 分析窗口 | {tw} |",
            f"| 分析类型 | 时序异常检测 + 上游传播分析 |",
            "",
            "---",
            "",
        ]

    def _build_topology_context(
        self, target: str, collected_data: Optional[Dict]
    ) -> List[str]:
        if not target:
            return []

        s = self._topo.summary(target)
        lines = [
            "## 📐 拓扑上下文",
            "",
            f"**{target}** — {s.get('name', '')}",
            "",
        ]

        if s.get("upstream"):
            lines.append(f"- ⬆ 直接上游: {', '.join(s['upstream'])}")
        if s.get("downstream"):
            lines.append(f"- ⬇ 直接下游: {', '.join(s['downstream'])}")
        if s.get("equipment"):
            eq_name = self._topo.get_name(s["equipment"])
            lines.append(f"- 🤖 搭载设备: {s['equipment']} ({eq_name})")
        if s.get("materials"):
            lines.append(f"- 📦 所需物料: {', '.join(s['materials'])}")
        if s.get("defect_dest"):
            lines.append(f"- ⚠️ 缺陷流向: {s['defect_dest']}")

        # 完整上游链路
        if collected_data and "upstream_chain" in collected_data:
            chain = collected_data["upstream_chain"]
            if chain:
                lines.append(f"- 🔗 上游链路: {' ← '.join(reversed(chain))}")

        lines.extend(["", "---", ""])
        return lines

    def _build_findings(self, analysis_result: Dict) -> List[str]:
        findings = analysis_result.get("findings", [])
        lines = [
            f"## 🚨 异常发现 ({len(findings)} 项)",
            "",
        ]

        if not findings:
            lines.append("> ✅ 未检测到显著异常，设备运行正常。")
            lines.extend(["", "---", ""])
            return lines

        # 按 severity 排序
        severity_order = {"high": 0, "medium": 1, "low": 2}
        sorted_findings = sorted(
            findings,
            key=lambda f: severity_order.get(f.get("severity", "low"), 99),
        )

        for i, f in enumerate(sorted_findings, 1):
            severity = f.get("severity", "low")
            emoji = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(severity, "⚪")
            device = f.get("device", "N/A")
            dev_name = self._topo.get_name(device) if device != "N/A" else ""

            lines.append(f"### {emoji} Finding {i}: {f.get('type', '').replace('_', ' ').title()}")
            lines.append("")
            lines.append(f"- **严重程度**: {severity.upper()}")
            lines.append(f"- **关联设备**: {device}" + (f" ({dev_name})" if dev_name else ""))
            if f.get("metric"):
                lines.append(f"- **关键指标**: {f['metric']}")
            lines.append(f"- **描述**: {f.get('message', '')}")
            lines.append("")

        lines.extend(["---", ""])
        return lines

    def _build_upstream_summary(self, collected_data: Optional[Dict]) -> List[str]:
        if not collected_data:
            return []

        summaries = collected_data.get("summaries", {})
        if not summaries:
            return []

        lines = [
            "## 📊 上游设备指标摘要",
            "",
            "| 设备 | 名称 | 关键指标 | 均值 | 最小值 | 最大值 | 波动(CV) |",
            "|------|------|----------|------|--------|--------|----------|",
        ]

        for did in collected_data.get("upstream_chain", []):
            info = summaries.get(did, {})
            name = info.get("name", did)[:12]
            fields = info.get("fields", {})
            if not fields:
                lines.append(f"| {did} | {name} | (无数据) | - | - | - | - |")
                continue

            # 取第一个关键字段展示
            for field, stats in list(fields.items())[:2]:
                mean_v = stats.get("mean", "-")
                min_v = stats.get("min", "-")
                max_v = stats.get("max", "-")
                # 计算 CV
                if isinstance(mean_v, (int, float)) and mean_v != 0:
                    cv = round((max_v - min_v) / abs(mean_v), 2) if isinstance(min_v, (int, float)) and isinstance(max_v, (int, float)) else "-"
                else:
                    cv = "-"
                lines.append(f"| {did} | {name} | {field[:20]} | {mean_v} | {min_v} | {max_v} | {cv} |")
                name = ""  # 合并行，第二行不重复设备名

        lines.extend(["", "---", ""])
        return lines

    def _build_propagation(self, analysis_result: Dict) -> List[str]:
        prop = analysis_result.get("anomaly_propagation", {})
        if not prop:
            return []

        earliest = prop.get("earliest_anomaly_device")
        chain = prop.get("propagation_chain", [])
        scores = prop.get("device_scores", {})

        lines = [
            "## 🔗 异常传播路径分析",
            "",
        ]

        if earliest:
            lines.append(f"- 🎯 **最早异常工位**: **{earliest}** ({self._topo.get_name(earliest)})")
        else:
            lines.append("- 未检测到明显的异常传播链")

        if chain:
            lines.append("")
            lines.append("### 工艺流异常分数（从源头到目标）")
            lines.append("")
            lines.append("```")
            for did in chain:
                score = scores.get(did, 0)
                bar = "█" * min(int(score * 50), 40)
                marker = " ← 最早异常" if did == earliest else ""
                lines.append(f"  {did:5s} [{bar:<40s}] {score:.4f}{marker}")
            lines.append("```")

        lines.extend(["", "---", ""])
        return lines

    def _build_recommendations(self, analysis_result: Dict) -> List[str]:
        findings = analysis_result.get("findings", [])
        lines = [
            "## 💡 建议措施",
            "",
        ]

        if not findings:
            lines.append("当前无需特别处理，持续监控即可。")
            lines.extend(["", "---", ""])
            return lines

        recs = []
        for f in findings:
            ftype = f.get("type", "")
            device = f.get("device", "")

            if ftype == "high_volatility":
                recs.append(f"1. **排查 {device} 的设备稳定性**：检查传感器、供电、机械部件是否有间歇性故障")
            elif ftype == "propagation_source":
                recs.append(f"2. **优先排查 {device}**：该工位可能是异常传播源，建议停机检查其关键参数")
            elif ftype == "target_volatility":
                recs.append(f"3. **关注 {device} 自身波动**：目标设备存在较大波动，需确认是否为正常工艺波动")
            else:
                recs.append(f"- 建议关注 {device} 的 {ftype} 问题")

        if recs:
            for r in recs:
                lines.append(r)
                lines.append("")

        lines.extend(["---", ""])
        return lines

    def _build_raw_data(self, collected_data: Dict) -> List[str]:
        devices_data = collected_data.get("devices_data", {})
        if not devices_data:
            return []

        lines = [
            "## 📋 原始数据 (附录)",
            "",
        ]

        for did, records in devices_data.items():
            if not records:
                lines.append(f"### {did} — 无数据")
                lines.append("")
                continue
            lines.append(f"### {did} ({len(records)} 条)")
            lines.append("")
            lines.append("| 时间 | 字段 | 值 |")
            lines.append("|------|------|----|")
            for r in records[:50]:  # 最多 50 条
                t = str(r.get("_time", ""))[:19]
                f = r.get("_field", "")
                v = r.get("_value", "")
                lines.append(f"| {t} | {f} | {v} |")
            if len(records) > 50:
                lines.append(f"| ... | (省略 {len(records)-50} 条) | ... |")
            lines.append("")

        return lines

    def _build_footer(self, now: str) -> List[str]:
        return [
            "---",
            "",
            f"*报告由 seat-rca 自动生成 | {now}*",
        ]


# ── CLI ──
if __name__ == "__main__":
    import argparse
    import json as _json

    parser = argparse.ArgumentParser(description="RCA 报告生成器")
    parser.add_argument("--analysis-file", help="分析结果 JSON 文件路径")
    parser.add_argument("--collected-file", help="收集数据 JSON 文件路径")
    parser.add_argument("--target", default="Unknown", help="目标设备 ID")
    parser.add_argument("--output-dir", default="/tmp", help="报告输出目录")
    parser.add_argument("--include-raw", action="store_true", help="包含原始数据")

    args = parser.parse_args()

    analysis = {"target": args.target, "findings": [], "anomaly_propagation": {}}
    collected = None

    if args.analysis_file:
        with open(args.analysis_file, "r") as f:
            analysis = _json.load(f)
    if args.collected_file:
        with open(args.collected_file, "r") as f:
            collected = _json.load(f)

    gen = RcaReportGenerator(output_dir=args.output_dir)
    report = gen.generate(analysis, collected, include_raw_data=args.include_raw)

    filepath = gen.generate_and_save(analysis, collected, include_raw_data=args.include_raw)

    print(report)
    print(f"\n📄 报告已保存至: {filepath}")
