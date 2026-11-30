#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Prompt 装配验收：主 Agent / 子 Agent / 附件 skill 均不得再出现内部知识提示。

锁的是什么
----------
1. ``MAIN_SYSTEM_PROMPT`` 不包含“模型内部知识 / 模型自身通用知识 / 通用知识补充 /
   KNOWN_BASE”等旧版提示，也不要求主回答写 ``【结论状态：…】``。
2. 附件优先 skill 与附件指令只要求“说明缺口、不要编造”，不要求输出免责声明。
3. 执行型子 Agent 只持有极简结论状态协议（``【结论状态】`` + ``【数据不足原因】``），
   不包含可补充主题、内部知识或标记块。
4. ``report-builder`` 不再有“附录 A 通用知识补充”。

运行环境
--------
主提示词断言只需要标准库。子 Agent 装配需要 ``langchain_core`` / ``deepagents``，
请优先用项目的 ``shiyu`` 解释器运行::

    /root/anaconda3/envs/shiyu/bin/python tests/test_prompt_assembly.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from prompts.conclusion_protocol import SUBAGENT_CONCLUSION_PROTOCOL  # noqa: E402
from prompts.system_main import MAIN_SYSTEM_PROMPT  # noqa: E402
from core.artifacts import build_attachments_directive  # noqa: E402

_VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
RESULTS = []

#: 旧版内部知识提示必须从所有 prompt/指令中消失
FORBIDDEN = (
    "模型内部知识",
    "模型自身通用知识",
    "通用知识补充",
    "KNOWN_BASE_START",
    "KNOWN_BASE_END",
    "来源：模型内部知识",
    "可补充主题",
)


def check(name, detail, ok):
    RESULTS.append((name, detail, bool(ok)))
    if _VERBOSE or not ok:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} :: {detail}")


def _assert_clean(label: str, text: str):
    for word in FORBIDDEN:
        check(f"{label} 不含 {word}", f"found={word in text}", word not in text)


def _subagent_prompts():
    """返回 ``{name: system_prompt}``；没有运行期依赖时返回 None。"""
    try:
        from subagents import ALL_SUBAGENTS
    except ModuleNotFoundError as exc:
        print(f"  [SKIP] 子 Agent 运行期装配不可用（{exc.name}），改做源码级检查")
        return None
    return {item["name"]: item.get("system_prompt", "") for item in ALL_SUBAGENTS}


def case_main_prompt():
    print("[装配] 主 Agent")
    _assert_clean("主提示词", MAIN_SYSTEM_PROMPT)
    check("主提示词不再要求状态行", "no status line",
          "【结论状态：" not in MAIN_SYSTEM_PROMPT)
    check("主提示词含附件优先 skill", "cc-attachment-analysis",
          "cc-attachment-analysis" in MAIN_SYSTEM_PROMPT)
    check("主提示词含 15 个技能速查", "15 个技能速查",
          "15 个技能速查" in MAIN_SYSTEM_PROMPT)
    check("主提示词含附件优先步骤", "先看附件",
          "先看附件" in MAIN_SYSTEM_PROMPT)
    check("主提示词要求不要编造", "不得编造",
          "不得编造" in MAIN_SYSTEM_PROMPT)


def case_attachment_skill():
    print("[装配] 附件优先 skill")
    path = ROOT / "skills" / "cc-attachment-analysis" / "SKILL.md"
    check("skill 文件存在", str(path.relative_to(ROOT)), path.is_file())
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    _assert_clean("附件 skill", text)
    check("frontmatter name 正确", "name: cc-attachment-analysis",
          "name: cc-attachment-analysis" in text)
    check("正文含 attachment_read", "attachment_read",
          "attachment_read" in text)
    check("正文禁止先跑技能", "不要先调用",
          "不要先调用" in text)
    check("正文含附件引用格式", "附件 N",
          "附件 N" in text)
    check("正文含决策表", "附件能直接回答",
          "附件能直接回答" in text)
    check("正文要求不要编造", "不要编造",
          "不要编造" in text)

    directive = build_attachments_directive(
        [{"name": "a.csv", "size": 1, "path": "data/uploads/t/a.csv",
          "vpath": "/data/uploads/t/a.csv"}], "t")
    _assert_clean("附件指令", directive)
    check("指令含 ATTACHMENT-FIRST", "ATTACHMENT-FIRST",
          "ATTACHMENT-FIRST" in directive)
    check("指令含 attachment_read", "attachment_read",
          "attachment_read" in directive)
    check("指令要求不要编造", "不要编造",
          "不要编造" in directive)


def case_protocol_text():
    print("[装配] 子 Agent 协议")
    _assert_clean("子 Agent 协议", SUBAGENT_CONCLUSION_PROTOCOL)
    check("协议要求前两行状态", "【结论状态：",
          "【结论状态：" in SUBAGENT_CONCLUSION_PROTOCOL)
    check("协议要求数据不足原因", "【数据不足原因：",
          "【数据不足原因：" in SUBAGENT_CONCLUSION_PROTOCOL)
    check("协议不要求可补充主题", "no topics",
          "可补充主题" not in SUBAGENT_CONCLUSION_PROTOCOL)


def case_runtime_subagents():
    print("[装配] 运行期子 Agent")
    prompts = _subagent_prompts()
    analysis = ["ts-query", "capability-analysis", "rca-analysis",
                "oee-analysis", "process-spec-analysis"]
    if prompts is None:
        source = (ROOT / "subagents" / "__init__.py").read_text(encoding="utf-8")
        check("源码注入轻量协议", "SUBAGENT_CONCLUSION_PROTOCOL",
              "SUBAGENT_CONCLUSION_PROTOCOL" in source)
        check("源码不再注入旧规则", "KNOWLEDGE_SUPPLEMENT_RULES",
              "KNOWLEDGE_SUPPLEMENT_RULES" not in source)
        return

    for name in analysis:
        prompt = prompts.get(name, "")
        check(f"{name} 含轻量协议", "SUBAGENT_CONCLUSION_PROTOCOL appended",
              SUBAGENT_CONCLUSION_PROTOCOL in prompt)
        check(f"{name} 不含旧版第六章", "no old chapter 6",
              "### 6.4 输出格式" not in prompt)
        _assert_clean(name, prompt)
    report = prompts.get("report-builder", "")
    check("report-builder 含轻量协议", "SUBAGENT_CONCLUSION_PROTOCOL appended",
          SUBAGENT_CONCLUSION_PROTOCOL in report)
    check("report-builder 不再有附录 A", "no appendix A",
          "附录 A" not in report)
    _assert_clean("report-builder", report)
    for name in ("query-rewriter", "query-complexity-classifier"):
        prompt = prompts.get(name, "")
        check(f"{name} 不注入协议", "text-only",
              SUBAGENT_CONCLUSION_PROTOCOL not in prompt)
    check("子 Agent 数量", f"{len(prompts)} 个", len(prompts) == 8)


def main() -> int:
    case_main_prompt()
    case_attachment_skill()
    case_protocol_text()
    case_runtime_subagents()

    failed = [r for r in RESULTS if not r[2]]
    print()
    print(f"共 {len(RESULTS)} 条断言，通过 {len(RESULTS) - len(failed)} 条，失败 {len(failed)} 条。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())


def test_prompt_assembly():
    """pytest 入口：任一断言失败即失败。"""
    RESULTS.clear()
    case_main_prompt()
    case_attachment_skill()
    case_protocol_text()
    case_runtime_subagents()
    assert not [r for r in RESULTS if not r[2]]
