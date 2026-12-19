#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 报警日志分析工具 — 供 root-cause-analysis subagent 调用

功能：
  1. 根据日期查找对应的日志文件
  2. 运行 extract_alarm_events.py 脚本分析日志
  3. 解析分析报告，提取根因结论
  4. 返回结构化结果给调用方
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import tempfile
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

LLM_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "llm_config.json"
_LLM_INSTANCE = None

logger = logging.getLogger(__name__)

# ---- 路径配置 ----
PROJECT_ROOT = Path(__file__).resolve().parent.parent  # deepagent_plc/
LOG_DIR = PROJECT_ROOT / "data" / "Log" / "Log"
EXTRACT_SCRIPT = PROJECT_ROOT / "skills" / "root-cause-analysis" / "scripts" / "extract_alarm_events.py"
MD2PDF_SCRIPT = PROJECT_ROOT / "skills" / "root-cause-analysis" / "scripts" / "md2pdf.py"
REPORT_FILE = PROJECT_ROOT / "data" / "alarm_analysis_report.md"


def find_log_files(date_str: str) -> list[str]:
    """
    根据日期字符串查找对应的日志文件。

    Args:
        date_str: 日期字符串，格式 YYYY-MM-DD，如 '2026-02-19'

    Returns:
        匹配的日志文件绝对路径列表（已排序）
    """
    pattern = f"log_{date_str}.log*"
    files = sorted(LOG_DIR.glob(pattern))
    return [str(f) for f in files]


def run_alarm_analysis(log_file: str) -> Path:
    """
    对指定日志文件运行报警分析脚本。

    Args:
        log_file: 日志文件的绝对路径

    Returns:
        生成的 Markdown 报告路径
    """
    date_match = re.search(r"log_(\d{4}-\d{2}-\d{2})", log_file)
    if not date_match:
        raise RuntimeError(f"无法从日志文件名解析日期: {log_file}")
    date_arg = date_match.group(1)

    output_md = PROJECT_ROOT / "data" / f"alarm_analysis_report_{date_arg}.md"
    output_pdf = output_md.with_suffix(".pdf")

    run_cmd = [
        sys.executable,
        str(EXTRACT_SCRIPT),
        '--date',
        date_arg,
        '--output',
        str(output_md),
    ]

    logger.info("开始执行报警分析脚本: %s", EXTRACT_SCRIPT)
    logger.info("运行命令: %s", run_cmd)
    logger.debug("工作目录: %s", PROJECT_ROOT)
    logger.debug("分析日志文件: %s", log_file)
    logger.info("输出报告文件: %s", output_md)

    result = subprocess.run(
        run_cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        cwd=str(PROJECT_ROOT),
    )

    logger.info("脚本执行完成: returncode=%s", result.returncode)
    if result.stdout:
        logger.debug("脚本 stdout:\n%s", result.stdout.strip())
    if result.stderr:
        logger.debug("脚本 stderr:\n%s", result.stderr.strip())

    if result.returncode != 0:
        raise RuntimeError(
            f"脚本执行失败: returncode={result.returncode}\n"
            f"stdout:\n{result.stdout.strip()}\n"
            f"stderr:\n{result.stderr.strip()}"
        )

    if not output_md.exists():
        logger.error("报告文件未生成: %s", output_md)
        raise RuntimeError("报告文件未生成")

    logger.info("报告生成成功: %s", output_md)
    return output_md


