# -*- coding: utf-8 -*-
"""可执行技能的真实跑通（子进程 + 产物落地）。"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from core import skill_bridge

# 技能名 → (argv, stdin_text, 期望关键字)
CASES: dict[str, tuple[list[str], str, str]] = {
    # --- 既有技能 ---
    "fmg-mes-dict": (["stats"], "", "表"),
    "fmg-mes-scaffold": (["Pack_TestEOL", "--part", "entity"], "", "class"),
    "fmg-mes-sql-review": ([], "SELECT * FROM Pack_TestEOL WHERE IsDeleted = 0", "SELECT"),
    "fmg-mes-dashboard": (["--domain", "quality"], "", "已生成"),
    # --- 新增脚本（无 CSV / 无 DB 也能跑通）---
    "fmg-mes-barcode-rule": (["rules"], "", "43"),
    "fmg-mes-data-audit": (["sql"], "", "SELECT"),
    "fmg-mes-ddl-impact": (["sql", "--table", "Pack_TestEOL"], "", "SELECT"),
    "fmg-mes-equipment": (["sql"], "", "SELECT"),
    "fmg-mes-gluing": (["sql"], "", "SELECT"),
    "fmg-mes-integration": (["enum"], "", "E1001"),
    "fmg-mes-lifecycle": (["sql"], "", "SELECT"),
    "fmg-mes-material-bind": (["sql"], "", "SELECT"),
    "fmg-mes-module-cell": (["sql"], "", "SELECT"),
    "fmg-mes-ng-rootcause": (["sql"], "", "SELECT"),
    "fmg-mes-ocv-recipe": (["sql"], "", "SELECT"),
    "fmg-mes-oee": (["sql"], "", "SELECT"),
    "fmg-mes-onboarding": (["map"], "", "mermaid"),
    "fmg-mes-permission": (["sql"], "", "SELECT"),
    "fmg-mes-print-label": (["chain"], "", "打印链路"),
    "fmg-mes-route-config": (["sql"], "", "SELECT"),
    "fmg-mes-spc-cpk": (["sql"], "", "SELECT"),
    "fmg-mes-test-quality": (["schema"], "", "字段"),
    "fmg-mes-tightening": (["sql"], "", "SELECT"),
    "fmg-mes-trace": (["sql"], "", "SELECT"),
    "fmg-mes-welding": (["sql"], "", "SELECT"),
    "fmg-mes-workorder-bom": (["fields"], "", "字段"),
}

#: 早期脚本自带 usage，没有统一的「## 子命令」总览。
LEGACY_CLI_SKILLS = {
    "fmg-mes-dict",
    "fmg-mes-scaffold",
    "fmg-mes-sql-review",
    "fmg-mes-dashboard",
}


def _run(name: str, argv: list[str], stdin_text: str, out_dir: Path) -> dict:
    resolved = [part.replace("{out}", str(out_dir)) for part in argv]
    if name == "fmg-mes-dashboard":
        resolved += ["-o", str(out_dir / "dashboard_quality.html")]
    return skill_bridge.run_skill(name, resolved, timeout_s=120, stdin_text=stdin_text)


@pytest.mark.parametrize("name", sorted(CASES))
def test_executable_skills_succeed(name: str) -> None:
    argv, stdin_text, expect = CASES[name]
    with tempfile.TemporaryDirectory() as tmp:
        result = _run(name, argv, stdin_text, Path(tmp))
        assert result["ok"] is True, result
        assert result["kind"] == "ok", result
        assert result["duration_ms"] >= 0
        assert expect in result["stdout"], result["stdout"][:400]


@pytest.mark.parametrize("name", sorted(CASES))
def test_skills_leave_no_files_in_project_root(name: str, project_root: Path) -> None:
    argv, stdin_text, _ = CASES[name]
    before = {p.name for p in project_root.iterdir()}
    with tempfile.TemporaryDirectory() as tmp:
        assert _run(name, argv, stdin_text, Path(tmp))["ok"] is True
    after = {p.name for p in project_root.iterdir()}
    assert after == before, f"技能在项目根目录留下垃圾：{sorted(after - before)}"


@pytest.mark.parametrize(
    "name", sorted(set(CASES) - {"fmg-mes-dict", "fmg-mes-scaffold"})
)
def test_every_skill_prints_overview_without_args(name: str) -> None:
    """``selftest`` 契约：空参数必须成功并且有输出。

    新增脚本统一输出「## 子命令」清单；早期脚本（sql-review/dashboard）有自己的
    usage，只要求非空输出。``dict`` / ``scaffold`` 是强制带参的生成器，不在其列
    （它们的冒烟参数见 ``CASES``）。
    """
    result = skill_bridge.run_skill(name, [], timeout_s=120)
    assert result["ok"] is True, result
    stdout = result["stdout"]
    assert stdout.strip(), result
    if name not in LEGACY_CLI_SKILLS:
        assert "子命令" in stdout, stdout[:400]


def test_unknown_skill_is_reported_not_raised() -> None:
    result = skill_bridge.run_skill("fmg-mes-not-exists")
    assert result["ok"] is False
    assert result["kind"] == "unknown_skill"


def _make_sop_only_skill(root: Path) -> Path:
    directory = root / "demo-sop-skill"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        "---\nname: demo-sop-skill\n"
        "description: 纯文档技能占位，用于验证无脚本分支\n"
        "---\n\n"
        "# 纯 SOP 技能\n\n"
        "## 步骤\n\n1. 先查字典\n2. 再写 SQL\n3. 最后核对口径\n\n"
        + "正文内容。" * 150
        + "\n",
        encoding="utf-8",
    )
    return directory


@pytest.fixture
def temp_skill_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """把技能目录指向临时目录，并**整体替换**模块缓存。

    直接改 ``_CACHE["key"]`` 看似够用，但退出时 monkeypatch 会把 key 还原成旧值，
    而 ``skills`` 里已经是临时目录的内容 —— 后续用例就再也看不到真实技能。
    """
    monkeypatch.setattr(skill_bridge.paths, "SKILL_BASE_DIR", tmp_path)
    monkeypatch.setattr(skill_bridge, "_CACHE", {"key": None, "skills": []})
    _make_sop_only_skill(tmp_path)
    return tmp_path


def test_sop_only_skill_is_reported(temp_skill_root: Path) -> None:
    """没有脚本、也没有 ``entry`` 的技能 → ``guidance_only``。"""
    result = skill_bridge.run_skill("demo-sop-skill", [])
    assert result["ok"] is False
    assert result["kind"] == "guidance_only", result


def test_missing_entry_is_reported(temp_skill_root: Path) -> None:
    """声明了 ``entry`` 但文件不存在 → ``no_script``（幽灵脚本）。"""
    directory = temp_skill_root / "demo-sop-skill"
    (directory / "SKILL.md").write_text(
        "---\nname: ghost-skill\ndescription: 声明的入口不存在\n"
        "entry: scripts/ghost.py\n---\n\n# 幽灵技能\n",
        encoding="utf-8",
    )
    result = skill_bridge.run_skill("ghost-skill", [])
    assert result["ok"] is False
    assert result["kind"] == "no_script", result


def test_sop_only_skill_delivers_its_guidance(temp_skill_root: Path) -> None:
    """纯文档技能必须把 SKILL.md 正文下发，否则技能对模型等于不存在。"""
    result = skill_bridge.run_skill("demo-sop-skill", [])
    guidance = result.get("guidance") or ""
    assert len(guidance) > 500, result
    assert "##" in guidance
    assert not guidance.startswith("---"), "frontmatter 应被剥离"

    from subagents.tools.skill_tools import run_mes_skill

    text = run_mes_skill.invoke({"skill": "demo-sop-skill"})
    assert isinstance(text, str)
    assert "SOP" in text
    assert len(text) > 500
    assert "技能执行失败" not in text


def test_timeout_is_contained() -> None:
    """超时必须收敛成信封，不能把服务卡死。"""
    result = skill_bridge.run_skill("fmg-mes-dict", ["stats"], timeout_s=0.001)
    assert result["ok"] is False
    assert result["kind"] in {"timeout", "exec_error", "skill_failed"}, result


def test_skill_envelope_shape() -> None:
    result = skill_bridge.run_skill("fmg-mes-dict", ["stats"], timeout_s=120)
    assert {"ok", "kind", "duration_ms", "stdout", "stderr", "message"} <= set(result)
