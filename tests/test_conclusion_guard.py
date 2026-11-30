#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""运行时结论守卫（``core.conclusion_guard``）验收脚本。

锁的是什么
----------
1. **触发矩阵**：技能报错/空输出、spec_missing、样本不足、空结果、守卫全 skip、
   capability_all ok=0 都要被识别为 hard。
2. **不误伤**：``bad_argument`` 是 soft，不应单独判无结论；正常工具结果必须给正向证据。
3. **状态推导**：回答自报「无有效结论」优先；hard + 无正向 → no_valid_conclusion；
   hard + 有正向 → partial；有正向无 hard → valid；只有 soft → unknown。
4. **输出只含诊断字段**：不得再出现 supplement/topics/needs_supplement 等旧字段。

设计原则：纯标准库、离线、不 import ``server`` / 大模型。

用法::

    python tests/test_conclusion_guard.py        # 全量
    python tests/test_conclusion_guard.py -v     # 打印每条断言明细
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.conclusion_guard import (  # noqa: E402
    STATUS_NO_VALID,
    STATUS_PARTIAL,
    STATUS_UNKNOWN,
    STATUS_VALID,
    observe_subagent_result,
    observe_tool_result,
    summarize_conclusion,
)
from prompts.conclusion_protocol import (  # noqa: E402
    CONCLUSION_STATUS_NONE,
    CONCLUSION_STATUS_VALID,
)

_VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
RESULTS = []

#: 旧版补充段字段不应再出现在 conclusion_status
FORBIDDEN_KEYS = {
    "topics",
    "supplement_present",
    "supplement_generated_by",
    "fallback_attempted",
    "needs_supplement",
}


def check(name, detail, ok):
    RESULTS.append((name, detail, bool(ok)))
    if _VERBOSE or not ok:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} :: {detail}")


def codes(observation):
    return [trigger.code for trigger in observation.triggers]


def case_spec_missing():
    print("[守卫] 缺规范限")
    obs = observe_tool_result(
        "capability_index", "",
        {"success": False, "status": "spec_missing", "reference_only": True},
    )
    check("spec_missing 被识别", f"codes={codes(obs)}", "spec_missing" in codes(obs))
    check("不重复记 tool_error", f"codes={codes(obs)}", "tool_error" not in codes(obs))
    summary = summarize_conclusion([obs], "本系统数据不足，无法计算 Cpk。")
    check("状态=no_valid", f"status={summary['status']}",
          summary["status"] == STATUS_NO_VALID)
    check("输出无补充字段", f"keys={sorted(summary)}",
          not (FORBIDDEN_KEYS & set(summary)))
    check("触发码透出", f"codes={summary['trigger_codes']}",
          "spec_missing" in summary["trigger_codes"])


def case_bad_argument():
    print("[守卫] 参数错误不触发补写")
    obs = observe_tool_result(
        "capability_index", "",
        {"success": False, "status": "bad_argument", "error": "device 必填"},
    )
    check("bad_argument 是 soft", f"severity={[(t.code, t.severity) for t in obs.triggers]}",
          all(t.severity == "soft" for t in obs.triggers))
    summary = summarize_conclusion([obs], "参数写错了。")
    check("输出无补充字段", f"keys={sorted(summary)}",
          not (FORBIDDEN_KEYS & set(summary)))
    check("状态 unknown", f"status={summary['status']}",
          summary["status"] == STATUS_UNKNOWN)


def case_valid_tool():
    print("[守卫] 正常工具结果")
    obs = observe_tool_result(
        "ts_stats", "",
        {"success": True, "count": 2, "guard_summary": {"usable": 2},
         "stats": {"a": {}, "b": {}}},
        {"params": "a,b"},
    )
    check("正向证据", f"positive={obs.positive}", obs.positive is True)
    summary = summarize_conclusion([obs], "共 100 条读数。")
    check("状态=valid", f"status={summary['status']}", summary["status"] == STATUS_VALID)
    check("输出无补充字段", f"keys={sorted(summary)}",
          not (FORBIDDEN_KEYS & set(summary)))

    ok_guard = observe_tool_result(
        "ts_stats", "",
        {"success": True, "count": 1, "guard_summary": {"ok": 1},
         "stats": {"a": {}}},
    )
    check("guard_summary=ok 也算可用", f"positive={ok_guard.positive}",
          ok_guard.positive is True and not ok_guard.triggers)


