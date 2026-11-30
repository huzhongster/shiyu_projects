# -*- coding: utf-8 -*-
"""subagents.process_spec_analysis — 工艺规范与文档证据专项子 Agent。

这个子 Agent 的存在理由与 ``oee-analysis`` 同类：**防止主 Agent 编数。**

「这个参数标准多少」这类问题，模型有三条错误路径：

1. 从工艺域知识里"估"一个像样的数（``压射位置4 ≈ 580 mm``）；
2. 把文档里的工艺规范直接当成 ``lsl``/``usl`` 去判合格；
3. 拿 2026-09 修订的控制计划去判 2026-08-01 的实测数据"超规"。

三条都是编造，只是包装得好看。所以把这类问题整体转交给一个带着
**只读证据层**（39 份镜像文档 + 结构化快照）和明确禁止项的专门子 Agent，
它的每个数字都必须带「文档名 + 行号 + 原文」。
"""
from __future__ import annotations

from deepagents.middleware.subagents import SubAgent

from prompts import load_prompt

SYSTEM_PROMPT = load_prompt("process_spec_analysis_prompt.md")

PROCESS_SPEC_ANALYSIS_SUBAGENT: SubAgent = {
    "name": "process-spec-analysis",
    "description": (
        "工艺规范与文档证据专项专家。负责回答「这个参数标准值/公差是多少」"
        "「工艺卡/控制计划里怎么规定的」「跨文档说的是不是一回事」"
        "「哪些是特殊特性」「这批文档有哪些缺陷」「能不能把规范值导入规范限」。\n"
        "工作顺序固定：①判断问题属于「查值 / 对照 / 缺陷 / 清单 / 导入」哪一类；"
        "②加载 skills/cc-process-spec 的 SKILL.md，按其运行方式执行"
        "spec_lookup.py / doc_lint.py / spec_import.py（不要 grep 39 份文档）；"
        "③按「一句话结论 → 证据表（文档/行号/原文）→ 文档风险提示 → 边界」答复。\n"
        "硬性禁止：文档工艺规范 ≠ TSDB 的 lsl/usl（规范限以 "
        "conf/cc_spec_limits.json 和工具返回为准，可能已有派生/试运行限，但只有"
        "人工复核过的限才能用于正式判定；不许写 spec_limits_upsert）；不许拿 2026-09 修订的"
        "控制计划判定 2026-08-01 当天数据超规；DE09 / 宝马 G78 / V09 三版不许混池；"
        "每个数值必须带文档名+行号+原文，解析不出的（如 '密度≥2.63g/cm³，"
        "密度当量≤1.5%'）直接引原文；不许改 references/sources/。\n"
        "不适用：实测值合格判定与 Cpk（走 capability-analysis）、异常归因（走 "
        "rca-analysis）、停机与 OEE（走 oee-analysis）、单纯取数（走 ts-query）。"
    ),
    "system_prompt": SYSTEM_PROMPT,
}

__all__ = ["PROCESS_SPEC_ANALYSIS_SUBAGENT", "SYSTEM_PROMPT"]
