# -*- coding: utf-8 -*-
"""子代理自检：``python -m subagents.selftest [--db] [--skills]``

检查顺序（由浅入深，每层失败都能定位到具体环节）：

1. **字典一致性**：两份 ``data_dict.json`` 同源、表数/字段数对得上；
2. **注册表**：全部子代理目录结构、命名、prompt、工具引用、表名引用全部合规；
3. **提示词引用**：``orchestrator_prompt.md`` 点名的子代理 / 技能 / 表都真实存在；
4. **工具注册表**：``tools/__init__.py`` 里的工具名唯一、可序列化；
4. **技能桥**：可执行技能能跑通（``--skills``，较慢）；
5. **数据库**：只读账号连通、能读 153 张表（``--db``，需要容器在跑）；
6. **代理装配**：``build_agent`` 用假模型能编译成图（无需 LLM key）。

任意一层失败即返回非 0 退出码，可直接当作 CI 的 smoke 步骤。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DICT_CANDIDATES = (
    "skills/fmg-mes-dict/assets/data_dict.json",
    "subagents/assets/data_dict.json",
)

OK = "✓"
FAIL = "✗"
SKIP = "-"


def step_dictionary() -> list[str]:
    """两份字典必须字节一致（单源生成，杜绝手工改一份）。"""
    problems: list[str] = []
    payloads = {}
    for relative in DICT_CANDIDATES:
        path = PROJECT_ROOT / relative
        if not path.exists():
            problems.append(f"{relative} 不存在")
            continue
        payloads[relative] = path.read_bytes()
    if len(payloads) < 2:
        return problems
    first, second = payloads.values()
    if first != second:
        problems.append("两份 data_dict.json 内容不一致，请运行 tools/build_data_dict_from_db.py")
        return problems
    data = json.loads(first)
    tables = len(data)
    columns = sum(len(item.get("columns", [])) for item in data)
    print(f"  {OK} 字典一致：{tables} 表 / {columns} 字段")
    if tables != 153:
        problems.append(f"表数应为 153，实际 {tables}")
    if columns != 2862:
        problems.append(f"字段数应为 2862，实际 {columns}")
    return problems


def step_registry() -> list[str]:
    from subagents.registry import validate_registry

    issues, agents = validate_registry()
    if issues:
        return [f"注册表 {issue}" for issue in issues]
    print(f"  {OK} 注册表：{len(agents)} 个子代理，0 个问题")
    return []


def step_prompt_refs() -> list[str]:
    """主提示词里点名的子代理与技能必须真实存在。

    历史事故：提示词把 ``mes-ng-rootcause-analyst`` 写成 ``mes-ng-rootcause``，
    注册表却完全合规，于是主代理照提示词派单必然失败。技能名同样漂移过。
    """
    import re

    from subagents.registry import load_subagents

    prompt_path = Path(__file__).resolve().parent / "orchestrator_prompt.md"
    if not prompt_path.exists():
        return ["orchestrator_prompt.md 不存在"]
    text = prompt_path.read_text(encoding="utf-8")

    agent_names = {agent["name"] for agent in load_subagents()}
    skill_names = {
        path.name for path in (PROJECT_ROOT / "skills").iterdir()
        if path.is_dir() and path.name.startswith("fmg-mes-")
    }
    problems: list[str] = []
    referenced_agents = set(re.findall(r"`(mes-[a-z0-9-]+)`", text))
    for name in sorted(referenced_agents - agent_names):
        problems.append(f"提示词引用了不存在的子代理 {name}")
    referenced_skills = set(re.findall(r"`(fmg-mes-[a-z0-9-]+)`", text))
    for name in sorted(referenced_skills - skill_names):
        problems.append(f"提示词引用了不存在的技能 {name}")
    referenced_tables = set(re.findall(
        r"\b((?:Pack|Module|Factory|SYS|LOG|Basic|Print)_[A-Za-z0-9_]+)(?![A-Za-z0-9_*])",
        text,
    ))
    from subagents.core import dictionary

    unknown_tables = sorted(referenced_tables - set(dictionary.table_map()))
    for name in unknown_tables:
        problems.append(f"提示词引用了不存在的表 {name}")
    if not problems:
        print(
            f"  {OK} 提示词引用：{len(referenced_agents)} 个子代理 / "
            f"{len(referenced_skills)} 个技能全部存在"
        )
    return problems


def step_tools() -> list[str]:
    from subagents.tools import TOOL_REGISTRY

    names = list(TOOL_REGISTRY)
    problems: list[str] = []
    if len(names) != len(set(names)):
        problems.append("工具名重复")
    if len(names) < 40:
        problems.append(f"工具数异常偏少：{len(names)}")
    missing = [n for n in names if not TOOL_REGISTRY[n].description]
    if missing:
        problems.append(f"这些工具缺 description：{missing}")
    print(f"  {OK} 工具：{len(names)} 个，全部有描述")
    return problems


def step_skills() -> list[str]:
    sys.path.insert(0, str(PROJECT_ROOT / "skills" / "_shared"))
    try:
        import selftest as skill_selftest  # type: ignore  # noqa: A004
    except Exception as exc:  # noqa: BLE001
        return [f"无法导入技能自检：{exc}"]
    code = skill_selftest.selftest()
    return [] if code == 0 else ["技能自检失败（见上方输出）"]


def step_db() -> list[str]:
    try:
        from subagents.core import config
        from subagents.core.sql_guard import run_readonly_sql
    except Exception as exc:  # noqa: BLE001
        return [f"无法导入 SQL 模块：{exc}"]
    if not config.has_db():
        return ["未配置数据库口令，跳过（config/db_config.json 或 MES_DB_PASSWORD）"]
    outcome = run_readonly_sql(
        "SELECT (SELECT COUNT(*) FROM sys.tables) AS tables, "
        "(SELECT COUNT(*) FROM sys.columns) AS columns"
    )
    text = outcome if isinstance(outcome, str) else str(outcome)
    if "tables" not in text:
        return [f"数据库查询失败：{text[:300]}"]
    print(f"  {OK} 数据库只读访问正常（{text.splitlines()[-1][:80]}）")
    return []


def step_agent() -> list[str]:
    try:
        from tests.support.fake_llm import scripted
        from core.agent_factory import build_agent
    except Exception as exc:  # noqa: BLE001
        return [f"无法导入装配模块：{exc}"]
    try:
        agent = build_agent(llm=scripted("自检"))
    except Exception as exc:  # noqa: BLE001
        return [f"代理装配失败：{type(exc).__name__}: {exc}"]
    nodes = sorted(agent.get_graph().nodes)
    print(f"  {OK} 代理图：{len(nodes)} 个节点 {nodes}")
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="子代理 / 技能 SOP 自检")
    parser.add_argument("--db", action="store_true", help="顺带检查只读数据库连通")
    parser.add_argument("--skills", action="store_true", help="顺带跑可执行技能")
    parser.add_argument("--no-agent", action="store_true", help="跳过代理装配检查")
    args = parser.parse_args()

    steps = [("字典一致性", step_dictionary), ("子代理注册表", step_registry),
             ("提示词引用", step_prompt_refs), ("工具注册表", step_tools)]
    if args.skills:
        steps.append(("技能执行", step_skills))
    if args.db:
        steps.append(("数据库只读", step_db))
    if not args.no_agent:
        steps.append(("代理装配", step_agent))

    failures: list[str] = []
    for title, fn in steps:
        print(f"[{title}]")
        try:
            problems = fn()
        except Exception as exc:  # noqa: BLE001
            problems = [f"未捕获异常 {type(exc).__name__}: {exc}"]
        failures.extend(f"{title}: {item}" for item in problems)
        if not problems:
            continue
    print()
    if failures:
        print(f"{FAIL} 自检未通过（{len(failures)} 项）")
        for item in failures:
            print(f"  - {item}")
        return 1
    print(f"{OK} 自检全部通过（{len(steps)} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