def case_empty_result():
    print("[守卫] 空结果")
    obs = observe_tool_result(
        "ts_query", "", {"success": True, "count": 0}, {"params": "PW_T_CYC"})
    check("empty_result", f"codes={codes(obs)}", "empty_result" in codes(obs))
    summary = summarize_conclusion([obs], "窗口内没有读数。")
    check("状态=no_valid", f"status={summary['status']}",
          summary["status"] == STATUS_NO_VALID)


def case_capability_all():
    print("[守卫] capability_all")
    none_ok = observe_tool_result(
        "capability_all", "",
        {"success": True, "total": 5, "ok": 0, "spec_missing": 5,
         "insufficient": 0, "not_analyzable": 0, "error": 0, "items": []},
    )
    check("ok=0 触发", f"codes={codes(none_ok)}", "no_ok_capability" in codes(none_ok))
    some_ok = observe_tool_result(
        "capability_all", "",
        {"success": True, "total": 5, "ok": 3, "spec_missing": 2,
         "insufficient": 0, "not_analyzable": 0, "error": 0, "items": []},
    )
    check("部分失败是 soft", f"severity={[(t.code, t.severity) for t in some_ok.triggers]}",
          any(t.code == "partial_analysis" and t.severity == "soft"
              for t in some_ok.triggers))
    summary = summarize_conclusion([some_ok], "5 个点位中 3 个可算。")
    check("部分失败 → partial", f"status={summary['status']}",
          summary["status"] == STATUS_PARTIAL)


def case_guard_all_skip():
    print("[守卫] 数据守卫全部跳过")
    obs = observe_tool_result(
        "ts_stats", "",
        {"success": True, "count": 2, "total_rows": 10,
         "guard_summary": {"constant": 1, "all_invalid": 1}, "stats": {"a": {}, "b": {}}},
        {"params": "a,b"},
    )
    check("not_analyzable", f"codes={codes(obs)}", "not_analyzable" in codes(obs))
    summary = summarize_conclusion([obs], "两个点位都不可统计。")
    check("状态=no_valid", f"status={summary['status']}",
          summary["status"] == STATUS_NO_VALID)


def case_skill_failed():
    print("[守卫] 技能脚本失败")
    obs = observe_tool_result(
        "execute", "[stderr] traceback\n[Command failed with exit code 2]")
    check("skill_failed", f"codes={codes(obs)}", "skill_failed" in codes(obs))
    obs2 = observe_tool_result("execute", "<no output>\n[Command succeeded with exit code 0]")
    check("skill_empty", f"codes={codes(obs2)}", "skill_empty" in codes(obs2))


def case_subagent():
    print("[守卫] 子 Agent 结论状态")
    text = (
        "【结论状态：无有效结论】\n"
        "【数据不足原因：缺规范限】\n"
    )
    obs = observe_subagent_result("capability-analysis", text)
    check("subagent_no_conclusion", f"codes={codes(obs)}",
          "subagent_no_conclusion" in codes(obs))
    check("Observation 无 topics 字段", "no topics", not hasattr(obs, "topics"))
    summary = summarize_conclusion([obs], "数据不足。")
    check("输出无补充字段", f"keys={sorted(summary)}",
          not (FORBIDDEN_KEYS & set(summary)))
    valid = observe_subagent_result(
        "capability-analysis", "【结论状态：可下结论】\n【数据不足原因：无】")
    check("子 Agent 可下结论=正向", f"positive={valid.positive}", valid.positive is True)


