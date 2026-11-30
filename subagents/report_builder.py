# -*- coding: utf-8 -*-
"""subagents.report_builder — 报告编排子 Agent。

对应源项目的 complex-analysis：源项目把它当"复杂算法分析"，本项目把它收敛为
**报告编排**——把已经算出的结论组织成可交付文件，落 ``log/output/<thread_id>/``。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("report_builder_prompt.md")

REPORT_BUILDER_SUBAGENT: SubAgent = {
    "name": "report-builder",
    "description": (
        "分析报告编排专家。负责把已经得出、已经有工具输出支撑的结论，"
        "编排成一份带「数据基础与质量闸门 → 指标就绪度 → 主体分析 → 结论与建议 → "
        "口径与局限」结构的 Markdown 报告，落到 log/output/<thread_id>/ 并调用 "
        "finalize_report 生成可下载文件。典型触发：生成报告 / 巡检 / 体检 / 综合评估 / "
        "整体运行概况 / OEE 就绪度评估。\n"
        "本子 Agent 不重新分析：每个板块的数字都必须来自本轮已有的一次工具调用或"
        "技能脚本输出；缺数据的板块如实写「数据不足、未出结论」，不得补齐。"
        "必须原样搬运 caveats、confidence、status，并在「口径与局限」里"
        "列明单日数据、78 点位无规范限、状态与报警表 0 行、真空哨兵值、"
        "无缺陷标签、53 个恒定点位这 6 条限制。\n"
        "不适用：只要一句结论的简单问答（直接回答即可）、只要单指标数值"
        "（走 ts-query / capability-analysis）、需要新建分析（先让对应分析子 Agent 出结论）。\n"
        "硬性约束：不许编造数字；不许把 success=true 写成指标合格；"
        "不许省略「口径与局限」；不许写「产线运行良好」这类无依据空话；"
        "不许把报告写到 log/output/ 之外（dict/ conf/ skills/ 一律只读）。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["REPORT_BUILDER_SUBAGENT", "SYSTEM_PROMPT"]
