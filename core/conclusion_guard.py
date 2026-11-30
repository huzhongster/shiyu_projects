# -*- coding: utf-8 -*-
"""core.conclusion_guard — 运行时「有没有得出有效结论」的证据判定。

设计原则
--------
纯函数、无 LLM、无数据库、无文件 IO。输入是**已经发生过的**工具输出、子 Agent
文本和最终回答；输出是一份可序列化的 ``conclusion_status``，供路由/日志/归档
复盘“为什么判定为无有效结论”。

触发分两级：

* ``hard``：确实没有可用结论（技能报错、缺规范限、样本不足、空结果……），
  在没有任何正向证据时会判定为 ``no_valid_conclusion``；
* ``soft``：部分失败或可修正错误（``bad_argument``、少量点位失败），
  不会单独判无结论，但会参与 ``partial`` 判定。

注意：本模块不判断“回答写得好不好”，只判断“数据链路有没有给出可用结论”。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.answer_policy import (
    extract_conclusion_status,
    extract_data_gap_reasons,
)
from prompts.conclusion_protocol import (
    CONCLUSION_STATUS_NONE,
    CONCLUSION_STATUS_PARTIAL,
    CONCLUSION_STATUS_VALID,
)

#: 判定状态
STATUS_VALID = "valid"
STATUS_PARTIAL = "partial"
STATUS_NO_VALID = "no_valid_conclusion"
STATUS_UNKNOWN = "unknown"

#: 工具状态 → 触发 code
_STATUS_TRIGGER_CODES = {
    "spec_missing": "spec_missing",
    "insufficient_samples": "insufficient_samples",
    "not_analyzable": "not_analyzable",
    "error": "tool_error",
}

#: 视为“正向证据”的分析型工具
_ANALYSIS_TOOLS = {
    "ts_query",
    "ts_aggregate",
    "ts_stats",
    "capability_index",
    "capability_all",
    "spc_control_limits",
    "spc_chart_data",
}

#: 这些 soft code 会把状态降为 partial（而不是 valid）
_PARTIAL_CODES = {"partial_analysis", "subagent_partial", "answer_partial"}

_SKILL_FAIL_RE = re.compile(r"\[Command failed with exit code (\d+)\]")
_SKILL_TIMEOUT_RE = re.compile(r"Command timed out|exit code 124", re.I)
_EMPTY_TABLE_CELL_RE = re.compile(r"^\s*\|(?:\s*[-—]+\s*\|)+\s*$")
_DATA_INSUFFICIENT_RE = re.compile(r"数据不足|无法得出结论|无法计算|得不出结论|未出结论")
_READ_ONLY_SHELL_RE = re.compile(
    r"^\s*(?:cat|ls|head|tail|grep|sed|awk|find|wc|stat|file|read)\b", re.I)


@dataclass
class Trigger:
    """一条“无有效结论”的证据。"""

    code: str
    source: str  # tool | subagent | answer
    name: str
    reason: str
    severity: str = "hard"  # hard | soft


@dataclass
class Observation:
    """一次工具/子 Agent/回答的观测结果。"""

    source: str
    name: str
    positive: bool = False
    triggers: List[Trigger] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _as_text(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    content = getattr(raw, "content", None)
    if content is not None:
        return str(content)
    return str(raw)


def _as_dict(parsed: Any) -> Optional[Dict[str, Any]]:
    if isinstance(parsed, dict):
        return parsed
    if isinstance(parsed, str):
        try:
            value = json.loads(parsed)
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None
    return None


def _status(parsed: Dict[str, Any]) -> str:
    return str(parsed.get("status") or "").strip().lower()


def _requested_params(tool_input: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(tool_input, dict):
        return []
    raw = tool_input.get("params")
    if raw is None:
        raw = tool_input.get("param")
    if isinstance(raw, str):
        return [p.strip() for p in re.split(r"[,，\s]+", raw) if p.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(p).strip() for p in raw if str(p).strip()]
    return []


def _covers_all(requested: List[str], candidates: List[str]) -> bool:
    if not candidates:
        return False
    if not requested:
        return True
    return all(item in candidates for item in requested)


def _unique_triggers(triggers: List[Trigger]) -> List[Trigger]:
    seen: set[tuple[str, str, str]] = set()
    result: List[Trigger] = []
    for trigger in triggers:
        key = (trigger.code, trigger.source, trigger.name)
        if key in seen:
            continue
        seen.add(key)
        result.append(trigger)
    return result


def _add(
    triggers: List[Trigger],
    code: str,
    source: str,
    name: str,
    reason: str,
    severity: str = "hard",
) -> None:
    triggers.append(Trigger(code=code, source=source, name=name,
                            reason=reason, severity=severity))


# ---------------------------------------------------------------------------
# 技能 shell 输出
# ---------------------------------------------------------------------------

def _skill_triggers(text: str, name: str) -> List[Trigger]:
    triggers: List[Trigger] = []
    if not text.strip():
        return triggers

    match = _SKILL_FAIL_RE.search(text)
    if match and match.group(1) != "0":
        _add(triggers, "skill_failed", "tool", name,
             f"技能脚本退出码 {match.group(1)}", "hard")
    if _SKILL_TIMEOUT_RE.search(text):
        _add(triggers, "skill_timeout", "tool", name, "技能脚本超时", "hard")
    if "<no output>" in text:
        _add(triggers, "skill_empty", "tool", name, "技能脚本无输出", "hard")

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    stderr_only = bool(lines) and all(
        line.startswith("[stderr]")
        for line in lines
        if not line.startswith("[Command ")
    )
    if stderr_only and not any(line.startswith("[Command succeeded") for line in lines):
        _add(triggers, "skill_stderr_only", "tool", name,
             "技能脚本只有 stderr 报错", "hard")

    table_lines = [line for line in lines if line.startswith("|")]
    if len(table_lines) >= 2:
        data_lines = [
            line for line in table_lines
            if not re.match(r"^\s*\|[\s:|-]+\|\s*$", line)
        ]
        if data_lines and all(_EMPTY_TABLE_CELL_RE.match(line) for line in data_lines):
            _add(triggers, "skill_empty_table", "tool", name,
                 "技能输出表格全部为空", "hard")
    return triggers


# ---------------------------------------------------------------------------
# 业务工具 JSON 输出
# ---------------------------------------------------------------------------

def _json_triggers(
    name: str,
    parsed: Dict[str, Any],
    tool_input: Optional[Dict[str, Any]],
) -> List[Trigger]:
    triggers: List[Trigger] = []
    status = _status(parsed)
    success = parsed.get("success")
    requested = _requested_params(tool_input)

    if status in _STATUS_TRIGGER_CODES:
        _add(triggers, _STATUS_TRIGGER_CODES[status], "tool", name,
             f"status={status}", "hard")

    if parsed.get("reference_only") is True:
        _add(triggers, "spec_missing", "tool", name,
             "reference_only=true（缺规范限）", "hard")

    if parsed.get("insufficient_history"):
        _add(triggers, "insufficient_history", "tool", name,
             "insufficient_history（历史数据不足）", "hard")

    degraded = parsed.get("degraded_params")
    if isinstance(degraded, list) and degraded:
        if (requested and _covers_all(requested, [str(item) for item in degraded])) or (
            not requested and _to_int(parsed.get("count")) == 0
        ):
            _add(triggers, "degraded_all", "tool", name,
                 f"degraded_params 覆盖全部请求点位：{degraded}", "hard")
        else:
            _add(triggers, "degraded_some", "tool", name,
                 f"部分点位降级：{degraded}", "soft")

    empty = parsed.get("empty_params")
    if isinstance(empty, list) and empty:
        if (requested and _covers_all(requested, [str(item) for item in empty])) or (
            not requested and _to_int(parsed.get("count")) == 0
        ):
            _add(triggers, "empty_result", "tool", name,
                 f"empty_params 覆盖全部请求点位：{empty}", "hard")
        else:
            _add(triggers, "empty_result_some", "tool", name,
                 f"部分点位无数据：{empty}", "soft")

    # capability_all：按 ok / 失败计数判定，而不是看 success（它恒为 true）
    if name == "capability_all":
        total = _to_int(parsed.get("total"))
        ok = _to_int(parsed.get("ok"))
        failures = sum(_to_int(parsed.get(key)) for key in
                       ("spec_missing", "insufficient", "not_analyzable", "error"))
        if total > 0 and ok == 0:
            _add(triggers, "no_ok_capability", "tool", name,
                 f"capability_all total={total}, ok=0", "hard")
        elif total > 0 and ok > 0 and failures > 0:
            _add(triggers, "partial_analysis", "tool", name,
                 f"capability_all 部分失败：ok={ok}, failures={failures}", "soft")

    # ts_stats：守卫全部不可用（guard code 可能是 "usable" 或 "ok"）
    if name == "ts_stats":
        summary = parsed.get("guard_summary")
        if isinstance(summary, dict) and summary:
            total = sum(_to_int(v) for v in summary.values())
            usable = _to_int(summary.get("usable")) + _to_int(summary.get("ok"))
            if total > 0 and usable == 0:
                _add(triggers, "not_analyzable", "tool", name,
                     f"guard_summary 全部不可用：{summary}", "hard")
            elif usable > 0 and total > usable:
                _add(triggers, "not_analyzable_some", "tool", name,
                     f"部分点位被守卫拦截：{summary}", "soft")

    # 取数类：count=0 或 failed_params 覆盖全部
    if name in {"ts_query", "ts_aggregate"}:
        count = parsed.get("count")
        if count is not None and _to_int(count) == 0:
            _add(triggers, "empty_result", "tool", name,
                 "count=0（窗口内没有读数）", "hard")
        failed = parsed.get("failed_params")
        if isinstance(failed, list) and failed:
            if (requested and _covers_all(requested, [str(item) for item in failed])) or (
                not requested and _to_int(count) == 0
            ):
                _add(triggers, "aggregate_failed", "tool", name,
                     f"failed_params 覆盖全部请求点位：{failed}", "hard")
            else:
                _add(triggers, "aggregate_failed_some", "tool", name,
                     f"部分点位聚合失败：{failed}", "soft")

    # describe_point 的嵌套错误：不要把“没有规范限”本身当无结论
    if name == "describe_point":
        for key in ("describe", "spec"):
            sub = parsed.get(key)
            if isinstance(sub, dict) and sub.get("error"):
                _add(triggers, "tool_partial_error", "tool", name,
                     f"{key} 子调用失败：{sub.get('error')}", "soft")

    # 报告/附件类失败：不是数据结论缺失，但值得记录
    if name == "finalize_report" and parsed.get("result") is False:
        _add(triggers, "artifact_error", "tool", name,
             str(parsed.get("error") or "报告生成失败"), "soft")
    if name == "attachment_read" and parsed.get("result") is False:
        _add(triggers, "attachment_error", "tool", name,
             str(parsed.get("error") or "附件读取失败"), "soft")

    # 通用 success=false：已有具体 status 触发时不再重复记 tool_error
    if success is False:
        if status == "bad_argument":
            _add(triggers, "bad_argument", "tool", name,
                 str(parsed.get("error") or "参数错误"), "soft")
        elif status not in _STATUS_TRIGGER_CODES:
            _add(triggers, "tool_error", "tool", name,
                 str(parsed.get("error") or f"status={status or 'error'}"), "hard")

    return triggers


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _is_positive(name: str, parsed: Dict[str, Any], triggers: List[Trigger]) -> bool:
    if any(trigger.severity == "hard" for trigger in triggers):
        return False
    status = _status(parsed)

    if name == "capability_all":
        return _to_int(parsed.get("ok")) > 0
    if name == "ts_stats":
        summary = parsed.get("guard_summary")
        if isinstance(summary, dict):
            return (_to_int(summary.get("usable")) + _to_int(summary.get("ok"))) > 0
        return bool(parsed.get("stats"))
    if name in {"ts_query", "ts_aggregate"}:
        return _to_int(parsed.get("count")) > 0
    if name == "capability_index":
        if status == "ok":
            return parsed.get("cpk_value") is not None or parsed.get("cp_value") is not None
        return False
    if name in {"spc_control_limits", "spc_chart_data"}:
        return status == "ok"
    if name == "describe_point":
        return parsed.get("success") is True and not any(
            isinstance(parsed.get(key), dict) and parsed[key].get("error")
            for key in ("describe", "spec")
        )
    if name == "finalize_report":
        return parsed.get("result") is True
    if name == "spec_limits_upsert":
        return parsed.get("success") is True
    if name in _ANALYSIS_TOOLS:
        return parsed.get("success") is True and status in {"", "ok"}
    return parsed.get("success") is True and status in {"", "ok"}


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------

def observe_tool_result(
    name: str,
    raw_output: Any,
    parsed: Any = None,
    tool_input: Optional[Dict[str, Any]] = None,
) -> Observation:
    """把一次工具调用结果转成 Observation。"""
    text = _as_text(raw_output)
    data = _as_dict(parsed)
    triggers: List[Trigger] = []

    is_shell = name in {"execute", "bash", "shell"} or bool(_SKILL_FAIL_RE.search(text))
    if is_shell:
        triggers.extend(_skill_triggers(text, name))

    if data is not None:
        triggers.extend(_json_triggers(name, data, tool_input))

    triggers = _unique_triggers(triggers)
    if data is not None:
        positive = _is_positive(name, data, triggers)
    elif is_shell:
        command = str((tool_input or {}).get("command") or "")
        read_only = bool(_READ_ONLY_SHELL_RE.match(command))
        positive = (
            bool(text.strip())
            and not read_only
            and not any(t.severity == "hard" for t in triggers)
        )
    else:
        positive = False

    return Observation(source="tool", name=name, positive=positive, triggers=triggers)


def observe_subagent_result(name: str, text: str) -> Observation:
    """把一次子 Agent 输出转成 Observation（解析结论状态/数据不足原因）。"""
    status = extract_conclusion_status(text or "")
    reasons = extract_data_gap_reasons(text or "")
    triggers: List[Trigger] = []

    if status == CONCLUSION_STATUS_NONE:
        _add(triggers, "subagent_no_conclusion", "subagent", name,
             reasons[0] if reasons else "子 Agent 判定无有效结论", "hard")
    elif status == CONCLUSION_STATUS_PARTIAL:
        _add(triggers, "subagent_partial", "subagent", name,
             reasons[0] if reasons else "子 Agent 判定部分可下结论", "soft")
    elif not status and _DATA_INSUFFICIENT_RE.search(text or ""):
        _add(triggers, "subagent_no_conclusion", "subagent", name,
             reasons[0] if reasons else "子 Agent 表示数据不足、未出结论", "hard")

    return Observation(source="subagent", name=name, positive=status == CONCLUSION_STATUS_VALID,
                       triggers=_unique_triggers(triggers))


def observe_answer(answer: str) -> Observation:
    """把最终回答转成 Observation。"""
    status = extract_conclusion_status(answer or "")
    reasons = extract_data_gap_reasons(answer or "")
    triggers: List[Trigger] = []

    if status == CONCLUSION_STATUS_NONE:
        _add(triggers, "answer_no_conclusion", "answer", "assistant",
             reasons[0] if reasons else "回答判定无有效结论", "hard")
    elif status == CONCLUSION_STATUS_PARTIAL:
        _add(triggers, "answer_partial", "answer", "assistant",
             reasons[0] if reasons else "回答判定部分可下结论", "soft")
    elif not status and _DATA_INSUFFICIENT_RE.search(answer or ""):
        _add(triggers, "answer_data_insufficient", "answer", "assistant",
             reasons[0] if reasons else "回答表示数据不足/无法计算", "hard")

    return Observation(source="answer", name="assistant",
                       positive=status == CONCLUSION_STATUS_VALID,
                       triggers=_unique_triggers(triggers))


def summarize_conclusion(
    observations: List[Observation],
    answer: str,
) -> Dict[str, Any]:
    """汇总工具/子 Agent/回答证据，产出 conclusion_status（纯诊断）。"""
    answer_obs = observe_answer(answer)
    all_obs = list(observations or []) + [answer_obs]
    triggers = _unique_triggers([t for obs in all_obs for t in obs.triggers])
    hard = [t for t in triggers if t.severity == "hard"]
    soft = [t for t in triggers if t.severity == "soft"]
    positive = any(obs.positive for obs in all_obs)
    answer_status = extract_conclusion_status(answer or "")
    reasons_from_answer = extract_data_gap_reasons(answer or "")

    if answer_status == CONCLUSION_STATUS_NONE:
        status = STATUS_NO_VALID
    elif answer_status == CONCLUSION_STATUS_PARTIAL:
        status = STATUS_PARTIAL
    elif hard and not positive:
        status = STATUS_NO_VALID
    elif hard and positive:
        status = STATUS_PARTIAL
    elif answer_status == CONCLUSION_STATUS_VALID:
        status = STATUS_VALID
    elif any(t.code in _PARTIAL_CODES for t in soft):
        status = STATUS_PARTIAL if positive else STATUS_UNKNOWN
    elif positive:
        status = STATUS_VALID
    else:
        status = STATUS_UNKNOWN

    reasons: List[str] = []
    for trigger in hard + soft:
        if trigger.reason and trigger.reason not in reasons:
            reasons.append(trigger.reason)
    for reason in reasons_from_answer:
        if reason and reason not in reasons:
            reasons.append(reason)

    evidence = [
        {
            "source": trigger.source,
            "name": trigger.name,
            "code": trigger.code,
            "severity": trigger.severity,
            "reason": trigger.reason,
        }
        for trigger in triggers
    ]
    trigger_codes: List[str] = []
    for trigger in triggers:
        if trigger.code not in trigger_codes:
            trigger_codes.append(trigger.code)

    return {
        "status": status,
        "answer_status": answer_status or "unknown",
        "runtime_detected": bool(triggers),
        "trigger_codes": trigger_codes,
        "reasons": reasons[:5],
        "evidence": evidence,
    }


__all__ = [
    "Observation",
    "STATUS_NO_VALID",
    "STATUS_PARTIAL",
    "STATUS_UNKNOWN",
    "STATUS_VALID",
    "Trigger",
    "observe_answer",
    "observe_subagent_result",
    "observe_tool_result",
    "summarize_conclusion",
]
