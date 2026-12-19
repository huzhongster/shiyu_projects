#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
海力故障数据分析工具 — 供 haili-fault-analysis subagent 调用

功能：
  1. 接收 Excel 文件路径和分析维度（H0-H3）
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
HAILI_SKILL_DIR = PROJECT_ROOT / "skills" / "company-fault-analysis" / "haili"
SCRIPTS_DIR = HAILI_SKILL_DIR / "scripts"
DATA_DIR = HAILI_SKILL_DIR / "data"
DEFAULT_OUTPUT_DIR = HAILI_SKILL_DIR / "data"

# 三台设备对应的默认 Excel
EQUIPMENT_FILES = {
    "pin_press": DATA_DIR / "工序1壳体压销.xlsx",
    "helium_leak": DATA_DIR / "工序15整机氦检.xlsx",
    "motor_noise": DATA_DIR / "工序18出荷-J.xlsx",
}

EQUIPMENT_NAMES = {
    "pin_press": "工序1 — 壳体压销",
    "helium_leak": "工序15 — 整机氦检",
    "motor_noise": "工序18 — 出荷电机噪音检测",
}

# 维度 → 脚本映射
ANALYSIS_TYPE_TO_SCRIPT = {
    "H0": SCRIPTS_DIR / "analyze.py",                    # 全维度综合分析（三台设备）
    "H1": SCRIPTS_DIR / "pin_press_analysis.py",         # 壳体压销分析
    "H2": SCRIPTS_DIR / "helium_leak_analysis.py",       # 整机氦检分析
    "H3": SCRIPTS_DIR / "motor_noise_analysis.py",       # 出荷电机噪音分析
    "H4": SCRIPTS_DIR / "stoppage_classification.py",    # 停机分级分析
    "H5": SCRIPTS_DIR / "quality_defect_analysis.py",    # 质量缺陷分析
    "H6": SCRIPTS_DIR / "parameter_correlation.py",      # 参数关联分析
}

ANALYSIS_TYPE_NAMES = {
    "H0": "全维度综合分析（壳体压销 + 整机氦检 + 电机噪音）",
    "H1": "壳体压销专项分析",
    "H2": "整机氦检专项分析",
    "H3": "出荷电机噪音专项分析",
    "H4": "停机分级分析",
    "H5": "质量缺陷分析",
    "H6": "参数关联分析",
}

# 每个维度对应的输出文件名
ANALYSIS_OUTPUT_FILES = {
    "H0": "海力故障分析报告.md",
    "H1": "壳体压销分析报告.md",
    "H2": "整机氦检分析报告.md",
    "H3": "电机噪音分析报告.md",
    "H4": "海力停机分级分析报告.md",
    "H5": "海力质量缺陷分析报告.md",
    "H6": "海力参数关联分析报告.md",
}

# 使用 data 目录（而非单个 Excel）作为输入的维度
DIR_INPUT_TYPES = {"H0", "H4", "H5", "H6"}


def run_haili_analysis(excel_path: str = "", analysis_type: str = "H0") -> str:
    """运行海力设备数据分析脚本，返回 Markdown 报告全文。

    这是供 haili-fault-analysis 子Agent 调用的核心工具函数。
    会使用 subprocess 实际执行 Python 分析脚本。

    Args:
        excel_path: Excel 数据文件路径，空字符串 = 根据 analysis_type 自动选择默认文件
        analysis_type: 分析维度，H0(全维度/默认) H1(壳体压销) H2(整机氦检) H3(电机噪音)

    Returns:
        Markdown 格式的完整分析报告文本
    """
    analysis_type = analysis_type.strip().upper()
    if analysis_type not in ANALYSIS_TYPE_TO_SCRIPT:
        analysis_type = "H0"

    script_path = ANALYSIS_TYPE_TO_SCRIPT[analysis_type]
    analysis_name = ANALYSIS_TYPE_NAMES[analysis_type]
    output_file = DEFAULT_OUTPUT_DIR / ANALYSIS_OUTPUT_FILES[analysis_type]

    # 确定输入路径
    # H0/H4/H5/H6 使用整个 data 目录；H1-H3 使用单台设备的 Excel 文件
    if analysis_type in DIR_INPUT_TYPES:
        excel_arg = str(DATA_DIR)
    elif not excel_path or not excel_path.strip():
        if analysis_type == "H1":
            excel_arg = str(EQUIPMENT_FILES["pin_press"])
        elif analysis_type == "H2":
            excel_arg = str(EQUIPMENT_FILES["helium_leak"])
        elif analysis_type == "H3":
            excel_arg = str(EQUIPMENT_FILES["motor_noise"])
        else:
            excel_arg = str(DATA_DIR)
    else:
        excel_arg = str((PROJECT_ROOT.parent / excel_path).resolve() if not Path(excel_path).is_absolute() else Path(excel_path).resolve())

    # 确保输出目录存在
    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # 检查脚本是否存在
    if not script_path.exists():
        return (
            f"# ❌ 海力设备数据分析失败\n\n"
            f"**错误**：找不到分析脚本 `{script_path}`。"
        )

    # 检查输入文件/目录
    if not Path(excel_arg).exists():
        return (
            f"# ❌ 海力设备数据分析失败\n\n"
            f"**错误**：找不到数据文件/目录 `{excel_arg}`。\n\n"
            f"请将海力设备数据文件放置到 `{DATA_DIR}` 或提供正确的文件路径。"
        )

    logger.info("[haili_analysis] 开始%s | type=%s path=%s", analysis_name, analysis_type, excel_arg)

    # H4/H5/H6 脚本使用 --input_dir/--output_dir（目录级参数），其余用 --input/--output（文件级）
    if analysis_type in {"H4", "H5", "H6"}:
        run_cmd = [
            sys.executable,
            str(script_path),
            "--input_dir", str(DATA_DIR),
            "--output_dir", str(DEFAULT_OUTPUT_DIR),
        ]
    else:
        run_cmd = [
            sys.executable,
            str(script_path),
            "--input", excel_arg,
            "--output", str(output_file),
        ]

    logger.info("[haili_analysis] 运行命令: %s", run_cmd)

    try:
        result = subprocess.run(
            run_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,  # 10分钟超时
            cwd=str(HAILI_SKILL_DIR),
        )
    except subprocess.TimeoutExpired:
        logger.error("[haili_analysis] 脚本执行超时")
        return (
            f"# ❌ 海力设备数据分析超时\n\n"
            f"分析维度：{analysis_name}\n"
            f"**错误**：脚本执行超过 10 分钟，已自动终止。\n"
            f"可能原因：数据量过大或系统负载过高。\n"
            f"建议：缩小数据范围后重试。"
        )

    logger.info("[haili_analysis] 脚本完成 | returncode=%d", result.returncode)

    if result.stderr:
        logger.warning("[haili_analysis] 脚本 stderr:\n%s", result.stderr.strip())

    # 即使 returncode != 0，也尝试读取输出文件
    if not output_file.exists():
        error_detail = result.stderr.strip() or result.stdout.strip() or "(无详细信息)"
        return (
            f"# ❌ 海力设备数据分析失败\n\n"
            f"分析维度：{analysis_name}\n"
            f"返回码：{result.returncode}\n\n"
            f"**错误详情**：\n```\n{error_detail[:2000]}\n```"
        )

    report = output_file.read_text(encoding="utf-8")
    logger.info("[haili_analysis] 返回报告 | len=%d", len(report))
    return report
