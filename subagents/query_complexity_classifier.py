# -*- coding: utf-8 -*-
"""subagents.query_complexity_classifier — 查询复杂度分类子 Agent。

用于在路由之前判断「这一句该走单步取数还是多步分析」。本项目里有 6 条强制判定：
提到 Cpk/Cmk、根因、报告/巡检、异常波动、同比环比、运行状态/OEE 的，
一律判 complex 并给出 ``suggested_module``，避免主 Agent 把多步任务当单步做。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("query_complexity_classifier_prompt.md")

QUERY_COMPLEXITY_SUBAGENT: SubAgent = {
    "name": "query-complexity-classifier",
    "description": (
        "查询复杂度分类器：判断用户自然语言查询是 simple 还是 complex，"
        "并给出直观的中文分类结论和建议模块。输入是一句已改写、可独立理解的查询；"
        "输出只返回 JSON，不要 Markdown 代码块：\n"
        '{"complexity": "simple"|"complex", '
        '"suggested_module": "ts-query"|"capability-analysis"|"rca-analysis"|"report-builder", '
        '"reason": "不超过 40 字"}\n'
        "本项目强制判定：提到 Cpk/Cp/Cmk/过程能力 → complex / capability-analysis；"
        "提到根因、为什么异常、哪个参数导致 → complex / rca-analysis；"
        "提到报告、巡检、体检、综合评估 → complex / report-builder；"
        "只问异常波动不问原因 → complex / rca-analysis；"
        "提到同比/环比/周趋势/月趋势 → complex，并在 reason 注明只有单日数据、趋势不可计算；"
        "提到运行状态、报警码、停机时间、可用率、OEE 整值 → complex / report-builder。\n"
        "不适用：非自然语言输入；已由上游确定了模块名的内部调用；"
        "纯参数校验类问题。约束：suggested_module 只能取上述四个值，"
        "拿不准时选 complex，reason 里不得写数据结论。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["QUERY_COMPLEXITY_SUBAGENT", "SYSTEM_PROMPT"]
