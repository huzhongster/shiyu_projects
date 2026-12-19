#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
安道拓故障数据分析工具 — 供 fault-analysis subagent 调用

功能：
  1. 接收 Excel 文件路径和分析维度（L0-L6）
  2. 运行对应的分析脚本
  3. 读取生成的 Markdown 报告并返回
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

# ---- 路径配置 ----
PROJECT_ROOT = Path(__file__).resolve().parent.parent  # deepagent_plc/
FAULT_SKILL_DIR = PROJECT_ROOT / "skills" / "company-fault-analysis" / "adient"
SCRIPTS_DIR = FAULT_SKILL_DIR / "scripts"
DEFAULT_EXCEL = FAULT_SKILL_DIR / "data" / "故障信息.xlsx"
DEFAULT_OUTPUT_DIR = FAULT_SKILL_DIR / "data"

# 维度 → 脚本映射
ANALYSIS_TYPE_TO_SCRIPT = {
    "L0": SCRIPTS_DIR / "analyze.py",           # 全维度综合分析
    "L1": SCRIPTS_DIR / "station_deep.py",       # 工位深度分析
    "L2": SCRIPTS_DIR / "alarm_correlation.py",  # 报警关联分析
    "L3": SCRIPTS_DIR / "time_pattern.py",       # 时间模式分析
    "L4": SCRIPTS_DIR / "reliability.py",        # 可靠性分析 (MTBF/MTTR)
    "L5": SCRIPTS_DIR / "alarm_classify.py",     # 报警分类与帕累托
    "L6": SCRIPTS_DIR / "plc_deep.py",           # PLC深度分析
}

ANALYSIS_TYPE_NAMES = {
    "L0": "全维度综合分析",
    "L1": "工位深度分析",
    "L2": "报警关联分析",
    "L3": "时间模式分析",
    "L4": "可靠性分析(MTBF/MTTR)",
    "L5": "报警分类与帕累托",
    "L6": "PLC深度分析",
}

# 每个维度对应的输出文件名
ANALYSIS_OUTPUT_FILES = {
    "L0": "故障分析报告.md",
    "L1": "工位深度分析.md",
    "L2": "报警关联分析.md",
    "L3": "时间模式分析.md",
    "L4": "可靠性分析.md",
    "L5": "报警分类分析.md",
    "L6": "PLC深度分析.md",
}


def run_fault_analysis(excel_path: str = "", analysis_type: str = "L0") -> str:
    """运行安道拓故障数据分析脚本，返回 Markdown 报告全文。

    这是供 fault-analysis 子Agent 调用的核心工具函数。
    会使用 subprocess 实际执行 Python 分析脚本。

    Args:
        excel_path: Excel 故障数据文件路径，空字符串 = 使用默认路径
        analysis_type: 分析维度，L0(全维度/默认) L1-L6(专项)

    Returns:
        Markdown 格式的完整分析报告文本
    """
    # 解析路径
    if not excel_path or not excel_path.strip():
        excel_path = str(DEFAULT_EXCEL)

    excel_full = (PROJECT_ROOT.parent / excel_path).resolve() if not Path(excel_path).is_absolute() else Path(excel_path).resolve()

    analysis_type = analysis_type.strip().upper()
    if analysis_type not in ANALYSIS_TYPE_TO_SCRIPT:
        analysis_type = "L0"

    script_path = ANALYSIS_TYPE_TO_SCRIPT[analysis_type]
    analysis_name = ANALYSIS_TYPE_NAMES[analysis_type]
    output_file = DEFAULT_OUTPUT_DIR / ANALYSIS_OUTPUT_FILES[analysis_type]

    # 确保输出目录存在
    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # 检查输入文件
    if not excel_full.exists():
        return (
            f"# ❌ 安道拓故障数据分析失败\n\n"
            f"**错误**：找不到 Excel 文件 `{excel_full}`。\n\n"
            f"请将故障数据文件放置到 `{excel_full}` 或提供正确的文件路径。"
        )

    # 检查脚本是否存在
    if not script_path.exists():
        return (
            f"# ❌ 安道拓故障数据分析失败\n\n"
            f"**错误**：找不到分析脚本 `{script_path}`。"
        )

    logger.info("[fault_analysis] 开始%s | type=%s excel=%s", analysis_name, analysis_type, excel_full)

    run_cmd = [
        sys.executable,
        str(script_path),
        "--input", str(excel_full),
        "--output", str(output_file),
    ]

    logger.info("[fault_analysis] 运行命令: %s", run_cmd)

    try:
        result = subprocess.run(
            run_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,  # 10分钟超时
            cwd=str(FAULT_SKILL_DIR),
        )
    except subprocess.TimeoutExpired:
        logger.error("[fault_analysis] 脚本执行超时")
        return (
            f"# ❌ 安道拓故障数据分析超时\n\n"
            f"分析维度：{analysis_name}\n"
            f"**错误**：脚本执行超过 10 分钟，已自动终止。\n"
            f"可能原因：数据量过大或系统负载过高。\n"
            f"建议：缩小数据范围后重试。"
        )

    logger.info("[fault_analysis] 脚本完成 | returncode=%d", result.returncode)

    if result.stderr:
        logger.warning("[fault_analysis] 脚本 stderr:\n%s", result.stderr.strip())

    # 即使 returncode != 0，也尝试读取输出文件（部分脚本可能抛异常但仍有输出）
    if not output_file.exists():
        error_detail = result.stderr.strip() or result.stdout.strip() or "(无详细信息)"
        return (
            f"# ❌ 安道拓故障数据分析失败\n\n"
            f"分析维度：{analysis_name}\n"
            f"返回码：{result.returncode}\n\n"
            f"**错误详情**：\n```\n{error_detail[:2000]}\n```"
        )

    report_content = output_file.read_text(encoding="utf-8", errors="replace")

    logger.info("[fault_analysis] %s完成 | report_len=%d", analysis_name, len(report_content))

    return report_content
