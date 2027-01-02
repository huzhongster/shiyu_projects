# -*- coding: utf-8 -*-
"""tests/test_skills_contract.py —— 技能与子 Agent 的「契约」回归（离线）。

这两类东西的失败模式都是**静默**的：``SKILL.md`` 写错一个字段，中间件只是
跳过不报错；子 Agent 的 ``description`` 太短，主 Agent 就永远不派单。所以这里
把「能通过校验」变成断言。

钉住的不变量：

* 技能总数 = 19（现有的 + ``jac-tightening-spc`` / ``jac-tightening-tool``），
  且全部 ``status=ok``、无 warning；
* 每个技能的 ``allowed-tools`` 都是真实存在的工具（``toolsnet_sql`` 必须真的注册了）；
* ``subagents/selftest.py`` 全绿（含拧紧域锚点、无幽灵工具、label 覆盖）；
* ``prompts/tools.py`` 的中英文文案键集完全一致，且覆盖全部工具与子 Agent；
* 两个拧紧技能都声明了 ``check`` 子命令且脚本真的能跑起来（不连库也能 --help）。
"""
from __future__ import annotations

import subprocess
import sys

import pytest

from core.paths import PROJECT_ROOT, ensure_skill_path

ensure_skill_path()

import check_skills  # noqa: E402

EXPECTED_SKILLS = 22
TIGHTENING_SKILLS = ("jac-tightening-spc", "jac-tightening-tool")
QUERY_SKILLS = ("jac-blockchain-query", "jac-vision-query", "jac-warning-ops")


# ============================================================
# SKILL.md 契约
# ============================================================
@pytest.fixture(scope="module")
def summary() -> dict:
    return check_skills.check_all()


def test_skill_count_and_status(summary: dict) -> None:
    assert summary["total"] == EXPECTED_SKILLS, (
        f"技能数变成 {summary['total']}；新增/删除技能时请同步 "
        f"tools/preflight.py 与本文件的 EXPECTED_SKILLS"
    )
    failed = [i["name"] for i in summary["items"] if i["status"] != "ok"]
    assert not failed, f"这些技能未通过契约校验：{failed}"


def test_new_skills_have_no_warnings(summary: dict) -> None:
    for item in summary["items"]:
        if item["name"] in TIGHTENING_SKILLS:
            assert not item["warnings"], f"{item['name']} 有警告：{item['warnings']}"


def test_allowed_tools_exist(summary: dict) -> None:
    known = check_skills.custom_tool_names()
    assert "toolsnet_sql" in known, "toolsnet_sql 没有注册到 CUSTOM_TOOLS"
    valid = known | check_skills.BUILTIN_TOOLS
    for item in summary["items"]:
        raw = (item.get("meta") or {}).get("allowed_tools")
        if not raw:
            continue
        bad = [t for t in raw.split() if t not in valid]
        assert not bad, f"{item['name']} 的 allowed-tools 有幽灵工具：{bad}"


def test_tightening_skills_declare_run_skill() -> None:
    """拧紧技能必须能调 ``run_skill``（子 Agent 靠它下钻）。"""
    for name in TIGHTENING_SKILLS:
        text = (PROJECT_ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        assert "allowed-tools:" in text
        assert "run_skill" in text
        assert (PROJECT_ROOT / "skills" / name / "scripts" / "main.py").is_file()


def test_query_skills_declare_run_skill_and_readonly() -> None:
    """区块链/视觉查询技能必须只声明 run_skill，且脚本含 check 子命令。"""
    for name in QUERY_SKILLS:
        skill_dir = PROJECT_ROOT / "skills" / name
        text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        assert "allowed-tools: run_skill" in text
        script = skill_dir / "scripts" / "main.py"
        assert script.is_file()
        body = script.read_text(encoding="utf-8")
        assert '"check"' in body
        assert "jac_archive" in body
        assert "INSERT " not in body.upper()
        assert "UPDATE " not in body.upper()
        assert "DELETE " not in body.upper()


# ============================================================
# 子 Agent 契约
# ============================================================
def test_subagent_selftest_green() -> None:
    from subagents import selftest  # noqa: PLC0415

    result = selftest.run()
    failures = [i for i in result["items"] if not i["ok"]]
    assert result["ok"] is True, f"子 Agent 自检失败：{failures}"
    assert result["failed"] == 0
    names = {i["name"] for i in result["items"]}
    assert any("tightening_analyst" in n for n in names), "自检没跑到 tightening_analyst"


def test_tightening_analyst_registered() -> None:
    from subagents import SUBAGENT_LOAD_ERRORS, SUBAGENT_NAMES  # noqa: PLC0415

    assert not SUBAGENT_LOAD_ERRORS, SUBAGENT_LOAD_ERRORS
    assert "tightening_analyst" in SUBAGENT_NAMES
    assert "blockchain_analyst" in SUBAGENT_NAMES
    assert "vision_analyst" in SUBAGENT_NAMES
    assert len(SUBAGENT_NAMES) == 11


# ============================================================
# 进度文案
# ============================================================
def test_label_key_parity_and_coverage() -> None:
    from prompts import tools as P  # noqa: PLC0415
    from subagents import SUBAGENT_NAMES  # noqa: PLC0415
    from tools.server_tools import CUSTOM_TOOLS  # noqa: PLC0415

    assert set(P.TOOL_LABELS) == set(P.TOOL_LABELS_EN), (
        "TOOL_LABELS 与 TOOL_LABELS_EN 键集必须一致（tests/test_locale.py 也会查）"
    )
    assert set(P.SUBAGENT_LABELS) >= set(SUBAGENT_NAMES), (
        f"缺少文案：{set(SUBAGENT_NAMES) - set(P.SUBAGENT_LABELS)}"
    )
    assert set(P.SUBAGENT_LABELS) == set(P.SUBAGENT_LABELS_EN)
    real_tools = {getattr(t, "name", "") for t in CUSTOM_TOOLS}
    assert real_tools <= set(P.TOOL_LABELS), (
        f"这些工具没有进度文案：{real_tools - set(P.TOOL_LABELS)}"
    )
    assert "toolsnet_sql" in P.TOOL_LABELS
    assert "tightening_analyst" in P.SUBAGENT_LABELS
    assert "blockchain_analyst" in P.SUBAGENT_LABELS
    assert "vision_analyst" in P.SUBAGENT_LABELS


# ============================================================
# 脚本可执行性（不连库）
# ============================================================
@pytest.mark.parametrize("skill", TIGHTENING_SKILLS + QUERY_SKILLS)
def test_script_help_exits_zero(skill: str) -> None:
    script = PROJECT_ROOT / "skills" / skill / "scripts" / "main.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--help"],
        capture_output=True, text=True, cwd=str(PROJECT_ROOT), timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "check" in proc.stdout
