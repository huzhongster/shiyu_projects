# -*- coding: utf-8 -*-
"""意图分类 —— 把用户问题归到 9 类之一，供 AI 人效折算系数与「分析类型分布」使用。

## 为什么用关键词而不是模型

意图只影响**折算系数**（一个整数数组），偶尔判错只是把 45x 算成 30x，
不需要为它多付一次 LLM 调用的钱和延迟。关键词规则零成本、可解释、可热改。

## 约定

* 有序匹配：**先命中先返回**。规则顺序 = 从具体到宽泛，
  所以 ``rca_analysis`` / ``spc_control`` 排在 ``data_query`` 前面。
* ``detect_intent`` **永不抛异常**；任何意外都退回 ``general_chat``。
* 未知意图一律走 ``general_chat``，绝不返回空串 —— 下游按 key 查倍率表。
"""
from __future__ import annotations

from typing import Any

__all__ = [
    "INTENTS",
    "DEFAULT_INTENT",
    "INTENT_LABELS",
    "detect_intent",
]

#: 意图全集（顺序 = 报表展示顺序）。
INTENTS: tuple[str, ...] = (
    "general_chat",
    "data_query",
    "dict_lookup",
    "capability_analysis",
    "spc_control",
    "rca_analysis",
    "report_generation",
    "sql_review",
    "data_quality",
)

DEFAULT_INTENT = "general_chat"

#: 中文标签：前端不翻译也能直接显示。
INTENT_LABELS: dict[str, str] = {
    "general_chat": "通用问答",
    "data_query": "数据查询",
    "dict_lookup": "字典查阅",
    "capability_analysis": "过程能力分析",
    "spc_control": "SPC 控制图",
    "rca_analysis": "根因分析",
    "report_generation": "报告生成",
    "sql_review": "SQL 评审",
    "data_quality": "数据质量核查",
}

#: 有序规则表 —— **先命中先返回**，顺序不要随意调整。
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "rca_analysis",
        (
            "根因", "原因分析", "不良原因", "为什么", "8d", "rca", "rootcause", "root cause",
            "失效分析", "异常原因", "排查", "定位问题", "质量问题定位", "为什么不良",
        ),
    ),
    (
        "capability_analysis",
        (
            "过程能力", "能力分析", "能力快照", "cpk", "ppk", "cp ", "pp ", "规格覆盖率",
            "工序能力", "capability", "cpm",
        ),
    ),
    (
        "spc_control",
        (
            "spc", "控制图", "ucl", "lcl", "判异", "失控", "极差", "i-mr", "管制图",
            "控制限", "越限", "连续上升", "连续下降", "中心线",
        ),
    ),
    (
        "data_quality",
        (
            "数据质量", "缺失", "空值", "重复数据", "脏数据", "一致性", "对账", "数据校验",
            "异常数据", "数据审计", "完整率", "准确率", "重复率",
        ),
    ),
    (
        "sql_review",
        (
            "sql 审核", "sql审核", "sql 评审", "sql评审", "sql 优化", "sql优化", "sql 改写",
            "执行计划", "慢查询", "索引优化", "语句优化", "sql review", "注入风险",
            "全表扫描", "加索引",
        ),
    ),
    (
        "report_generation",
        (
            "报告", "报表", "导出", "日报", "周报", "月报", "年报", "汇总文档", "生成文档",
            "生成一份", "markdown", "csv", "excel", "打印", "标签",
        ),
    ),
    (
        "dict_lookup",
        (
            "字典", "字段", "表结构", "表说明", "哪些表", "有哪些表", "列名", "注释",
            "字段含义", "主键", "外键", "数据类型", "表清单", "这个表", "那张表",
        ),
    ),
    (
        "data_query",
        (
            "查询", "查一下", "查下", "统计", "多少", "几条", "是多少", "明细", "列表",
            "趋势", "排名", "top", "占比", "汇总", "合计", "平均", "最近", "今天", "本月",
            "上周", "数据",
        ),
    ),
)

#: 只取前 N 个字符参与匹配 —— 长附件会把意图冲淡成「什么都命中」。
_SCAN_CHARS = 400


def detect_intent(text: Any) -> str:
    """把一段用户问题归到 :data:`INTENTS` 之一。失败一律 ``general_chat``。"""
    try:
        raw = text if isinstance(text, str) else ("" if text is None else str(text))
        needle = raw.strip()[:_SCAN_CHARS].lower()
        if not needle:
            return DEFAULT_INTENT
        for intent, keywords in _RULES:
            for keyword in keywords:
                if keyword in needle:
                    return intent
        return DEFAULT_INTENT
    except Exception:  # noqa: BLE001 - 分类失败不能影响对话与人效落库
        return DEFAULT_INTENT