def case_answer_status():
    print("[守卫] 回答结论状态")
    summary = summarize_conclusion([], "【结论状态：无有效结论】\n本系统数据不足。")
    check("回答自报无结论", f"status={summary['status']}",
          summary["status"] == STATUS_NO_VALID)
    summary2 = summarize_conclusion([], "【结论状态：可下结论】\nCpk=1.33。")
    check("回答自报可下结论", f"status={summary2['status']}",
          summary2["status"] == STATUS_VALID)
    summary3 = summarize_conclusion([], "本系统数据不足，无法计算。")
    check("无标记但明确数据不足", f"status={summary3['status']}",
          summary3["status"] == STATUS_NO_VALID)


def case_hard_plus_positive():
    print("[守卫] hard + 正向 → partial")
    bad = observe_tool_result("ts_query", "", {"success": True, "count": 0})
    good = observe_tool_result(
        "ts_stats", "",
        {"success": True, "count": 1, "guard_summary": {"usable": 1}, "stats": {"a": {}}},
    )
    summary = summarize_conclusion([bad, good], "部分点位有数据，部分没有。")
    check("状态=partial", f"status={summary['status']}", summary["status"] == STATUS_PARTIAL)
    check("输出无补充字段", f"keys={sorted(summary)}",
          not (FORBIDDEN_KEYS & set(summary)))


def case_degraded_all():
    print("[守卫] 全部点位降级")
    obs = observe_tool_result(
        "ts_aggregate", "",
        {"success": True, "count": 0, "degraded_params": ["A", "B"]},
        {"params": "A,B"},
    )
    check("degraded_all", f"codes={codes(obs)}", "degraded_all" in codes(obs))

    # 未指定 params 且仍有数据：不能把部分空点位当“全部为空”
    partial = observe_tool_result(
        "ts_query", "",
        {"success": True, "count": 10, "empty_params": ["A"]},
    )
    check("未指定 params 的部分空只算 soft", f"codes={codes(partial)}",
          "empty_result" not in codes(partial)
          and "empty_result_some" in codes(partial))


def case_shell_positive():
    print("[守卫] shell 正向证据")
    read = observe_tool_result(
        "execute", "skill file content",
        tool_input={"command": "cat skills/cc-spc/SKILL.md"},
    )
    check("只读命令不算正向", f"positive={read.positive}", read.positive is False)
    script = observe_tool_result(
        "execute", "| param | cpk |\n| PW_T_CYC | 1.15 |",
        tool_input={"command": "python3 skills/cc-spc/scripts/spc_report.py"},
    )
    check("技能脚本成功算正向", f"positive={script.positive}", script.positive is True)


def case_status_constants():
    print("[守卫] 状态常量")
    check("无有效结论字面量", CONCLUSION_STATUS_NONE, CONCLUSION_STATUS_NONE == "无有效结论")
    check("可下结论字面量", CONCLUSION_STATUS_VALID, CONCLUSION_STATUS_VALID == "可下结论")


def main() -> int:
    case_spec_missing()
    case_bad_argument()
    case_valid_tool()
    case_empty_result()
    case_capability_all()
    case_guard_all_skip()
    case_skill_failed()
    case_subagent()
    case_answer_status()
    case_hard_plus_positive()
    case_degraded_all()
    case_shell_positive()
    case_status_constants()

    failed = [r for r in RESULTS if not r[2]]
    print()
    print(f"共 {len(RESULTS)} 条断言，通过 {len(RESULTS) - len(failed)} 条，失败 {len(failed)} 条。")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())


def test_conclusion_guard():
    """pytest 入口：任一断言失败即失败。"""
    RESULTS.clear()
    case_spec_missing()
    case_bad_argument()
    case_valid_tool()
    case_empty_result()
    case_capability_all()
    case_guard_all_skip()
    case_skill_failed()
    case_subagent()
    case_answer_status()
    case_hard_plus_positive()
    case_degraded_all()
    case_shell_positive()
    case_status_constants()
    assert not [r for r in RESULTS if not r[2]]
