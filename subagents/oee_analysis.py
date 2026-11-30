# -*- coding: utf-8 -*-
"""subagents.oee_analysis — OEE 就绪度与停机专项子 Agent。

这个子 Agent 的存在理由只有一个：**防止主 Agent 被追问时凑一个 OEE 数字出来。**

主 Agent 面对「这台设备的 OEE 是多少」往往会顺着用户预期给一个百分比；
而本项目的真实情况是三要素里两项永久 blocked（没有产量计数、没有合格数），
第三项只有循环时间代理。凑出来的数字不是估算，是编造。

因此把这类问题整体转交给一个**带着明确禁止项**的专门子 Agent，
并在它的系统提示里写死「永不输出整值」与「必须标注推断值」。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("oee_analysis_prompt.md")

OEE_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "oee-analysis",
    "description": (
        "OEE 就绪度与停机专项专家。负责回答「现在能不能出 OEE / OEE 是多少 / "
        "为什么算不出 OEE / 要补什么数据 / 停了多久停了几次 / MTBF 多少 / "
        "六大损失什么情况」。\n"
        "工作顺序固定：①先判断问题属于「能不能出」「停机时长」「补齐路径」"
        "「损失结构」哪一类；②加载 skills/cc-oee、cc-downtime、cc-data-gap 的"
        "SKILL.md 并按其运行方式执行脚本（或等价调用 /api/oee/* 接口）；"
        "③按「一句话结论 → 数据表 → 缺什么怎么补 → 边界」的结构答复。\n"
        "硬性禁止：**永不输出 OEE 整值**（产量计数与合格/废品数在时序库里完全不存在，"
        "任何百分比都是编造）；停机一律标注「推断值 source=inferred」，"
        "不许说「设备处于故障状态」；不许用中位循环时间冒充 takt_time_s；"
        "不许做同比/环比（只有 2026-08-01 一天）；可用率代理分母是 14.19 h 不是计划时间。\n"
        "不适用：单点位 SPC（走 capability-analysis）、工艺根因归因（走 rca-analysis）、"
        "单纯取数看曲线（走 ts-query）、要成文报告（走 report-builder）。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["OEE_ANALYSIS_SUBAGENT", "SYSTEM_PROMPT"]
