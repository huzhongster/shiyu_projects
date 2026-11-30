# -*- coding: utf-8 -*-
"""全量扫描回归：所有技能与子代理都必须通过静态审计。

对应脚本 ``tools/audit_skills_subagents.py``（可单独跑，出 JSON 报告）。
这里只做**静态**审计（不执行技能脚本，执行层由 ``test_skill_execution.py``
覆盖），保证 CI 里几十毫秒就能发现"新增了一个缺 prompt 的子代理"这类问题。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_audit() -> Any:
    spec = importlib.util.spec_from_file_location(
        "audit_skills_subagents", PROJECT_ROOT / "tools" / "audit_skills_subagents.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def audit_result() -> dict[str, Any]:
    module = _load_audit()
    return module.run(execute=False)


def test_all_skills_pass_static_audit(audit_result: dict[str, Any]) -> None:
    failed = audit_result["summary"]["skills_failed"]
    detail = {
        row["name"]: row["issues"]
        for row in audit_result["skills"]
        if not row["ok"]
    }
    assert not failed, detail
    assert audit_result["summary"]["skills_total"] >= 26


def test_all_subagents_pass_static_audit(audit_result: dict[str, Any]) -> None:
    failed = audit_result["summary"]["agents_failed"]
    detail = {
        row["name"]: row["issues"] for row in audit_result["agents"] if row["issues"]
    }
    assert not failed, detail
    assert not audit_result["agents_global_issues"], audit_result["agents_global_issues"]
    assert audit_result["summary"]["agents_total"] >= 36


def test_agent_skills_references_are_real(audit_result: dict[str, Any]) -> None:
    coverage = audit_result["coverage"]
    assert not coverage["agent_refs_unknown_skill"], coverage["agent_refs_unknown_skill"]


def test_every_agent_tool_is_registered(audit_result: dict[str, Any]) -> None:
    missing = {
        row["name"]: row["missing_tools"]
        for row in audit_result["agents"]
        if row["missing_tools"]
    }
    assert not missing, missing
