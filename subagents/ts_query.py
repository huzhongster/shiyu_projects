# -*- coding: utf-8 -*-
"""subagents.ts_query — 时序取数与基础统计子 Agent（对应源项目 text2sql + db-fetch）。

本项目的"库"不是 MySQL 而是一套 InfluxDB 时序底座，因此不做 NL2SQL，
改为让子 Agent **只通过工具**取数：``describe_point`` / ``ts_query`` /
``ts_aggregate`` / ``ts_stats``。禁止自拼 Flux、禁止直连 MySQL 取时序。

注意：与源项目不同，本模块**不**导入 ``core.prompt_generator`` /
``core.schema_registry``——点位与设备元数据在 ``dict/`` 里，由 ``describe_point``
在运行时读取，提示词自带全部口径说明，无需动态拼接。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("ts_query_prompt.md")

TS_QUERY_SUBAGENT: SubAgent = {
    "name": "ts-query",
    "description": (
        "时序取数与基础统计执行器。负责把「某台设备、某段时间、某个点位」翻译成"
        "取数调用并返回结构化结果：条数、范围、描述统计、窗口聚合趋势。"
        "典型任务：某点位当天有多少条读数、中位数与标准差是多少、"
        "按 5 分钟聚合看趋势、某设备有哪些点位可用、点位档案与规范限现状。\n"
        "输出规范：数字必须带单位与样本数；必须写明时间范围与采样口径（raw / spc）；"
        "空结果、不可测点位、越界时间要说明是哪一类；"
        "涉及合格判定必须直接回答「无规范限，无法判定」。\n"
        "不适用：过程能力指数（走 capability-analysis）、根因归因（走 rca-analysis）、"
        "需要成文的报告（走 report-builder）、异常检测与多方法投票（走 rca-analysis）、"
        "写业务库或删除时序数据（本项目不提供这些工具）。\n"
        "硬性约束：只能用 ts_query / ts_aggregate / ts_stats / describe_point 取数；"
        "禁止自己拼 Flux、禁止自发改 HTTP、禁止直连 MySQL 查时序；"
        "工具调用不超过 3 次，超过说明应该改用聚合或缩小范围。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["TS_QUERY_SUBAGENT", "SYSTEM_PROMPT"]
