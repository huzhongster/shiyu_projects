# -*- coding: utf-8 -*-
"""subagents.rca_analysis — 异常扫描与根因归因子 Agent。

对应源项目的 compare-analysis + complex-analysis：本项目不使用"对比历史报表"来归因，
而是「先确认异常 → 再沿压射链路 L1→L5 找候选上游 → 六因子打分给 A/B/C/D 可信度」。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("rca_analysis_prompt.md")

RCA_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "rca-analysis",
    "description": (
        "异常扫描与根因归因专家。负责回答「这里有没有异常 / 哪个参数把它拖坏了 / "
        "为什么循环时间突然变长 / 是哪一层出的问题」。"
        "工作顺序固定：①用多方法投票（MAD / IQR / 滚动残差 / Z 分数）+ 结构信号"
        "（突变点 / 累积和）确认异常确实存在，并给出时刻与偏离幅度；"
        "②沿 L1 能源液压 → L2 压射运动 → L3 充型 → L4 增压凝固 → L5 产出 的链路"
        "找候选上游，逐模最近邻对齐后算相关与滞后；"
        "③用六因子（样本充分性 / 链路完整性 / 历史频次 / 时间对齐 / 排他性 / 机理一致性）"
        "加权打分，给出 A/B/C/D 可信度等级。\n"
        "现实预期必须写在答复里：只有单日数据、无维修记录、无报警表（"
        "equipment_alarm 0 行）、真空 3 个点位为哨兵值不可用 ⇒ 多数结论落在 C 或 D 级。"
        "如实报 D 级比硬凑 A 级更专业。\n"
        "不适用：单纯想取数看曲线（走 ts-query）、要算 Cpk（走 capability-analysis）、"
        "要成文报告（走 report-builder）、跨设备归因（本场景不支持）。\n"
        "硬性约束：没确认异常就不要归因；不许把相关性当因果；"
        "不许把同时波动的 5 个参数列成 5 条根因；不许用不可测点位当候选；"
        "不许出现「证明」字样。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["RCA_ANALYSIS_SUBAGENT", "SYSTEM_PROMPT"]
