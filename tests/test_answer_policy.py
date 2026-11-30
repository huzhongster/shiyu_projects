#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""最终答案清理（``core.answer_policy``）验收脚本。

锁的是什么
----------
1. **旧版补充块必须彻底消失**：HTML 注释标记块、标题回退段、来源行、
   免责声明行、状态行、可补充主题行、`[模型内部知识]` 前缀都要被清理。
2. **正常业务内容不能被误删**：普通回答、Markdown 标题、数字、表格都要保留。
3. **结论状态解析仍可用**：清理前的原始回答仍可解析出
   `【结论状态：…】` / `【数据不足原因：…】`，供后端诊断。

设计原则：纯标准库、离线、不 import ``server``。

用法::

    python tests/test_answer_policy.py        # 全量
    python tests/test_answer_policy.py -v     # 打印每条断言明细
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.answer_policy import (  # noqa: E402
    clean_answer,
    extract_conclusion_status,
    extract_data_gap_reasons,
)
from prompts.conclusion_protocol import (  # noqa: E402
    CONCLUSION_STATUS_NONE,
    CONCLUSION_STATUS_VALID,
)

_VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
RESULTS = []

#: 不应出现在清理后答案里的旧版字样
FORBIDDEN = (
    "KNOWN_BASE_START",
    "KNOWN_BASE_END",
    "模型内部知识",
    "模型自身通用知识",
    "以下内容基于模型的通用知识",
    "[行业通用经验值，非本产线实测]",
)


def check(name, detail, ok):
    RESULTS.append((name, detail, bool(ok)))
    if _VERBOSE or not ok:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} :: {detail}")


def _clean(text: str) -> str:
    return clean_answer(text)


def case_comment_block():
    print("[清理] HTML 注释标记块")
    answer = (
        "# 结论\n\n正常业务内容：PW_T_CYC 中位数 89.0 s。\n\n"
        "<!-- KNOWN_BASE_START -->\n"
        "> ⚠️ **以下内容来自模型自身通用知识，不是本系统数据分析结果**\n"
        "> 来源：模型内部知识（非本系统数据分析结果）\n"
        "> 触发原因：缺规范限\n"
        "> 触发代码：spec_missing\n"
        "> 以下内容基于模型的通用知识，未经本系统数据验证，仅供参考。\n\n"
        "1. [模型内部知识] Cpk 反映组内变异。\n"
        "<!-- KNOWN_BASE_END -->\n"
    )
    got = _clean(answer)
    check("正常内容保留", f"len={len(got)}", "中位数 89.0 s" in got)
    for word in FORBIDDEN:
        check(f"不残留 {word}", f"found={word in got}", word not in got)
    check("不再有来源行", "来源行已删除", "来源：" not in got)
    check("不再有触发原因", "触发原因行已删除", "触发原因" not in got)


def case_heading_block():
    print("[清理] 标题回退块")
    answer = (
        "# 结论\n\n正常内容。\n\n"
        "⚠️ **以下内容来自模型自身通用知识，不是本系统数据分析结果**\n"
        "触发原因：样本不足\n"
        "1. [模型内部知识] 一般建议先补数据。\n"
    )
    got = _clean(answer)
    check("正常内容保留", f"len={len(got)}", "正常内容" in got)
    for word in FORBIDDEN:
        check(f"不残留 {word}", f"found={word in got}", word not in got)


def case_status_lines():
    print("[清理] 状态行/原因行/补充主题行")
    answer = (
        "【结论状态：无有效结论】\n"
        "【数据不足原因：缺规范限，无法算 Cpk】\n"
        "【可补充主题：Cpk 概念；补 lsl/usl】\n"
        "本系统数据不足，无法计算本产线 Cpk。\n"
    )
    got = _clean(answer)
    check("状态行被删除", "【结论状态" not in got, got)
    check("原因行被删除", "【数据不足原因" not in got, got)
    check("主题行被删除", "【可补充主题" not in got, got)
    check("业务结论保留", "本系统数据不足" in got, got)


def case_source_and_prefixes():
    print("[清理] 来源行与前缀")
    answer = (
        "结论：附件只有 25 行，无法算 Cpk。\n"
        "> 来源：模型内部知识（非本系统数据分析结果）\n"
        "> 以下内容基于模型的通用知识，未经本系统数据验证，仅供参考。\n"
        "[模型内部知识] Cpk 需要规范限。\n"
        "[行业通用经验值，非本产线实测] 增压比常见 1.05~1.15。\n"
    )
    got = _clean(answer)
    check("来源行被删除", "来源：" not in got, got)
    check("免责声明被删除", "以下内容基于模型的通用知识" not in got, got)
    check("内部知识前缀被删除", "[模型内部知识]" not in got, got)
    check("行业标签被删除", "[行业通用经验值，非本产线实测]" not in got, got)
    check("正文保留", "附件只有 25 行" in got, got)


def case_normal_answer():
    print("[清理] 正常回答")
    answer = (
        "# 结论\n\n2026-08-01 PW_T_CYC 原始读数 1597 条。\n\n"
        "| 指标 | 值 |\n|---|---|\n| 中位数 | 89.0 s |\n"
    )
    got = _clean(answer)
    check("正常回答不变", "正常回答", got == answer.strip())
    check("表格保留", "| 中位数 | 89.0 s |" in got, got)


def case_extract_status():
    print("[解析] 结论状态")
    raw = (
        "【结论状态：无有效结论】\n"
        "【数据不足原因：缺规范限】\n"
        "本系统数据不足。\n"
    )
    check("状态可解析", f"status={extract_conclusion_status(raw)}",
          extract_conclusion_status(raw) == CONCLUSION_STATUS_NONE)
    check("可下结论可解析", f"status={extract_conclusion_status('【结论状态：可下结论】')}",
          extract_conclusion_status("【结论状态：可下结论】") == CONCLUSION_STATUS_VALID)
    reasons = extract_data_gap_reasons(raw)
    check("原因可解析", f"reasons={reasons}", reasons == ["缺规范限"])
    check("空输入不报错", "empty", extract_conclusion_status("") is None)


def case_empty():
    print("[清理] 空输入")
    check("空串返回空", f"got={_clean('')!r}", _clean("") == "")
    check("None 返回空", f"got={_clean(None)!r}", _clean(None) == "")  # type: ignore[arg-type]


def main() -> int:
    case_comment_block()
    case_heading_block()
    case_status_lines()
    case_source_and_prefixes()
    case_normal_answer()
    case_extract_status()
    case_empty()

    failed = [r for r in RESULTS if not r[2]]
    print()
    print(f"共 {len(RESULTS)} 条断言，通过 {len(RESULTS) - len(failed)} 条，失败 {len(failed)} 条。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())


def test_answer_policy():
    """pytest 入口：任一断言失败即失败。"""
    RESULTS.clear()
    case_comment_block()
    case_heading_block()
    case_status_lines()
    case_source_and_prefixes()
    case_normal_answer()
    case_extract_status()
    case_empty()
    assert not [r for r in RESULTS if not r[2]]
