# -*- coding: utf-8 -*-
"""元技能工具：把 4 个元技能串成「现有技能覆盖不了时」的兜底链路。

为什么需要单独一层
------------------
`skills/` 里 26 个领域技能是**已固化的口径**，遇到没覆盖的问题（新表、新指标、
模型也没见过的问法）以前只能靠模型硬猜 SQL。这里补三个工具：

* ``find_capability`` —— 先查「到底有没有东西能覆盖这个需求」：同时扫
  ``skills/`` 与子代理目录，按关键词重合度打分，给出候选与调用方式。查不到就明说
  没覆盖，走元技能链路。
* ``run_meta_skill`` —— 只允许调用 4 个元技能（SQL 锻造 / 只读取数 / CSV 落盘 /
  代码生成），带独立预算，防止模型把元技能当万能锤子乱敲。
* ``run_meta_pipeline`` —— 一条命令跑完「问句 → 定位表 → 取数落 CSV → 生成并执行
  分析代码」，三段输出合并返回，省得模型分三次试探。

降级原则：任何一段失败都把**工具问题**与**数据结论**分开写清，不允许因为驱动缺失
或路径错误就回答「没有数据」。
"""
from __future__ import annotations

import re
import threading
from contextvars import ContextVar
from typing import Any

from subagents.core.skills import run_skill_envelope
from subagents.core.tooling import tool

#: 允许元技能工具调用的技能白名单。领域技能走主代理的 `run_mes_skill`，
#: 这里刻意不放行，避免子代理绕过领域铁律直接跑领域技能。
META_SKILLS: dict[str, str] = {
    "fmg-mes-sql-forge": "问句反查表与列，生成并校验只读 SQL（含模板与 lint）",
    "fmg-mes-db-read": "直接执行只读 SQL / 抽样 / 逐列画像（探针 + 降级）",
    "fmg-mes-csv-export": "把查询落成可追溯 CSV（UTF-8 BOM + .meta.json + manifest）",
    "fmg-mes-analysis-codegen": "按 CSV 字段元信息生成 Python 分析代码并执行",
}

_META_TURN_BUDGET = 6
_budget_lock = threading.Lock()
_budget_state: ContextVar[dict[str, int] | None] = ContextVar(
    "meta_budget_state", default=None
)


def _state() -> dict[str, int]:
    state = _budget_state.get()
    if state is None:
        state = {"used": 0}
        _budget_state.set(state)
    return state


def reset_meta_budget() -> None:
    """每次请求开始前调用（与技能预算一起重置）。"""
    _budget_state.set({"used": 0})


def meta_budget_state() -> dict[str, int]:
    return {"used": _state()["used"], "limit": _META_TURN_BUDGET}


def _consume() -> bool:
    state = _state()
    with _budget_lock:
        if state["used"] >= _META_TURN_BUDGET:
            return False
        state["used"] += 1
        return True


# ------------------------------------------------------------------ 能力检索

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[\u4e00-\u9fa5]{2,}")


def _tokens(text: str) -> set[str]:
    """把中文长串切成 2 字滑窗，英文按下划线/长度切词 —— 只为打分，不做分词器。"""
    out: set[str] = set()
    for chunk in _TOKEN_RE.findall(text or ""):
        if chunk.isascii():
            for part in re.split(r"[_\W]+", chunk):
                if len(part) >= 2:
                    out.add(part.lower())
            continue
        out.add(chunk)
        for index in range(len(chunk) - 1):
            out.add(chunk[index:index + 2])
    return out


def _score(need_tokens: set[str], name: str, description: str) -> int:
    if not need_tokens:
        return 0
    name_text = (name or "").lower()
    body = (description or "").lower()
    score = 0
    for token in need_tokens:
        if token in name_text:
            score += 5
        if token in body:
            score += 1
    return score


