# -*- coding: utf-8 -*-
"""技能类工具：把 ``skills/`` 下的 CLI 技能暴露成 LangChain 工具。

这是「技能（SOP 文档） → 工具（可执行）」的唯一通道。刻意只做**一个**通用
``run_skill``，而不是给每个技能生成一个工具：技能数量会继续增长，每个技能
一个工具会让工具列表和提示词迅速膨胀。
注意参数名是 ``argv`` 而不是 ``args``：``langchain`` 的 ``@tool`` 会把形参名为
``args`` 的参数当成可变参数特殊处理（schema 里变成 ``v__args``），调用时直接抛
``TypeError: got an unexpected keyword argument 'v__args'``。这是个很隐蔽的坑。"""
from __future__ import annotations

import json
import threading
from contextvars import ContextVar

from subagents.core.skills import list_skills_text, run_skill_envelope
from subagents.core.tooling import tool

# 每轮对话的技能调用预算。纯 SOP 技能一次要回吐几 KB 正文，模型很容易陷入
# 「再查一个技能看看」的循环（实测单个问题连调 20 次 → 33 万输入 token）。
# 预算耗尽后工具直接返回终止语，让模型收敛到答案。
#
# 计数器必须是 **请求级** 的：原来是模块级 dict，FastAPI 下多个会话并发时
# 会互相扣额（A 把 B 的额度吃掉，或 B 的 reset 把 A 的计数清零）。这里用
# ContextVar 持有「可变 dict」：首次取值时创建，子任务继承同一个对象引用，
# 所以同一请求内的计数仍然累加，不同请求之间完全隔离。
_SKILL_TURN_BUDGET = 6
_budget_lock = threading.Lock()
_budget_state: ContextVar[dict[str, int] | None] = ContextVar(
    "skill_budget_state", default=None
)


def _state() -> dict[str, int]:
    state = _budget_state.get()
    if state is None:
        state = {"used": 0}
        _budget_state.set(state)
    return state


def reset_skill_budget() -> None:
    """每次请求开始前调用，重置本请求的技能调用计数。"""
    _budget_state.set({"used": 0})


def skill_budget_state() -> dict[str, int]:
    with _budget_lock:
        return {"used": _state()["used"], "limit": _SKILL_TURN_BUDGET}


def _consume_skill_budget() -> bool:
    state = _state()
    with _budget_lock:
        if state["used"] >= _SKILL_TURN_BUDGET:
            return False
        state["used"] += 1
        return True


@tool
def run_mes_skill(
    skill: str,
    argv: list[str] | None = None,
    timeout_s: int = 60,
    stdin_text: str = "",
) -> str:
    """Run an executable MES skill CLI from the skills/ directory.

    `skill` is the skill name such as `fmg-mes-dict` or `fmg-mes-sql-review`.
    `argv` is the raw argv tail, e.g. ["search", "追溯"] or ["table", "Pack_TestEOL"].
    Every `fmg-mes-*` skill is executable: call it with `argv=[]` first and it
    prints `## 能力 / ## 子命令 / ## 依赖表`, so you can pick the right
    subcommand instead of guessing. With no CSV/DB available, the `sql`
    subcommand prints runnable SELECTs for the analysis you asked about.
    `stdin_text` is piped to the script's stdin (fmg-mes-sql-review reads SQL from it).
    Returns the skill's Markdown output, or a structured failure reason when the
    skill is unknown / has no script / times out. Never invent output: if this
    tool fails, say so and fall back to the dictionary tools."""
    if not _consume_skill_budget():
        return (
            f"本轮技能调用已达上限（{_SKILL_TURN_BUDGET} 次）。停止调用技能，"
            f"立刻基于已获得的技能输出与字典信息给出最终答案。"
        )
    result = run_skill_envelope(
        skill, argv or [], timeout_s=timeout_s, stdin_text=stdin_text or None
    )
    if result.get("ok"):
        return result.get("stdout") or "（技能无输出）"
    # 纯 SOP 技能没有脚本，凭 guidance 字段把 SKILL.md 正文交给模型 —— 否则
    # 模型只会看到一句「请自行组织答案」，技能等于没生效。
    if result.get("kind") in {"guidance_only", "no_script"} and result.get("guidance"):
        return (
            f"技能 `{skill}` 是纯 SOP 文档（无脚本），以下为权威步骤，"
            f"请严格按其口径作答：\n\n{result['guidance']}"
        )
    detail = {
        "kind": result.get("kind"),
        "message": result.get("message"),
        "stderr": (result.get("stderr") or "")[-800:],
        "args": result.get("args"),
    }
    return "技能执行失败：" + json.dumps(detail, ensure_ascii=False)


@tool
def list_mes_skills() -> str:
    """List every MES skill with whether it is executable and what it covers."""
    return list_skills_text()


SKILL_TOOLS = [run_mes_skill, list_mes_skills]

__all__ = [
    "SKILL_TOOLS",
    "reset_skill_budget",
    "run_mes_skill",
    "list_mes_skills",
    "skill_budget_state",
]
