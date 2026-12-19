#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
产能效益分析工具 — 供 capacity-analysis subagent 调用

功能：
  1. 接收已生成的 Markdown 分析报告路径
  2. 调用 md2pdf.py 将 Markdown 转换为 PDF
  3. 返回结构化结果（包含 md/pdf 文件路径），供服务端构造下载链接
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ---- 路径配置 ----
PROJECT_ROOT = Path(__file__).resolve().parent.parent  # deepagent_plc/
MD2PDF_SCRIPT = PROJECT_ROOT / "skills" / "capacity-analysis" / "scripts" / "md2pdf.py"
DATA_DIR = PROJECT_ROOT / "data"

# 保证 core/* 可导入（本模块既被服务端 import，也被 CLI 直接执行）
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def append_efficiency_section(md_path: str | Path) -> bool:
    """在报告 Markdown 末尾追加「AI 人效价值分析」章节。

    数据来源：当前请求绑定的用量上下文（core.usage_tracker.get_current_usage），
    取 AI 实际耗时 × 折算系数得到等效节省工时，并按技能下钻。

    幂等：文件中已存在同名章节时跳过，避免重复追加。
    失败一律静默（报告生成不能因统计问题失败），返回是否追加成功。
    """
    try:
        from core.ai_efficiency import (
            SOURCE_REPORT,
            compute_savings,
            is_enabled,
            render_report_section,
        )

        if not is_enabled():
            return False

        md_file = Path(md_path)
        if not md_file.exists():
            return False
        text = md_file.read_text(encoding="utf-8", errors="ignore")
        if "AI 人效价值分析" in text:
            return False  # 已追加过，幂等

        from core.usage_tracker import get_current_usage
        ctx = get_current_usage()
        if ctx is None:
            return False

        intent = ctx.intent
        endpoint = ctx.endpoint
        savings = compute_savings(
            ctx.elapsed_ms(), intent=intent, endpoint=endpoint, source_type=SOURCE_REPORT,
        )
        if not savings:
            return False

        by_skill: list[dict[str, Any]] = []
        for skill_name, skill_ms in (ctx.skills_seen or {}).items():
            sk = compute_savings(skill_ms, intent=intent, endpoint=endpoint,
                                 skill_name=skill_name, source_type=SOURCE_REPORT)
            if not sk:
                continue
            by_skill.append({
                "dimension_value": skill_name,
                "event_count": 1,
                "saved_hours": sk["saved_hours"],
                "saved_value": sk["saved_value"],
            })
        by_skill.sort(key=lambda r: r["saved_hours"], reverse=True)

        summary = {
            "total_events": 1 + len(by_skill),
            "total_saved_hours": savings["saved_hours"] + sum(r["saved_hours"] for r in by_skill),
            "total_saved_value": savings["saved_value"] + sum(r["saved_value"] for r in by_skill),
            "currency": savings["currency"],
            "avg_multiplier": savings["multiplier"],
            "by_intent": [{
                "dimension_value": intent or "report",
                "event_count": 1,
                "saved_hours": savings["saved_hours"],
                "saved_value": savings["saved_value"],
            }],
            "by_skill": by_skill,
        }
        section = render_report_section(
            summary,
            note="本报告由 AI 分析生成，上表为等效人工工时与价值（口径见 "
                 "`config/ai_efficiency_config.json`），供人效评估参考。",
        )
        if not section:
            return False

        with open(md_file, "a", encoding="utf-8") as f:
            f.write("\n" + section)
        logger.info("[efficiency] 报告已附加人效章节 | md=%s saved_hours=%.2f",
                    md_file, summary["total_saved_hours"])
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("[efficiency] 报告附加人效章节失败（已跳过）| error=%s", e)
        return False


def finalize_capacity_report(md_path: str) -> str:
    """
    将 Markdown 分析报告转换为 PDF，并返回结构化文件路径。

    该工具会：
    1. 验证 Markdown 文件是否存在
    2. 调用 skills/capacity-analysis/scripts/md2pdf.py 将 MD 转换为 PDF
    3. 返回 JSON 结构（包含 md/pdf 路径），供服务端在 on_tool_end 中
       自动构造 /download 下载链接（格式: /download?filename=xxx）

    Args:
        md_path: Markdown 报告文件的绝对路径（或相对于 data/ 的路径），
                 如 '/root/projects/shiyu_project/deepagent_plc/data/capacity_analysis_report_20260531.md'

    Returns:
        JSON 字符串：{"result": true, "md": "...", "pdf": "..."}
        失败时返回：{"result": false, "error": "..."}
    """
    md_file = Path(md_path)

    # 如果传入的是相对路径，尝试从 data/ 目录查找
    if not md_file.is_absolute():
        md_file = DATA_DIR / md_path

    if not md_file.exists():
        return json.dumps({
            "result": False,
            "error": f"Markdown 报告文件不存在: {md_file}",
        }, ensure_ascii=False)

    # ── 报告末尾附加「AI 人效价值分析」章节（在 MD→PDF 之前，保证 PDF 同含）──
    append_efficiency_section(md_file)

    # 确定 PDF 输出路径
    pdf_file = md_file.with_suffix(".pdf")

    # 调用 md2pdf.py 转换
    logger.info("[finalize_capacity_report] 开始 MD→PDF 转换 | md=%s", md_file)
    try:
        result = subprocess.run(
            [sys.executable, str(MD2PDF_SCRIPT), str(md_file), str(pdf_file)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            logger.error("[finalize_capacity_report] MD→PDF 转换失败 | stderr=%s", result.stderr)
            return json.dumps({
                "result": False,
                "error": f"MD→PDF 转换失败: {result.stderr.strip()}",
            }, ensure_ascii=False)

        logger.info("[finalize_capacity_report] MD→PDF 转换成功 | pdf=%s", pdf_file)
    except subprocess.TimeoutExpired:
        logger.exception("[finalize_capacity_report] MD→PDF 转换超时")
        return json.dumps({
            "result": False,
            "error": "MD→PDF 转换超时（超过 120 秒）",
        }, ensure_ascii=False)
    except Exception as e:
        logger.exception("[finalize_capacity_report] MD→PDF 转换异常")
        return json.dumps({
            "result": False,
            "error": f"MD→PDF 转换异常: {str(e)}",
        }, ensure_ascii=False)

    if not pdf_file.exists():
        return json.dumps({
            "result": False,
            "error": f"PDF 文件未生成: {pdf_file}",
        }, ensure_ascii=False)

    # 构造虚拟路径（相对于仓库根，以 / 开头）
    # 服务端 on_tool_end 解析 md/pdf key 后，提取文件名传给 /download 端点
    try:
        repo_root = PROJECT_ROOT.parent  # shiyu_project/
        virt_md = "/" + md_file.resolve().relative_to(repo_root).as_posix()
    except Exception:
        virt_md = str(md_file)

    try:
        virt_pdf = "/" + pdf_file.resolve().relative_to(repo_root).as_posix()
    except Exception:
        virt_pdf = str(pdf_file)

    return json.dumps({
        "result": True,
        "md": virt_md,
        "pdf": virt_pdf,
    }, ensure_ascii=False)


# ============================================================
# 命令行入口（独立测试用）
# ============================================================
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python capacity_tools.py <md_path>")
        print("示例: python capacity_tools.py data/capacity_analysis_report.md")
        sys.exit(1)

    result = finalize_capacity_report(sys.argv[1])
    print(result)
