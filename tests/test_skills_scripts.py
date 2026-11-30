# -*- coding: utf-8 -*-
"""技能脚本的结构契约（不依赖具体技能内容，纯静态检查）。

与 ``skills/_shared/check_skills.py`` 互补：那边面向作者给建议，这里是 pytest
里必须通过的硬性规则。

* 每个技能目录都要有 ``SKILL.md``；
* 有 ``scripts/*.py`` 就必须在 frontmatter 里声明 ``entry``（否则是「幽灵脚本」）；
* ``entry`` 必须指向真实存在的文件，且在技能目录内部（不能越界）；
* 所有脚本都要能 ``py_compile``；
* 脚本只能是纯标准库 —— 不允许 ``import pymssql/pyodbc/requests`` 这类第三方包。
"""
from __future__ import annotations

import ast
import importlib.util
import py_compile
import subprocess
import sys
from pathlib import Path

import pytest

from core import paths, skill_bridge

SKILLS = skill_bridge.discover_skills()

#: 异常处置只允许这三档，脚本与文档必须一致。
SEVERITIES = {"阻断", "重要", "提示"}

#: 脚本里绝对不许出现的第三方依赖（生产环境未安装，一 import 就炸）。
FORBIDDEN_IMPORTS = {
    "pymssql",
    "pyodbc",
    "sqlalchemy",
    "pandas",
    "numpy",
    "requests",
    "openpyxl",
    "yaml",
}


def test_skills_are_discovered() -> None:
    assert SKILLS, "没有发现任何技能，检查 skills/ 目录"
    names = {skill.name for skill in SKILLS}
    assert "fmg-mes-dict" in names


