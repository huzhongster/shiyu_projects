# -*- coding: utf-8 -*-
"""技能契约：可移植路径、frontmatter、entry 声明、表名真实性。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from core import skill_bridge, paths

SHARED = paths.SKILL_SHARED_DIR
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))


def test_skills_are_discovered() -> None:
    skills = skill_bridge.discover_skills()
    assert len(skills) >= 20, [s.name for s in skills]
    assert len({s.name for s in skills}) == len(skills)


def test_executable_skills_declare_entry() -> None:
    executable = [s for s in skill_bridge.discover_skills() if s.has_script]
    assert executable, "应至少有一个可执行技能"
    for skill in executable:
        assert skill.entry, f"{skill.name} 有脚本但没声明 entry"
        assert skill.script_path and skill.script_path.is_file(), skill.entry


def test_sop_only_skills_have_no_entry() -> None:
    for skill in skill_bridge.discover_skills():
        if not skill.has_script:
            assert not skill.script_path, f"{skill.name} 声明了不存在的 entry {skill.entry}"


def test_no_windows_or_workbuddy_paths() -> None:
    """技能正文里残留 ``.workbuddy`` / ``C:/Users`` 会导致换机即挂。"""
    import check_skills

    patterns = check_skills.FORBIDDEN_PATTERNS
    offenders = []
    for skill in skill_bridge.discover_skills():
        files = [skill.skill_md]
        files.extend(skill.directory.rglob("*.py"))
        for file in files:
            text = file.read_text(encoding="utf-8", errors="replace")
            for pattern, reason in patterns:
                if pattern.search(text):
                    offenders.append(f"{skill.name}/{file.name}: {reason}")
    assert not offenders, offenders[:5]


def test_contract_checker_passes() -> None:
    import check_skills

    assert check_skills.run(strict=True) == 0


def test_skill_index_is_agent_friendly() -> None:
    index = skill_bridge.skill_index()
    assert isinstance(index, str) and index.strip()
    for skill in skill_bridge.discover_skills():
        assert f"`{skill.name}`" in index, skill.name


def test_get_skill_returns_none_for_unknown() -> None:
    assert skill_bridge.get_skill("fmg-mes-not-exists") is None


@pytest.mark.parametrize("name", ["fmg-mes-dict", "fmg-mes-sql-review"])
def test_skill_directories_are_inside_project(name: str) -> None:
    skill = skill_bridge.get_skill(name)
    assert skill is not None
    assert skill.directory.resolve().is_relative_to(paths.SKILL_BASE_DIR.resolve())
