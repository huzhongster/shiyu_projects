# -*- coding: utf-8 -*-
"""子代理动态注册表与一致性校验。"""
from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any

from subagents.core import dictionary

AGENTS_DIR = Path(__file__).resolve().parent / "agents"

# 子代理单轮工具调用预算：按工具数量动态给，最少 10 次。
# 固定 10 次会把「确认列 → 计数 → 导 CSV → Cpk → summarize → compare」这类
# 正常 7 步工作流逼到预算耗尽，模型于是拿半套证据下结论。
MIN_TOOL_BUDGET = 10
TOOL_BUDGET_PER_TOOL = 2

_TOOL_SECTION_RE = re.compile(r"(?ms)^##\s*工具白名单\s*\n.*?(?=^##\s|\Z)")


def tool_budget(tool_count: int) -> int:
    """按工具数计算单轮工具调用预算。"""
    return max(MIN_TOOL_BUDGET, TOOL_BUDGET_PER_TOOL * tool_count)


def render_tool_section(tools: list[Any], budget: int) -> str:
    """由工具的真实 description 生成「## 工具白名单」，杜绝人工拷贝漂移。"""
    lines = ["## 工具白名单", ""]
    for tool in tools:
        name = getattr(tool, "name", None) or getattr(tool, "__name__", "")
        desc = " ".join((getattr(tool, "description", "") or "").split())
        lines.append(f"- `{name}` — {desc or '（无说明）'}")
    lines += [
        "",
        f"> 本子代理单轮工具调用上限 **{budget}** 次，完全相同入参最多重复 2 次；"
        "预算耗尽时必须基于已有证据作答，不得编造未获取的数据。",
        "",
    ]
    return "\n".join(lines)


def sync_tool_section(prompt: str, tools: list[Any], budget: int) -> str:
    """把 prompt 里的「## 工具白名单」整段替换成实时生成版本。

    prompt.md 里的工具清单原本是 @tool docstring 的手工拷贝，改一句 docstring
    就必须同步改 prompt，否则注册表校验失败。改成加载时注入后，文档与代码
    只有一个来源。
    """
    section = render_tool_section(tools, budget)
    if _TOOL_SECTION_RE.search(prompt):
        return _TOOL_SECTION_RE.sub(lambda _match: section, prompt, count=1)
    return prompt.rstrip() + "\n\n" + section


def agent_directories() -> list[Path]:
    return sorted(
        path for path in AGENTS_DIR.iterdir()
        if path.is_dir() and (path / "agent.py").exists()
    )


def load_subagents() -> list[dict[str, Any]]:
    """导入全部 agent.py，返回可直接传给 create_deep_agent 的 SubAgent 字典列表。

    子代理**不会**继承主代理的 middleware / skills（deepagents 的设计），所以
    这里在注册表这一层统一补齐：

    * 每个子代理加一个 ``ToolBudgetMiddleware``，预算按工具数动态计算
      （``tool_budget``：最少 10 次，每个工具 2 次），既防死循环又不至于
      让正常的多步工作流提前触顶；
    * 用工具的真实 description 重建 prompt 的「## 工具白名单」段落
      （``sync_tool_section``），避免 docstring 与 prompt 双份维护；
    * 声明了 ``skills: True`` 的子代理自动获得主技能目录作为
      ``SkillsMiddleware`` 源（默认不开，避免 26 个 SKILL.md 挤占上下文）。
    """
    from core import paths
    from core.tool_guard import ToolBudgetMiddleware

    agents = []
    for directory in agent_directories():
        module = importlib.import_module(f"subagents.agents.{directory.name}.agent")
        agent = getattr(module, "AGENT", None)
        if not isinstance(agent, dict):
            raise TypeError(f"{directory.name} 未导出 AGENT 字典")
        agent = dict(agent)
        agent["tools"] = list(agent.get("tools") or [])
        budget = tool_budget(len(agent["tools"]))
        middleware = list(agent.get("middleware") or [])
        middleware.append(
            ToolBudgetMiddleware(
                max_calls=budget, max_repeats=2, max_output_chars=40_000
            )
        )
        agent["middleware"] = middleware
        agent["system_prompt"] = sync_tool_section(
            agent.get("system_prompt") or "", agent["tools"], budget
        )
        wants_skills = agent.pop("skills", None)
        if wants_skills is True:
            wants_skills = [str(paths.SKILL_BASE_DIR)]
        if wants_skills:
            agent["skills"] = list(wants_skills)
        agents.append(agent)
    return agents


