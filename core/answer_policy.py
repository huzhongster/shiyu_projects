# -*- coding: utf-8 -*-
"""core.answer_policy — 最终答案清理与结论状态解析。

本模块只做两件事，不调模型、不做业务判断：

1. :func:`clean_answer`：清理历史版本可能残留的“来源声明/免责声明/状态行/
   标记块”，保证最终回答不出现这些提示。新提示词已不再生成它们，这里只是
   兼容旧会话与模型偶发输出。
2. :func:`extract_conclusion_status` / :func:`extract_data_gap_reasons`：
   从原始回答里提取子 Agent 结论状态与数据不足原因，供
   :mod:`core.conclusion_guard` 汇总为 ``conclusion_status``（仅服务端诊断，
   不面向最终用户展示）。

清理原则：宁可少删，也不要把正常业务内容误删；只匹配历史版本使用过的固定
标记与固定行，不做模糊语义删除。
"""
from __future__ import annotations

import re
from typing import List, Optional

from prompts.conclusion_protocol import (
    CONCLUSION_REASON_PREFIX,
    CONCLUSION_STATUS_NONE,
    CONCLUSION_STATUS_PARTIAL,
    CONCLUSION_STATUS_PREFIX,
    CONCLUSION_STATUS_SUFFIX,
    CONCLUSION_STATUS_VALID,
)

# ---------------------------------------------------------------------------
# 历史标记清理
# ---------------------------------------------------------------------------

#: 旧版 HTML 注释标记块（整段删除）
_LEGACY_COMMENT_RE = re.compile(
    r"<!--\s*KNOWN_BASE_START\s*-->.*?<!--\s*KNOWN_BASE_END\s*-->",
    re.S | re.I,
)

#: 旧版标题回退：命中后从该行删到答案末尾（旧块永远在末尾）
_LEGACY_HEADING_KEYWORDS = (
    "以下内容来自模型自身通用知识",
    "来自模型自身通用知识",
    "通用知识补充",
)
_LEGACY_HEADING_RE = re.compile(
    r"(?m)^[ \t>#*_~•·⚠️:：0-9.、)\-]*(?:"
    + "|".join(re.escape(item) for item in _LEGACY_HEADING_KEYWORDS)
    + r")"
)

#: 旧版来源行/免责声明行
_LEGACY_SOURCE_RE = re.compile(
    r"(?m)^[ \t>]*(?:来源[：:]\s*(?:模型内部知识|模型自身通用知识)).*$"
)
_LEGACY_DISCLAIMER_RE = re.compile(
    r"(?m)^[ \t>]*以下内容基于模型的通用知识.*$"
)

#: 旧版结论状态/数据不足原因/可补充主题行
_LEGACY_STATUS_RE = re.compile(r"(?m)^[ \t]*【结论状态[：:][^】]*】\s*$")
_LEGACY_REASON_RE = re.compile(r"(?m)^[ \t]*【数据不足原因[：:][^】]*】\s*$")
_LEGACY_TOPICS_RE = re.compile(r"(?m)^[ \t]*【可补充主题[：:][^】]*】\s*$")

#: 旧版正文前缀
_LEGACY_PREFIXES = (
    "[模型内部知识]",
    "[行业通用经验值，非本产线实测]",
)

# ---------------------------------------------------------------------------
# 结论状态解析
# ---------------------------------------------------------------------------

_CONCLUSION_STATUS_RE = re.compile(
    re.escape(CONCLUSION_STATUS_PREFIX)
    + r"\s*("
    + "|".join(
        (
            re.escape(CONCLUSION_STATUS_PARTIAL),
            re.escape(CONCLUSION_STATUS_NONE),
            re.escape(CONCLUSION_STATUS_VALID),
        )
    )
    + r")\s*"
    + re.escape(CONCLUSION_STATUS_SUFFIX)
)
_CONCLUSION_STATUS_LOOSE_RE = re.compile(
    r"结论状态[:：]\s*("
    + "|".join(
        (
            re.escape(CONCLUSION_STATUS_PARTIAL),
            re.escape(CONCLUSION_STATUS_NONE),
            re.escape(CONCLUSION_STATUS_VALID),
        )
    )
    + r")"
)
_DATA_GAP_RE = re.compile(
    re.escape(CONCLUSION_REASON_PREFIX) + r"\s*(.+?)" + re.escape(CONCLUSION_STATUS_SUFFIX),
    re.S,
)


def clean_answer(answer: str) -> str:
    """清理旧版来源声明/免责声明/状态行/标记块，返回可直接展示的正文。"""
    if not isinstance(answer, str) or not answer.strip():
        return ""

    text = _LEGACY_COMMENT_RE.sub("", answer)

    heading = _LEGACY_HEADING_RE.search(text)
    if heading:
        # 旧版补充段固定在答案末尾；从标题处截断，保留前面的业务内容
        text = text[: heading.start()]

    text = _LEGACY_SOURCE_RE.sub("", text)
    text = _LEGACY_DISCLAIMER_RE.sub("", text)
    text = _LEGACY_STATUS_RE.sub("", text)
    text = _LEGACY_REASON_RE.sub("", text)
    text = _LEGACY_TOPICS_RE.sub("", text)

    for prefix in _LEGACY_PREFIXES:
        text = text.replace(prefix, "")

    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_conclusion_status(answer: str) -> Optional[str]:
    """提取 `【结论状态：可下结论｜部分可下结论｜无有效结论】` 里的状态值。"""
    if not isinstance(answer, str) or not answer.strip():
        return None
    match = _CONCLUSION_STATUS_RE.search(answer)
    if match:
        return match.group(1)
    match = _CONCLUSION_STATUS_LOOSE_RE.search(answer)
    if match:
        return match.group(1)
    return None


def extract_data_gap_reasons(answer: str) -> List[str]:
    """提取 `【数据不足原因：…】` 里的原因，去重保序。"""
    if not isinstance(answer, str) or not answer.strip():
        return []
    reasons: List[str] = []
    for match in _DATA_GAP_RE.finditer(answer):
        value = match.group(1).strip().strip("*").strip()
        if value and value not in reasons:
            reasons.append(value)
    return reasons


__all__ = [
    "clean_answer",
    "extract_conclusion_status",
    "extract_data_gap_reasons",
]
