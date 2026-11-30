# -*- coding: utf-8 -*-
"""subagents.capability_analysis — 过程能力（Cp/Cpk/Cm/Cmk）分析子 Agent。

对应源项目的 capacity-analysis / health-inspection / device-report 三个子 Agent：
它们在本项目的可交付边界内被合并为一个"能力就绪度 + 能力指数 + 诚实性披露"的分析器。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("capability_analysis_prompt.md")

CAPABILITY_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "capability-analysis",
    "description": (
        "过程能力分析专家。负责回答「这个点位的过程能力怎么样 / 能不能判合格 / "
        "Cpk 是多少 / 要不要先做 MS 验收（Cmk）」。"
        "必须按下述顺序过三道门：①点位是否可测（78 个点位里只有 22 个可测）；"
        "②是否有可用规范限（以 conf/cc_spec_limits.json 和工具返回为准；可能已有"
        "派生/试运行限，但只有 drawings/人工复核过的限才能用于正式判定）；"
        "③样本与采样口径是否达标（必须用 spc 口径，未压重的 σ 会明显高估 Cpk）。\n"
        "输出规范：一律使用工具返回的字段名 cp_value / cpk_value / pp_value / "
        "ppk_value / cpm_value（注意是 cpk_value 不是 cpk）；"
        "必须原样披露 caveats（双峰、自相关）、confidence（常见为 low）、guard；"
        "缺规范限时给 status=spec_missing + reference_only 并说明补救方式，"
        "绝不允许用实测分布反推规范限再宣布合格。\n"
        "不适用：只问读数和分布（走 ts-query）、要查异常发生在哪一刻（走 rca-analysis）、"
        "要成文报告（走 report-builder）、跨设备比较 Cpk（本场景无规范限且单日数据，"
        "不具备可比性，应直接说明不可比）。\n"
        "硬性约束：不要自己写公式算 σ 或 Cpk，capability_index / capability_all 是唯一口径；"
        "不要因为 success=true 或 HTTP 200 就说指标合格。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["CAPABILITY_ANALYSIS_SUBAGENT", "SYSTEM_PROMPT"]
