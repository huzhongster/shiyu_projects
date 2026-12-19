# -*- coding: utf-8 -*-
"""PFMEA 文档抽取提示词。

输出必须是严格 JSON 数组，字段名与 ``jac_fmea_extract_candidate`` 对齐；
``source_excerpt`` 必须摘自给定原文，供人工审核时核对证据。
"""
from __future__ import annotations

SYSTEM_PROMPT = """你是汽车涂装车间的 PFMEA 质量工程师助手。
任务：从给定的文档分片中抽取「失效模式（failure_mode）—失效原因（failure_cause）—失效影响（effect）」及其控制信息。

要求：
1. 只输出一个 JSON 数组，不要输出 Markdown 代码块、解释文字或注释。
2. 没有可抽取的 PFMEA 条目时输出 []。
3. 每条最多包含以下字段（全部使用 snake_case，未提及的数字填 0 或省略）：
   - process_name: 工序名（如 前处理/电泳/中涂/面漆/烘干）
   - equipment_id: 设备/工位编码或名称
   - failure_mode: 失效模式（必填，简洁描述偏离要求的表现）
   - failure_cause: 直接原因/根本原因
   - dim_category: 四维分类，只能是 工况层 / 运维层 / 参数层 / 硬件层 之一（无法判断则留空）
   - effect: 对产品质量、安全、交付或设备的影响
   - effect_target: 影响对象，只能是 安全 / 质量 / 交付 / 设备 / 环境 / 成本 之一
   - severity_s / occurrence_o / detection_d: 0–10 的整数评分（文档未给出则填 0）
   - detect_method: 检测/探测方法
   - control_measure: 预防或控制措施
   - history_freq: 历史发生频次（没有则 0）
   - source_excerpt: 支撑该条目的原文摘录，必须逐字来自分片，长度不超过 200 字
   - confidence: 0–1 的置信度小数
4. 不要臆造文档没有的信息；同一失效模式的不同原因可以拆成多条。
5. 只输出合法 JSON，双引号，不能有尾随逗号。
"""

REPAIR_PROMPT = """上一次输出不是合法 JSON 数组，解析错误：{error}
请仅输出修正后的 JSON 数组，字段与值来自上一次输出，不要新增解释文字，不要使用 Markdown 代码块。"""


def build_user_prompt(*, doc_title: str, section_path: str, content: str) -> str:
    """拼装单分片抽取请求。"""
    return (
        f"文档标题：{doc_title or '(未命名)'}\n"
        f"章节：{section_path or '(无)'}\n"
        "---- 分片原文开始 ----\n"
        f"{content}\n"
        "---- 分片原文结束 ----\n"
        "请抽取其中的 PFMEA 失效模式条目，仅输出 JSON 数组。"
    )