def _candidates() -> list[dict[str, Any]]:
    """技能 + 子代理的统一候选表。两者任一不可用都不让整个工具失败。"""
    items: list[dict[str, Any]] = []
    try:
        from core import skill_bridge  # type: ignore

        for skill in skill_bridge.discover_skills():
            items.append({
                "kind": "技能",
                "name": skill.name,
                "description": skill.description,
                "executable": bool(skill.has_script),
            })
    except Exception:  # noqa: BLE001 - 技能目录读不到时只影响候选表
        pass
    try:
        from subagents.registry import load_subagents  # type: ignore

        for agent in load_subagents():
            items.append({
                "kind": "子代理",
                "name": agent.get("name", ""),
                "description": agent.get("description", ""),
                "executable": True,
            })
    except Exception:  # noqa: BLE001
        pass
    return items


def _how_to_call(item: dict[str, Any]) -> str:
    name = item["name"]
    if item["kind"] == "技能":
        if name in META_SKILLS:
            return f'`run_meta_skill(skill="{name}", argv=[])`'
        return "由主代理 `run_mes_skill` 调用（子代理不直接调用领域技能）"
    return f"派 `{name}` 子代理"


@tool
def find_capability(need: str, limit: int = 6, kind: str = "all") -> str:
    """Check whether any existing skill or subagent already covers a need.

    Call this FIRST when a question does not obviously match a known skill or
    subagent, before writing SQL by hand. `need` is the user question or a short
    capability phrase such as "Cp/Cpk 按设备分组" or "涂胶胶宽分布". `kind` is
    `all` / `skill` / `agent` to filter candidates.
    Returns a Markdown table of candidates with an overlap score and how to
    invoke each one; when nothing scores above zero it says so explicitly and
    points to `run_meta_pipeline` instead of letting a model improvise SQL."""
    if not _consume():
        return f"本轮元技能调用已达上限（{_META_TURN_BUDGET} 次）。停止检索，基于已有证据作答。"
    need_tokens = _tokens(need)
    items = _candidates()
    if kind == "skill":
        items = [item for item in items if item["kind"] == "技能"]
    elif kind == "agent":
        items = [item for item in items if item["kind"] == "子代理"]
    scored = []
    for item in items:
        score = _score(need_tokens, item["name"], item["description"])
        if score > 0:
            scored.append((score, item))
    scored.sort(key=lambda pair: -pair[0])
    lines = [f"# 能力检索：`{need}`", ""]
    if not scored:
        lines += [
            "**没有任何技能或子代理与这个需求有词面重合**（这很正常：新表、新指标、"
            "新问法本来就不在既有词汇表里）。",
            "",
            "不要凭记忆猜表名写 SQL。按元技能链路走：",
            "",
            "```text",
            'run_meta_pipeline(question="<原问题>")   # 定位表 → 落 CSV → 生成并执行分析代码',
            "```",
            "",
            "如果已经知道表名，直接 `run_meta_pipeline(question=..., table=\"Pack_Xxx\")`。",
        ]
        return "\n".join(lines)
    lines += ["| 类型 | 名称 | 匹配度 | 说明 | 调用方式 |", "|---|---|---|---|---|"]
    for score, item in scored[: max(1, limit)]:
        verdict = "高" if score >= 12 else ("中" if score >= 6 else "低")
        description = (item["description"] or "").replace("\n", " ")
        if len(description) > 90:
            description = description[:90] + "…"
        lines.append(
            f"| {item['kind']} | `{item['name']}` | {verdict}（{score}） | "
            f"{description} | {_how_to_call(item)} |"
        )
    best = scored[0][1]
    weak = scored[0][0] < 6
    if weak:
        # 词面重合太弱：前面那张表只能当「也许沾边」的参考，不能当答案。
        lines += [
            "",
            f"## 判定：覆盖不足（最高分 {scored[0][0]} < 6）",
            "",
            "这些候选只是「词面沾边」，**没有一个真的覆盖该需求**。不要生搬硬套，"
            "按元技能链路自己走一遍：",
            "",
            "```text",
            'run_meta_pipeline(question="<原问题>", group="<分组列>")   # 定位表 → 落 CSV → 分析',
            "```",
            "",
            "或按子代理提示派给 `mes-general-analyst`（它自己会调元技能）。",
        ]
    lines += [
        "",
        (
            f"## 线索：`{best['name']}`（{best['kind']}）可以先看口径，但不要直接套用"
            if weak
            else f"## 建议：先用 `{best['name']}`（{best['kind']}）核实口径"
        ),
        "",
    ]
    if best["kind"] == "技能" and best["name"] in META_SKILLS:
        lines.append(f'```text\nrun_meta_skill(skill="{best["name"]}", argv=[])\n```')
    elif best["kind"] == "技能":
        lines.append("该技能由**主代理**调用；子代理请把需求写清并请求派单，不要自行重写口径。")
    else:
        lines.append(f"把该需求作为任务派给 `{best['name']}`，并附上时间窗与样本量要求。")
    lines += [
        "",
        "> 匹配度只说明「词面像」，**不代表口径对**；执行前仍需按技能输出核对表名与列名。",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ 元技能执行

def _run(skill: str, argv: list[str], timeout_s: int = 90, stdin_text: str = "") -> dict[str, Any]:
    return run_skill_envelope(skill, argv, timeout_s=timeout_s, stdin_text=stdin_text or None)


def _envelope_text(skill: str, result: dict[str, Any]) -> str:
    if result.get("ok"):
        return result.get("stdout") or f"（技能 `{skill}` 无输出）"
    detail = [
        f"技能 `{skill}` 执行失败（kind={result.get('kind')}）",
        str(result.get("message") or ""),
    ]
    stderr = (result.get("stderr") or "")[-600:]
    if stderr:
        detail.append(f"stderr: {stderr}")
    detail.append("这是**工具问题，不是数据问题**：不要据此回答「没有数据」。")
    return "\n".join(detail)


@tool
def run_meta_skill(skill: str, argv: list[str] | None = None, stdin_text: str = "") -> str:
    """Run one of the four meta-skills to get data or code when nothing else fits.

    Allowed `skill` values only: `fmg-mes-sql-forge`, `fmg-mes-db-read`,
    `fmg-mes-csv-export`, `fmg-mes-analysis-codegen`. `argv` is the raw argv
    tail, e.g. ["from-question", "涂胶胶宽分布偏大"] or ["probe"] or
    ["profile", "--table", "Pack_GlueData", "--col", "GlueWidth"].
    Call it with `argv=[]` first: every meta-skill prints its own subcommand
    table, so you pick the right one instead of guessing.
    Returns the skill's Markdown output, or a structured failure reason. A
    failure means the toolchain broke - never report it as a data finding."""
    if not _consume():
        return f"本轮元技能调用已达上限（{_META_TURN_BUDGET} 次）。停止调用，立刻基于已有证据给出答案。"
    if skill not in META_SKILLS:
        return (
            f"`{skill}` 不在元技能白名单里（只允许：{', '.join(META_SKILLS)}）。"
            f"领域口径请让主代理用 `run_mes_skill` 调用。"
        )
    return _envelope_text(skill, _run(skill, list(argv or []), stdin_text=stdin_text))


_TABLE_LINE = re.compile(r"##\s*建议起点[：:]\s*`?([A-Za-z_][A-Za-z0-9_]*)`?")
_CSV_LINE = re.compile(r"-\s*CSV[：:]\s*`([^`]+)`")
_MAX_STEP_CHARS = 6000


def _clip(text: str, limit: int = _MAX_STEP_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n\n…（本段已截断，完整内容请单独调用该子命令）"


@tool
def run_meta_pipeline(
    question: str,
    table: str = "",
    max_rows: int = 3000,
    group: str = "",
    lsl: float | None = None,
    usl: float | None = None,
    tag: str = "",
) -> str:
    """Run the full fallback chain: locate table -> export CSV -> generated analysis.

    Use this when the question needs numbers that no existing skill covers.
    Steps, all read-only:
    1. `fmg-mes-sql-forge from-question` locates the most likely table for
       `question` (skip by passing `table`, e.g. "Pack_GlueData").
    2. `fmg-mes-csv-export export` writes the sample to
       `data/exports/<stamp>-<tag>/` with a `.meta.json` sidecar.
    3. `fmg-mes-analysis-codegen run` generates and executes a standalone
       analysis script: describe / histogram / Pareto / pass rate / group
       comparison, auto-skipping constant and all-null columns.
    `group` is an optional grouping column (e.g. "ProgramCode", "EquipmentCode");
    `lsl`/`usl` are spec limits from the process sheet - omit them unless they
    are documented, because Cpk without real limits is fabrication.
    Returns one Markdown report with the three steps clearly separated. If a
    step fails the output says which step broke and why; a broken toolchain is
    never a data conclusion."""
    if not _consume():
        return f"本轮元技能调用已达上限（{_META_TURN_BUDGET} 次）。停止调用，立刻基于已有证据给出答案。"

    parts: list[str] = [f"# 元技能链路：`{question}`", ""]
    resolved = table.strip()

    locate = _run("fmg-mes-sql-forge", ["from-question", question])
    locate_text = _envelope_text("fmg-mes-sql-forge", locate)
    if not locate.get("ok"):
        parts += ["## 步骤 1 / 3 · 定位表 —— **失败**", "", _clip(locate_text), ""]
        parts += ["链路终止：定位不到表就不要取数，也不要猜表名。"]
        return "\n".join(parts)
    if not resolved:
        found = _TABLE_LINE.search(locate_text)
        resolved = found.group(1) if found else ""
    parts += ["## 步骤 1 / 3 · 定位表", "", _clip(locate_text, 2500), ""]
    if not resolved:
        parts += [
            "**没能从问句里定位到表**：请补充业务对象（哪道工序 / 哪张单据），"
            "或直接给出表名后重跑。",
        ]
        return "\n".join(parts)
    parts += [f"选取表：`{resolved}`", ""]

    stamp_tag = (tag or "meta-pipeline").strip()
    export = _run(
        "fmg-mes-csv-export",
        ["export", "--table", resolved, "--max-rows", str(max(1, max_rows)), "--tag", stamp_tag],
        timeout_s=180,
    )
    export_text = _envelope_text("fmg-mes-csv-export", export)
    if not export.get("ok"):
        parts += ["## 步骤 2 / 3 · 取数落 CSV —— **失败**", "", _clip(export_text, 3000), "",
                  "链路终止：没有 CSV 就无法生成分析代码。"]
        return "\n".join(parts)
    parts += ["## 步骤 2 / 3 · 取数落 CSV", ""]
    csv_match = _CSV_LINE.search(export_text)
    csv_path = csv_match.group(1) if csv_match else ""
    parts += [_clip(export_text, 3000), ""]
    if not csv_path:
        parts += ["**没能解析出 CSV 路径**（导出输出格式变了）。请直接用 `run_meta_skill` 手动串联。"]
        return "\n".join(parts)

    argv = ["run", "--csv", csv_path, "--metric", "all"]
    if group.strip():
        argv += ["--group", group.strip()]
    if lsl is not None and usl is not None:
        argv += ["--lsl", str(lsl), "--usl", str(usl)]
    codegen = _run("fmg-mes-analysis-codegen", argv, timeout_s=180)
    parts += [
        (
            "## 步骤 3 / 3 · 生成并执行分析代码"
            if codegen.get("ok")
            else "## 步骤 3 / 3 · 生成并执行分析代码 —— **失败**"
        ),
        "",
        _envelope_text("fmg-mes-analysis-codegen", codegen),
        "",
        "## 使用这些数字时",
        "",
        f"- CSV 与生成脚本都在 `data/exports/`、`log/output/` 下，可复跑、可复核。",
        "- 常量列 / 全空列已被剔除；剔除清单在上面的输出里，报结论时要一并说明。",
        "- 没给 LSL/USL 就没有 Cpk —— 不要引用别处的限值硬套。",
        "- 样本量 < 30 时只作描述性参考，不要下能力结论。",
    ]
    return "\n".join(parts)


META_TOOLS = [find_capability, run_meta_skill, run_meta_pipeline]

__all__ = [
    "META_TOOLS",
    "META_SKILLS",
    "find_capability",
    "run_meta_skill",
    "run_meta_pipeline",
    "reset_meta_budget",
    "meta_budget_state",
]