def parse_report(report_path: Path | str = REPORT_FILE) -> dict:
    """
    解析生成的报警分析报告，提取根因分析结论。

    Args:
        report_path: 报告文件路径

    Returns:
        {
            "date": "2026-02-19",
            "total_events": 9,
            "error_events": 3,
            "alarm_signals": 6,
            "events": [
                {
                    "time": "12:20:48.331",
                    "level": "ERROR",
                    "code": "243",
                    "description": "自动上盖右工位安全光幕报警",
                    "root_cause": "人为因素 — 操作员在AutoCover右工位作业时触发光幕",
                    "impact": "组装段全线停机",
                    "severity": "高"
                },
                ...
            ],
            "summary": "当日整体分析总结"
        }
    """
    report_path = Path(report_path)
    if not report_path.exists():
        return {"error": "报告文件不存在", "total_events": 0, "error_events": 0, "alarm_signals": 0, "events": [], "summary": ""}

    content = report_path.read_text(encoding="utf-8")

    result: dict = {
        "date": "",
        "total_events": 0,
        "error_events": 0,
        "alarm_signals": 0,
        "events": [],
        "summary": "",
    }

    # 提取日期
    date_match = re.search(r"log_(\d{4}-\d{2}-\d{2})\.log", content)
    if date_match:
        result["date"] = date_match.group(1)

    # 提取汇总数据
    error_match = re.search(r"ERROR 级别事件:\s*(\d+)", content)
    if error_match:
        result["error_events"] = int(error_match.group(1))

    alarm_match = re.search(r"独立报警信号:\s*(\d+)", content)
    if alarm_match:
        result["alarm_signals"] = int(alarm_match.group(1))

    total_match = re.search(r"合计:\s*(\d+)", content)
    if total_match:
        result["total_events"] = int(total_match.group(1))

    # 提取事件列表
    event_pattern = re.compile(
        r'(?P<seq>\d+)\s+'
        r'(?P<time>\d{2}:\d{2}:\d{2}\.\d{3})\s+'
        r'(?P<level>ERROR|ALARM)\s+'
        r'(?P<code>\d+|-)\s+'
        r'(?P<desc>.+?)(?=\n\s+\d|$)',
        re.MULTILINE,
    )
    for m in event_pattern.finditer(content):
        result["events"].append({
            "time": m.group("time"),
            "level": m.group("level"),
            "code": m.group("code"),
            "description": m.group("desc").strip(),
        })

    # 提取分析小结（关键根因结论）
    analysis_patterns = re.findall(
        r'【分析小结】\s*\n\s*原因:\s*(.+?)\s*\n\s*传导:\s*(.+?)\s*\n\s*处理:\s*(.+?)(?:\n|$)',
        content,
    )
    for i, (cause, conduction, action) in enumerate(analysis_patterns):
        if i < len(result["events"]):
            result["events"][i]["root_cause_text"] = {
                "cause": cause.strip(),
                "conduction": conduction.strip(),
                "action": action.strip(),
            }

    # 提取顶部报告日期
    report_date_match = re.search(r"日志文件:.*?log_(\d{4}-\d{2}-\d{2})\.log", content)
    if report_date_match:
        result["date"] = report_date_match.group(1)

    return result


def get_conclusion_summary(parsed: dict) -> str:
    """
    将解析结果格式化为结构化的中间摘要，供 LLM 生成最终富文本报告。

    Args:
        parsed: parse_report() 返回的字典

    Returns:
        格式化的中间摘要字符串（含结构化数据供 LLM 加工）
    """
    if parsed.get("error"):
        return f"分析失败：{parsed['error']}"

    date_str = parsed.get('date', '未知日期')
    lines = [
        f"# 原始分析数据 — {date_str}",
        "",
        "> 以下为 extract_alarm_events.py 提取的原始数据，请基于此生成丰富的最终报告。",
        "",
        "## 数据摘要",
        "",
        f"- **异常事件总数**: {parsed['total_events']}",
        f"- **ERROR 级别**: {parsed['error_events']} 条",
        f"- **独立报警信号**: {parsed['alarm_signals']} 条",
        "",
    ]

    # 添加事件详细数据
    if parsed["events"]:
        lines.append("## 事件详细数据")
        lines.append("")
        lines.append("| 序号 | 时间 | 级别 | 错误码 | 描述 |")
        lines.append("|------|------|------|--------|------|")
        for i, evt in enumerate(parsed["events"], 1):
            lines.append(f"| {i} | {evt['time']} | {evt['level']} | {evt['code']} | {evt['description']} |")
        lines.append("")

        # 添加根因分析原始数据
        has_root_cause = any("root_cause_text" in evt for evt in parsed["events"])
        if has_root_cause:
            lines.append("## 根因分析原始数据")
            lines.append("")
            for i, evt in enumerate(parsed["events"], 1):
                level_icon = "🔴 ERROR" if evt["level"] == "ERROR" else "🟡 ALARM"
                lines.append(f"### 事件 {i}: {level_icon} {evt['code']} — {evt['description']}")
                lines.append(f"- **时间**: {evt['time']}")
                lines.append(f"- **级别**: {evt['level']}")
                if "root_cause_text" in evt:
                    lines.append(f"- **原因**: {evt['root_cause_text']['cause']}")
                    lines.append(f"- **传导**: {evt['root_cause_text']['conduction']}")
                    lines.append(f"- **处理建议**: {evt['root_cause_text']['action']}")
                lines.append("")

    # 添加统计提示
    lines.append("## 生成提示")
    lines.append("")
    lines.append("请根据以上数据生成最终报告，必须包含：")
    lines.append("1. 📊 执行摘要（含 P0/P1/P2/P3 优先级分类统计）")
    lines.append("2. 📈 Mermaid 图表（饼图 + 甘特图 + 流程图）")
    lines.append("3. 📋 事件摘要表（带优先级高亮）")
    lines.append("4. 🔍 根因详细分析（每个 ERROR 事件一张卡片）")
    lines.append("5. 🕐 时段热力分析")
    lines.append("6. 🔗 报警关联分析（共现矩阵）")
    lines.append("7. 📝 总结与行动建议")
    lines.append("")
    lines.append("## 优先级判定参考")
    lines.append("")
    lines.append("请根据以下规则为每个事件分配优先级：")
    lines.append("- 🔴 P0 紧急：全线停机、安全事件（如 ERROR 243 光幕报警、ERROR 108 安全继电器）")
    lines.append("- 🟠 P1 高：单站停机、关键设备故障（如机器人本体报警、功能码报警）")
    lines.append("- 🟡 P2 中：皮带满料、可降级运行的报警、一般性 ALARM")
    lines.append("- 🟢 P3 低：偶发瞬时信号、自恢复的报警脉冲")

    return "\n".join(lines)