@pytest.mark.parametrize("skill", SKILLS, ids=lambda s: s.name)
def test_skill_declares_entry(skill: skill_bridge.Skill) -> None:
    """有脚本就必须声明 ``entry``；没脚本就什么都别声明。"""
    scripts_dir = skill.directory / "scripts"
    script_files = (
        sorted(p for p in scripts_dir.glob("*.py") if not p.name.startswith("_"))
        if scripts_dir.is_dir()
        else []
    )
    if str(skill.meta.get("entry") or "").strip():
        assert skill.entry, f"{skill.name}: entry 未解析出来"
        assert skill.has_script, f"{skill.name}: entry={skill.entry} 指向的文件不存在"
        resolved = (skill.directory / skill.entry).resolve()
        assert resolved.is_relative_to(skill.directory.resolve()), (
            f"{skill.name}: entry 越出技能目录"
        )
    elif script_files:
        pytest.fail(
            f"{skill.name}: scripts/ 下有 {[p.name for p in script_files]} 但没声明 entry"
        )


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_script_compiles(skill: skill_bridge.Skill, tmp_path: Path) -> None:
    script = skill.script_path
    assert script is not None
    py_compile.compile(str(script), doraise=True, cfile=str(tmp_path / f"{skill.name}.pyc"))


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_script_is_stdlib_only(skill: skill_bridge.Skill) -> None:
    script = skill.script_path
    assert script is not None
    tree = ast.parse(script.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
    bad = sorted(imported & FORBIDDEN_IMPORTS)
    assert not bad, f"{skill.name}: 脚本禁止 import 第三方包 {bad}"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_script_has_main_guard(skill: skill_bridge.Skill) -> None:
    script = skill.script_path
    assert script is not None
    text = script.read_text(encoding="utf-8")
    guarded = ("__name__" in text) and ("__main__" in text)
    assert guarded, f"{skill.name}: 缺少 __main__ 保护"


def test_skill_base_dir_is_under_project_root() -> None:
    base = Path(paths.SKILL_BASE_DIR).resolve()
    assert base.is_relative_to(Path(paths.PROJECT_ROOT).resolve())
    assert base.name == "skills"


# ---------------------------------------------------------------- 异常处置（triage）


def _incidents(skill: skill_bridge.Skill) -> list[tuple[str, ...]]:
    """把技能脚本当模块加载，取出 ``INCIDENTS``（脚本有 __main__ 保护，不会执行）。"""
    script = skill.script_path
    assert script is not None
    spec = importlib.util.spec_from_file_location(
        f"_probe_{skill.name.replace('-', '_')}", script
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    incidents = getattr(module, "INCIDENTS", None)
    assert incidents, f"{skill.name}: 脚本没有 INCIDENTS，无法给出异常处置建议"
    return [tuple(row) for row in incidents]


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_skill_md_starts_with_frontmatter(skill: skill_bridge.Skill) -> None:
    """第 1 行必须是 ``---``，否则 frontmatter 解析失败、entry / name 全部丢失。"""
    first = (skill.directory / "SKILL.md").read_text(encoding="utf-8").splitlines()[0]
    assert first.strip() == "---", f"{skill.name}: SKILL.md 第 1 行应为 ---，实际是 {first!r}"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_skill_md_has_triage_section(skill: skill_bridge.Skill) -> None:
    body = (skill.directory / "SKILL.md").read_text(encoding="utf-8")
    assert "## 异常处置" in body, f"{skill.name}: SKILL.md 缺少「## 异常处置」章节"
    assert "脚本失败怎么办" in body, f"{skill.name}: 缺少「脚本失败怎么办」小节"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_failure_guide_covers_environment_and_mock(skill: skill_bridge.Skill) -> None:
    """缺驱动 / 连到 mock 库这两条必须同时出现在脚本输出和 SKILL.md 里。

    历史上智能体遇到这两种情况会自己编一句「数据库不可用，无法计算」，
    既不查根因也不区分「取数失败」与「数据是假的」，所以固化成契约。
    """
    script = skill.script_path
    assert script is not None
    proc = subprocess.run(
        [sys.executable, str(script), "triage"],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, f"{skill.name}: triage 退出码 {proc.returncode}"
    body = (skill.directory / "SKILL.md").read_text(encoding="utf-8")
    for needle in ("pyodbc/pymssql 均不可用", "MOCK-CODE-*"):
        assert needle in proc.stdout, f"{skill.name}: triage 失败表缺少「{needle}」"
        assert needle in body, f"{skill.name}: SKILL.md 失败表缺少「{needle}」"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_incidents_are_well_formed(skill: skill_bridge.Skill) -> None:
    incidents = _incidents(skill)
    assert len(incidents) >= 3, f"{skill.name}: 异常条目少于 3 条"
    for row in incidents:
        assert len(row) == 6, f"{skill.name}: 异常条目应为 6 项，收到 {row!r}"
        assert row[2] in SEVERITIES, f"{skill.name}: 严重度 {row[2]!r} 不在三级内"
        assert all(str(c).strip() for c in row), f"{skill.name}: 异常条目有空字段 {row!r}"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_incidents_are_documented(skill: skill_bridge.Skill) -> None:
    """脚本里的异常必须能在 SKILL.md 里找到，避免文档与可执行版本漂移。"""
    body = (skill.directory / "SKILL.md").read_text(encoding="utf-8")
    missing = [row[0] for row in _incidents(skill) if row[0] not in body]
    assert not missing, f"{skill.name}: 以下异常没有写进 SKILL.md：{missing}"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_triage_subcommand_runs(skill: skill_bridge.Skill) -> None:
    script = skill.script_path
    assert script is not None
    proc = subprocess.run(
        [sys.executable, str(script), "triage"],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, f"{skill.name}: triage 退出码 {proc.returncode}\n{proc.stderr}"
    out = proc.stdout
    assert "三级判定" in out, f"{skill.name}: triage 缺少「三级判定」表"
    assert "脚本失败怎么办" in out, f"{skill.name}: triage 缺少技术异常小节"
    assert any(sev in out for sev in SEVERITIES), f"{skill.name}: triage 未出现严重度"


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.has_script], ids=lambda s: s.name)
def test_triage_issue_filter(skill: skill_bridge.Skill) -> None:
    """``--issue`` 只保留命中条目，其余条目不应出现在清单里。"""
    script = skill.script_path
    assert script is not None
    incidents = _incidents(skill)
    target = incidents[0][0]
    proc = subprocess.run(
        [sys.executable, str(script), "triage", "--issue", target],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0
    assert target in proc.stdout
    others = [row[0] for row in incidents[1:] if row[0] not in target]
    leaked = [o for o in others if o in proc.stdout]
    assert not leaked, f"{skill.name}: --issue 过滤失效，仍输出 {leaked}"