def catalog_text(agents: list[dict[str, Any]] | None = None) -> str:
    agents = agents or load_subagents()
    lines = []
    for agent in sorted(agents, key=lambda a: a["name"]):
        lines.append(f"- `{agent['name']}`：{agent['description']}")
    return "\n".join(lines)


def validate_registry() -> tuple[list[str], list[dict[str, Any]]]:
    issues: list[str] = []
    agents = load_subagents()
    names: set[str] = set()
    table_names = set(dictionary.table_map())
    for directory in agent_directories():
        for filename in ("prompt.md", "agent.py", "tools.py", "__init__.py"):
            if not (directory / filename).exists():
                issues.append(f"{directory.name}: 缺 {filename}")
    for agent in agents:
        name = agent.get("name", "")
        if name in names:
            issues.append(f"重复代理名：{name}")
        names.add(name)
        if not re.fullmatch(r"mes-[a-z0-9-]+", name):
            issues.append(f"代理命名不规范：{name}")
        description = agent.get("description", "")
        if len(description) < 30:
            issues.append(f"{name}: description 过短")
        prompt = agent.get("system_prompt", "")
        if len(prompt) < 800:
            issues.append(f"{name}: prompt 过短（{len(prompt)}）")
        if name not in prompt:
            issues.append(f"{name}: prompt 未声明自身代理名")
        tools = agent.get("tools", [])
        if not tools:
            issues.append(f"{name}: 没有工具")
        tool_names = {getattr(t, "name", getattr(t, "__name__", "")) for t in tools}
        for tool in tools:
            tool_name = getattr(tool, "name", getattr(tool, "__name__", ""))
            if not getattr(tool, "description", None) and not (tool.__doc__ or "").strip():
                issues.append(f"{name}: 工具 {tool_name} 缺说明")
        # 反向校验：prompt 里反引号提到的工具名，如果确实是注册表里的工具，
        # 就必须属于本子代理的白名单（防止 prompt 承诺了没给的工具）。
        # 正向校验（每个工具都在 prompt 里）由 sync_tool_section 保证，无需再查。
        # 注意：自动生成的「## 工具白名单」段落里，工具 description 会互相引用
        # 其它工具名（例如 OEE 工具说明里提到 downtime_pareto），这是文档引用，
        # 不是本代理承诺可调用，必须排除后再扫描。
        from subagents.tools import TOOL_REGISTRY

        authored = _TOOL_SECTION_RE.sub("", prompt)
        mentioned = set(re.findall(r"`([a-z][a-z0-9_]*)`", authored))
        for token in sorted((mentioned & set(TOOL_REGISTRY)) - tool_names):
            issues.append(f"{name}: prompt 提到不属于自己的工具 {token}")
        # 提示词中反引号或正文里的真实表名必须存在。
        refs = set(re.findall(
            r"\b((?:Pack|Module|Factory|SYS|LOG|Basic|Print|mes)_[A-Za-z0-9_]+)(?![A-Za-z0-9_*])",
            prompt,
        ))
        for ref in sorted(refs - table_names):
            issues.append(f"{name}: prompt 引用不存在的表 {ref}")
        if len(tool_names) != len(tools):
            issues.append(f"{name}: 工具名重复")
    return issues, agents