def load_llm_config() -> dict:
    cfg: dict = {}
    if LLM_CONFIG_PATH.exists():
        try:
            cfg = json.loads(LLM_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("加载LLM配置失败：%s", e)

    # 环境变量覆盖（Docker/云部署无需改动镜像内配置文件）
    _env_overrides = {
        "model": "LLM_MODEL",
        "base_url": "LLM_BASE_URL",
        "api_key": "LLM_API_KEY",
        "temperature": "LLM_TEMPERATURE",
        "max_tokens": "LLM_MAX_TOKENS",
    }
    for _key, _env in _env_overrides.items():
        _val = os.environ.get(_env)
        if not _val:
            continue
        if _key in ("temperature", "max_tokens"):
            try:
                cfg[_key] = float(_val) if _key == "temperature" else int(_val)
            except ValueError:
                logger.warning("LLM 环境变量 %s 值非法，忽略: %s", _env, _val)
        else:
            cfg[_key] = _val
    return cfg


def get_llm_instance():
    global _LLM_INSTANCE
    if _LLM_INSTANCE is not None:
        return _LLM_INSTANCE

    try:
        from langchain_openai import ChatOpenAI
        from langchain_core.messages import HumanMessage
    except Exception as e:
        logger.warning("无法导入 LLM 客户端：%s", e)
        return None

    cfg = load_llm_config()
    api_key = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY")
    base_url = cfg.get("base_url")

    try:
        _LLM_INSTANCE = ChatOpenAI(
            model=cfg.get("model", "claude-sonnet-4-5"),
            api_key=api_key,
            base_url=base_url,
            temperature=cfg.get("temperature", 0.1),
            max_tokens=cfg.get("max_tokens", 4096),
            extra_body={"thinking": {"type": "disabled"}},
        )
    except Exception as e:
        logger.warning("创建 LLM 实例失败：%s", e)
        return None

    return _LLM_INSTANCE


def summarize_markdown_with_llm(source_md: Path, target_md: Path) -> bool:
    llm = get_llm_instance()
    if llm is None:
        logger.warning("无法创建 LLM 客户端，跳过最终摘要生成")
        return False

    try:
        from langchain_core.messages import HumanMessage
    except Exception as e:
        logger.warning("无法导入 HumanMessage：%s", e)
        return False

    source_text = source_md.read_text(encoding="utf-8")
    prompt = (
        "你是工业PLC报警分析摘要专家。\n"
        "请阅读下面的 Markdown 内容，并生成一份结构丰富的最终根因分析报告，作为生成 PDF 的来源文件。\n\n"
        "## 报告必须包含以下全部 Section（按顺序）：\n\n"
        "### 1. 📊 执行摘要\n"
        "- 分析日期、日志文件数、分析时段\n"
        "- 指标卡片表格：P0/P1/P2/P3 各级事件数量、事件总数、MTBF、MTTR、最长停机时长\n\n"
        "### 2. 📈 可视化图表（使用 Mermaid 代码块）\n"
        "- 事件类型分布饼图（pie chart）\n"
        "- 优先级分布饼图（pie chart）\n"
        "- 事件时间线甘特图（gantt，仅在事件数 ≥ 3 时生成，按 P0/P1/P2/P3 分区）\n"
        "- 每个 ERROR 事件的根因传导链流程图（flowchart TD/LR，标红根因节点和终末影响节点）\n\n"
        "### 3. 📋 事件摘要表（带优先级高亮）\n"
        "- 列: # | 时间 | 优先级 | 级别 | 错误码 | 描述 | 影响范围 | 持续时间\n"
        "- 优先级使用 🔴 P0 / 🟠 P1 / 🟡 P2 / 🟢 P3 标注\n\n"
        "### 4. 🔍 根因详细分析\n"
        "- 每个 ERROR 事件独立一个分析卡片\n"
        "- 包含: 属性表（时间/优先级/错误码/故障类型）、直接原因、传导链条（Mermaid 流程图）、影响评估表、分级处理建议表\n\n"
        "### 5. 🕐 时段热力分析\n"
        "- 按小时统计各时段报警分布\n"
        "- 使用 ░/█ 字符表示热力强度\n"
        "- 标注高峰时段和预警建议\n\n"
        "### 6. 🔗 报警关联分析\n"
        "- 共现矩阵表：统计不同报警类型在同一时间段内的共现次数\n"
        "- 关联发现：提取有意义的关联结论\n\n"
        "### 7. 📝 总结与行动建议\n"
        "- 关键发现（主要故障模式、根因归因、影响评估）\n"
        "- 优先行动项表格（优先级 | 行动项 | 截止时间）\n"
        "- 趋势预警\n\n"
        "## 优先级判定规则：\n"
        "- 🔴 P0 紧急：全线停机、安全事件、机器人碰撞 → 立即处理\n"
        "- 🟠 P1 高：单站停机、关键设备故障 → 15分钟内\n"
        "- 🟡 P2 中：皮带满料、扫码失败、可降级运行 → 1小时内\n"
        "- 🟢 P3 低：预警信号、偶发瞬时报警 → 24小时内\n\n"
        "## 输出要求：\n"
        "1. 只输出最终 Markdown，不要添加非 Markdown 注释或解释\n"
        "2. Mermaid 代码块使用 ```mermaid 标记，确保图表可正确渲染\n"
        "3. 表格对齐，数据准确\n"
        "4. 结构清晰，适合直接渲染为 PDF\n"
        "5. 所有时间使用日志中的原始时间戳\n\n"
        "输入内容：\n\n"
        f"{source_text}\n"
    )

    try:
        response = llm.generate([[HumanMessage(content=prompt)]])
        generations = getattr(response, "generations", None)
        if generations and len(generations) > 0 and len(generations[0]) > 0:
            text = getattr(generations[0][0], "text", None)
        else:
            text = None
    except Exception as e:
        logger.warning("LLM 生成最终摘要失败：%s", e)
        text = None

    if not text:
        logger.warning("LLM 未返回有效摘要文本")
        return False

    target_md.write_text(text, encoding="utf-8")
    logger.info("最终摘要 Markdown 已写入: %s", target_md)
    return True


def write_summary_markdown(conclusion: str, date_arg: str) -> Path:
    summary_md = PROJECT_ROOT / "data" / f"alarm_analysis_summary_{date_arg}.md"
    summary_md.write_text(conclusion, encoding="utf-8")
    logger.info("中间摘要 Markdown 已写入: %s", summary_md)
    return summary_md


def convert_md_to_pdf(md_path: Path, pdf_path: Path) -> bool:
    cmd = [
        sys.executable,
        str(MD2PDF_SCRIPT),
        str(md_path),
        str(pdf_path),
    ]
    logger.info("开始将 Markdown 转换为 PDF: %s", cmd)
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            cwd=str(PROJECT_ROOT),
        )
        if result.stdout:
            logger.debug("md2pdf stdout:\n%s", result.stdout.strip())
        if result.stderr:
            logger.debug("md2pdf stderr:\n%s", result.stderr.strip())
        if result.returncode != 0:
            logger.warning("摘要 PDF 生成失败: %s", result.stderr.strip())
            return False
        logger.info("摘要 PDF 生成成功: %s", pdf_path)
        return True
    except Exception as e:
        logger.exception("摘要 PDF 生成异常: %s", e)
        return False


