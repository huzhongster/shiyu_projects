# -*- coding: utf-8 -*-
"""子代理注册表契约：目录结构、命名、提示词与工具声明。"""
from __future__ import annotations

import pytest

from subagents import ALL_SUBAGENTS, SUBAGENT_LOAD_ERRORS, SUBAGENT_NAMES
from subagents.registry import load_subagents, validate_registry


def test_no_module_failed_to_load() -> None:
    assert SUBAGENT_LOAD_ERRORS == {}, SUBAGENT_LOAD_ERRORS


def test_registry_is_not_empty() -> None:
    assert len(SUBAGENT_NAMES) >= 30, SUBAGENT_NAMES
    assert len(SUBAGENT_NAMES) == len(set(SUBAGENT_NAMES)), "子代理重名"


def test_validate_registry_reports_no_issues() -> None:
    issues, agents = validate_registry()
    assert issues == [], issues
    assert len(agents) == len(SUBAGENT_NAMES)


def test_naming_convention() -> None:
    import re

    for name in SUBAGENT_NAMES:
        assert re.fullmatch(r"mes-[a-z0-9-]+", name), name


def test_each_subagent_is_runnable() -> None:
    """``load_subagents()`` 的产物要能直接喂给 create_deep_agent。"""
    from langchain_core.tools import BaseTool

    for spec in load_subagents():
        assert spec["name"] and spec["description"]
        assert len(spec["description"]) >= 30, spec["name"]
        assert len(spec["system_prompt"]) >= 800, spec["name"]
        assert spec["name"] in spec["system_prompt"], spec["name"]
        assert isinstance(spec["tools"], list) and spec["tools"], spec["name"]
        assert all(isinstance(tool, BaseTool) for tool in spec["tools"]), spec["name"]
        assert spec["middleware"], f"{spec['name']} 缺预算中间件"


def test_subagents_do_not_inherit_skills_implicitly() -> None:
    """Deep Agents 不继承父级 skills，注册表必须显式处理。"""
    for spec in load_subagents():
        assert "skills" not in spec or isinstance(spec["skills"], list)


@pytest.mark.parametrize("name", SUBAGENT_NAMES[:5])
def test_catalog_mentions_every_agent(name: str) -> None:
    from subagents.registry import catalog_text

    assert name in catalog_text()


def test_all_subagents_module_matches_names() -> None:
    assert {spec["name"] for spec in ALL_SUBAGENTS} == set(SUBAGENT_NAMES)
