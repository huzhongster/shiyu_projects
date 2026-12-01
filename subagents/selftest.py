# -*- coding: utf-8 -*-
"""subagents.selftest —— 子 Agent 清单自检（不联网、不连库）。

为什么需要它
------------
子 Agent 的故障模式几乎全是**静默的**：

* ``subagent_type`` 是自由字符串，主 Agent 打错名字不会在 schema 层被拦，
  运行时只得到一句错误串 → 表现成"从来不派单"；
* 提示词 ``.md`` 缺失/被清空 → 子 Agent 退化成无约束聊天模型，不报错；
* 提示词里点名了一个不存在的工具 → 模型反复尝试、反复失败；
* ``description`` 太短 → 主 Agent 判断不出何时该派发；
* 新增子 Agent 忘了登记进度文案 → 前端显示生硬的英文 name。

这些都不会让服务起不来，所以必须有一组**显式断言**把它们变成红灯。

用法::

    python subagents/selftest.py          # 人类可读
    python subagents/selftest.py --json   # 机器可读（CI 用）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from subagents import (  # noqa: E402
    ALL_SUBAGENTS,
    DESC_MIN,
    REQUIRED_KEYS,
    SUBAGENT_LOAD_ERRORS,
    SUBAGENT_NAMES,
)
from subagents._loader import MIN_PROMPT_CHARS  # noqa: E402

#: 允许出现在提示词里的内置工具名（deepagents/langchain 注入）。
BUILTIN_TOOLS = frozenset({
    "write_todos", "ls", "read_file", "write_file", "edit_file",
    "glob", "grep", "execute", "task", "compact_conversation",
})

#: 提示词里会被反引号包起来、但**不是工具**的领域词汇：表名/列名/measurement/
#: 其它子 Agent 的名字。不做这份白名单的话，「`status_code` 是 OK/NOK」这种
#: 纯口径说明会被误判成"幽灵工具"。
DOMAIN_VOCAB = frozenset({
    # 列名
    "error_code", "status_code", "point_id", "snapshot_date", "param_code",
    "judge_result", "supplier_code", "equipment_code", "station_code",
    "final_torque", "final_angle", "peak_torque", "cycle_time",
    "supplier_profile", "material_bom", "defect_event",
    # measurement
    "tightening_result",
    # 库名（``jac_`` 前缀不会被 mes_/poc_/rel_/node_ 规则自动放行）
    "jac_poc_mes", "jac_agent",
    # 其它子 Agent / 技能（技能名是连字符，一般匹配不到，这里兜一层）
    "query_rewriter", "query_router", "report_builder",
    "spc_analyst", "rca_investigator", "asset_supply_analyst",
})

#: 提示词里形如 ``mes_sql`` / ``ts_query`` 的标识符（下划线连接的小写词），
#: 只有处于"已知工具"集合里才算数，其余一律忽略（中文正文里有大量普通词）。
_IDENT_RE = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")


def _is_tool_like(token: str, known: frozenset[str]) -> bool:
    """该 token 是否应当被当作"工具名"来校验。

    ``mes_*`` / ``poc_*`` 一律视为表名放行（本项目的表命名空间），其余只有
    落在 :data:`DOMAIN_VOCAB` 里才放行——新增一个真正的工具名不会被误放行，
    而误把列名写进提示词时，失败信息会提示把它登记到 DOMAIN_VOCAB。
    """
    if token in known or token in DOMAIN_VOCAB:
        return False
    return not token.startswith(("mes_", "poc_", "rel_", "node_"))


def _custom_tool_names() -> frozenset[str]:
    try:
        from tools.server_tools import CUSTOM_TOOLS

        return frozenset(getattr(t, "name", "") for t in CUSTOM_TOOLS) - {""}
    except Exception:  # noqa: BLE001 - 依赖缺失时降级为"跳过工具名校验"
        return frozenset()


def _check(payload: dict) -> tuple[bool, str]:
    """执行一条断言，返回 (通过?, 失败说明)。"""
    return bool(payload["ok"]), payload.get("detail", "")


def run() -> dict:
    """跑完全部断言，返回 ``{ok, total, failed, items}``。"""
    items: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        items.append({"name": name, "ok": ok, "detail": detail})

    # ① 全部子 Agent 都通过了 ``subagents.__init__`` 的加载期校验
    add("load: 无降级项",
        not SUBAGENT_LOAD_ERRORS,
        "; ".join(SUBAGENT_LOAD_ERRORS) if SUBAGENT_LOAD_ERRORS else "")

    # ② 至少 1 个、且 name 唯一
    dup = {n for n in SUBAGENT_NAMES if SUBAGENT_NAMES.count(n) > 1}
    add("names: 非空且唯一",
        bool(SUBAGENT_NAMES) and not dup,
        f"重复={sorted(dup)}" if dup else ("" if SUBAGENT_NAMES else "一个子 Agent 都没有"))

    for spec in ALL_SUBAGENTS:
        nm = spec.get("name", "<unnamed>")
        prefix = f"[{nm}]"

        # ③ 必填键
        missing = [k for k in REQUIRED_KEYS if k not in spec]
        add(f"{prefix} 必填键齐全", not missing, f"缺少 {missing}")

        # ④ description 长度（主 Agent 只凭它决定是否派发）
        desc = spec.get("description", "") or ""
        add(f"{prefix} description ≥ {DESC_MIN}", len(desc) >= DESC_MIN,
            f"实际 {len(desc)} 字符")

        # ⑤ 提示词长度（占位文件等于没有提示词）
        prompt = spec.get("system_prompt", "") or ""
        add(f"{prefix} 提示词 ≥ {MIN_PROMPT_CHARS}", len(prompt) >= MIN_PROMPT_CHARS,
            f"实际 {len(prompt)} 字符")

        # ⑥ 提示词里点名的工具必须真实存在
        known = _custom_tool_names() | BUILTIN_TOOLS
        mentioned = set(_IDENT_RE.findall(prompt))
        ghost = sorted(t for t in mentioned if _is_tool_like(t, known))
        if _custom_tool_names():  # 依赖缺失时跳过
            add(f"{prefix} 提示词无幽灵工具", not ghost,
                f"这两个集合里都没有：{ghost}"
                "（真是工具就改名成已注册的；是列名/表名就登记到 DOMAIN_VOCAB）")

        # ⑦ 声明的 tools 必须都是真实的（general-purpose 用注册对象，文本子 Agent 用空表）
        declared = [getattr(t, "name", str(t)) for t in (spec.get("tools") or [])]
        bad = [t for t in declared if _custom_tool_names() and t not in _custom_tool_names()]
        add(f"{prefix} tools 均为真实工具", not bad, f"不存在：{bad}")

        # ⑧ skills 源目录必须存在
        skills = spec.get("skills") or []
        absent = [s for s in skills if not (_ROOT / str(s)).is_dir()]
        add(f"{prefix} skills 源目录存在", not absent, f"缺失：{absent}")

        # ⑨ 挂载了中间件（子 Agent 不继承父级，漏挂 = DeepSeek 收多模态块 400）
        add(f"{prefix} 已挂 middleware", bool(spec.get("middleware")),
            "子 Agent 不继承父级 middleware，漏挂 _deepseek_text_middleware 会 400")

    # ⑩ 进度文案覆盖（``prompts/tools.py:SUBAGENT_LABELS`` 是唯一来源）
    try:
        from prompts.tools import SUBAGENT_LABELS

        absent = sorted(set(SUBAGENT_NAMES) - set(SUBAGENT_LABELS))
        add("labels: 覆盖全部子 Agent", not absent, f"缺文案：{absent}")
    except Exception as exc:  # noqa: BLE001
        add("labels: 覆盖全部子 Agent", False, f"导入失败：{type(exc).__name__}: {exc}")

    # ⑪ general-purpose 只能出现一次（deepagents 内置那份必须被同名 spec 抑制）
    add("general-purpose 唯一", SUBAGENT_NAMES.count("general-purpose") == 1,
        f"出现 {SUBAGENT_NAMES.count('general-purpose')} 次"
        "（>1 说明内置那份没被抑制，=0 说明我们的接管失败）")

    # ⑫ general-purpose 必须带真实工具（否则它跟文本子 Agent 没区别）
    gp = next((s for s in ALL_SUBAGENTS if s.get("name") == "general-purpose"), None)
    add("general-purpose 带工具且不落盘",
        bool(gp) and len(gp.get("tools") or []) > 0
        and "finalize_report" not in [getattr(t, "name", "") for t in (gp.get("tools") or [])],
        "它应当拿到自定义工具，但不含 finalize_report（落盘归主 Agent）")

    failed = [i for i in items if not i["ok"]]
    return {"ok": not failed, "total": len(items), "failed": len(failed), "items": items}


def _print_human(summary: dict) -> None:
    print(f"子 Agent 自检 · 共 {summary['total']} 项 · "
          f"通过 {summary['total'] - summary['failed']} · 失败 {summary['failed']}\n")
    for item in summary["items"]:
        mark = "[OK]  " if item["ok"] else "[FAIL]"
        line = f"{mark} {item['name']}"
        if not item["ok"] and item["detail"]:
            line += f"\n         ✗ {item['detail']}"
        print(line)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    summary = run()
    if "--json" in argv:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_human(summary)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
