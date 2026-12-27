# -*- coding: utf-8 -*-
"""subagents —— 子 Agent 声明式清单。

每个子模块导出一个 ``deepagents.middleware.subagents.SubAgent`` 形状的 dict：

    {
      "name": str,               # 必填；必须全局唯一
      "description": str,        # 必填；主 Agent 只凭它决定是否派发
      "system_prompt": str,      # 必填；来自 subagents/prompts/<name>.md
      "tools": list,             # 建议显式写；省略 = 继承父 Agent 全部工具
      "skills": list[str],       # 可选；**技能源目录**（不是 SKILL.md 路径）
      "middleware": list,        # 可选；子 Agent 不继承父级 middleware
    }

## 三条容易踩的机制事实（对应 deepagents 0.6.7 源码）

1. **``"tools": []`` 不等于没有工具。** 它只移除**调用方工具**；中间件注入的工具是
   叠加的（``langchain/agents/factory.py``:
   ``available_tools = middleware_tools + regular_tools``）。本项目 backend 是
   ``LocalShellBackend``（实现 ``SandboxBackendProtocol``），所以每个子 Agent 仍然拿得到
   ``write_todos / ls / read_file / write_file / edit_file / glob / grep / execute``。
   去掉的是 10 个自定义取数工具。
2. **子 Agent 不继承父级的 ``middleware=`` 与 ``skills=``。** 只有 ``permissions`` /
   ``interrupt_on`` / ``state_schema`` 会传播。所以 ``_deepseek_text_middleware``
   和 ``skills=["skills"]`` 必须在每个子 Agent 上重写一遍。
3. **``subagent_type`` 是自由字符串，不是 enum。** 传错名字不会在 schema 层被拦，
   而是运行时返回一句错误串（并列出允许类型）。所以**主提示词里的派单表是唯一有效引导**。

## 为什么要有「降级」

``server.py`` 里 ``create_deep_agent`` 在 try/except 内，但 ``from subagents import
ALL_SUBAGENTS`` 在模块顶层。任何一个提示词 ``.md`` 缺失，顶层 import 就会抛
``FileNotFoundError``，整个服务起不来（连 /health 都没有）。所以这里统一捕获并按
"跳过该子 Agent + 记错误"处理——**降级点只此一处**，并在 /health 里暴露降级原因。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("jac_s800.subagents")

#: SubAgent 必填键。
REQUIRED_KEYS = ("name", "description", "system_prompt", "tools")

#: ``description`` 最小长度。太短主 Agent 判断不出何时该派发（这是实测最容易出问题的一项）。
DESC_MIN = 80

#: ``skills`` 里允许出现的技能源目录（相对 PROJECT_ROOT）。
_ALLOWED_SKILL_SOURCES = {"skills"}


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _validate(spec: dict[str, Any], seen: set[str]) -> list[str]:
    """返回该 spec 的问题列表（空列表 = 通过）。"""
    problems: list[str] = []
    name = spec.get("name") or "<unnamed>"

    for key in REQUIRED_KEYS:
        if key not in spec:
            problems.append(f"{name}: 缺少必填键 {key!r}")
    if "name" in spec:
        if not isinstance(spec["name"], str) or not spec["name"].strip():
            problems.append(f"{name}: name 必须是非空字符串")
        elif spec["name"] in seen:
            problems.append(f"{name}: name 重复（必须全局唯一）")
        else:
            seen.add(spec["name"])
    desc = spec.get("description")
    if isinstance(desc, str) and len(desc) < DESC_MIN:
        problems.append(f"{name}: description 只有 {len(desc)} 字符，至少 {DESC_MIN}"
                        "（主 Agent 只凭 description 决定是否派发）")
    prompt = spec.get("system_prompt")
    if isinstance(prompt, str) and not prompt.strip():
        problems.append(f"{name}: system_prompt 为空")
    if "tools" in spec and not isinstance(spec["tools"], (list, tuple)):
        problems.append(f"{name}: tools 必须是列表")
    skills = spec.get("skills")
    if skills is not None:
        if not isinstance(skills, (list, tuple)):
            problems.append(f"{name}: skills 必须是列表")
        else:
            root = _project_root()
            for src in skills:
                if src not in _ALLOWED_SKILL_SOURCES and not (root / str(src)).is_dir():
                    problems.append(f"{name}: skills 源 {src!r} 不存在（相对 PROJECT_ROOT）")
    mw = spec.get("middleware")
    if mw is not None and not isinstance(mw, (list, tuple)):
        problems.append(f"{name}: middleware 必须是列表")
    return problems


def _load_all() -> tuple[list[dict[str, Any]], list[str]]:
    """导入并校验全部子 Agent。返回 (通过的 specs, 全部问题)。"""
    specs: list[dict[str, Any]] = []
    problems: list[str] = []

    # 惰性导入：任一模块 import 失败都不该带走其它子 Agent。
    modules = (
        ("query_rewriter", "QUERY_REWRITER"),
        ("query_router", "QUERY_ROUTER"),
        ("report_builder", "REPORT_BUILDER"),
        ("general_purpose", "GENERAL_PURPOSE"),
        ("spc_analyst", "SPC_ANALYST"),
        ("rca_investigator", "RCA_INVESTIGATOR"),
        ("asset_supply_analyst", "ASSET_SUPPLY_ANALYST"),
        ("paint_diagnose", "PAINT_DIAGNOSE"),
        ("tightening_analyst", "TIGHTENING_ANALYST"),
        ("blockchain_analyst", "BLOCKCHAIN_ANALYST"),
        ("vision_analyst", "VISION_ANALYST"),
    )
    for mod_name, attr in modules:
        try:
            mod = __import__(f"subagents.{mod_name}", fromlist=[attr])
            specs.append(getattr(mod, attr))
        except Exception as exc:  # noqa: BLE001
            problems.append(f"subagents.{mod_name} 导入失败: {type(exc).__name__}: {exc}")
            logger.error("子 Agent 模块导入失败 | module=%s | %s", mod_name, exc)

    valid: list[dict[str, Any]] = []
    seen: set[str] = set()
    for spec in specs:
        issues = _validate(spec, seen)
        if issues:
            problems.extend(issues)
            logger.error("子 Agent 校验失败，已跳过 | %s", "; ".join(issues))
            continue
        valid.append(spec)
    return valid, problems


#: 通过校验的子 Agent（直接传给 create_deep_agent）。
ALL_SUBAGENTS, SUBAGENT_LOAD_ERRORS = _load_all()

#: 子 Agent 名字列表（用于 /health 与启动日志）。
SUBAGENT_NAMES = [s["name"] for s in ALL_SUBAGENTS]

# 进度文案的**唯一来源**是 ``prompts/tools.py:SUBAGENT_LABELS``（``routes/chat_routes.py``
# 从那里 import）。这里不再复制一份，避免两处漂移；``subagents/selftest.py`` 会断言
# ``set(SUBAGENT_LABELS) >= set(SUBAGENT_NAMES)``。

if SUBAGENT_LOAD_ERRORS:  # pragma: no cover - 启动期日志
    logger.warning("子 Agent 清单降级 | 通过=%d | 问题=%s",
                   len(ALL_SUBAGENTS), SUBAGENT_LOAD_ERRORS)

__all__ = [
    "ALL_SUBAGENTS",
    "REQUIRED_KEYS",
    "DESC_MIN",
    "SUBAGENT_LOAD_ERRORS",
    "SUBAGENT_NAMES",
]