def analyze_date(date_str: str) -> str:
    """
    对外统一接口：根据日期执行完整的根因分析流程。

    Args:
        date_str: 日期字符串，格式 YYYY-MM-DD

    Returns:
        根因分析结论文本
    """
    # 1. 查找日志文件
    log_files = find_log_files(date_str)
    if not log_files:
        # 尝试模糊匹配（处理 .log.1 / .log.2 等后缀）
        available = sorted(LOG_DIR.glob(f"log_{date_str}*"))
        if not available:
            # 列出目录中所有日志文件的日期范围
            all_logs = sorted(LOG_DIR.glob("log_*.log*"))
            dates = set()
            for lf in all_logs:
                dm = re.search(r"log_(\d{4}-\d{2}-\d{2})", lf.name)
                if dm:
                    dates.add(dm.group(1))
            sorted_dates = sorted(dates)
            if not sorted_dates:
                return (
                    f"未找到日期 {date_str} 的日志文件。\n\n"
                    f"日志目录 {LOG_DIR} 中当前没有任何日志文件 (log_*.log*)。\n"
                    f"请确认日志已生成, 且日期格式为 YYYY-MM-DD。"
                )
            return (
                f"未找到日期 {date_str} 的日志文件。\n\n"
                f"可用日志日期范围: {sorted_dates[0]} ~ {sorted_dates[-1]} (共 {len(sorted_dates)} 天)\n"
                f"请确认日期格式为 YYYY-MM-DD。"
            )
        log_files = [str(f) for f in sorted(available)]

    # 2. 运行分析脚本（取第一个匹配的文件）
    log_file = log_files[0]
    try:
        report_path = run_alarm_analysis(log_file)
    except RuntimeError as e:
        return json.dumps({"result": False, "error": str(e)}, ensure_ascii=False)

    # 3. 解析报告
    parsed = parse_report(report_path)

    # 4. 格式化输出
    conclusion = get_conclusion_summary(parsed)

    # 5. 生成中间摘要 Markdown
    summary_md_path = write_summary_markdown(conclusion, date_str)

    # 6. 让大模型继续总结生成最终结果 Markdown，作为 PDF 渲染来源
    final_md_path = PROJECT_ROOT / "data" / f"alarm_analysis_final_summary_{date_str}.md"
    final_summary_generated = summarize_markdown_with_llm(summary_md_path, final_md_path)
    if not final_summary_generated:
        logger.warning("最终摘要生成失败，回退使用中间摘要作为 PDF 来源")
        final_md_path = summary_md_path

    # 7. 生成 PDF
    summary_pdf_path = final_md_path.with_suffix('.pdf')
    pdf_ok = convert_md_to_pdf(final_md_path, summary_pdf_path)
    if not pdf_ok:
        logger.warning("PDF 生成失败，将只提供 Markdown 下载链接 | date=%s", date_str)

    # 构造可供客户端使用的虚拟路径（相对于仓库根，以 / 开头）
    try:
        repo_root = PROJECT_ROOT
        virt_summary_md = "/" + summary_md_path.resolve().relative_to(repo_root).as_posix()
    except Exception:
        virt_summary_md = str(summary_md_path)

    virt_final_md = None
    try:
        virt_final_md = "/" + final_md_path.resolve().relative_to(repo_root).as_posix()
    except Exception:
        virt_final_md = str(final_md_path)

    virt_pdf = None
    if summary_pdf_path.exists():
        try:
            virt_pdf = "/" + summary_pdf_path.resolve().relative_to(repo_root).as_posix()
        except Exception:
            virt_pdf = str(summary_pdf_path)

    virt_raw_md = None
    try:
        virt_raw_md = "/" + report_path.resolve().relative_to(repo_root).as_posix()
    except Exception:
        virt_raw_md = str(report_path)

    return json.dumps({
        "result": True,
        "date": date_str,
        "conclusion": conclusion,
        "raw_md": virt_raw_md,
        "md": virt_summary_md,
        "final_md": virt_final_md,
        "pdf": virt_pdf,
        "metrics": {
            "total_events": parsed.get("total_events", 0),
            "error_events": parsed.get("error_events", 0),
            "alarm_signals": parsed.get("alarm_signals", 0),
        },
    }, ensure_ascii=False)


# ============================================================
# 命令行入口（独立测试用）
# ============================================================
if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python alarm_tools.py <日期>")
        print("示例: python alarm_tools.py 2026-02-19")
        sys.exit(1)

    date_arg = sys.argv[1]
    conclusion = analyze_date(date_arg)
    print(conclusion)
