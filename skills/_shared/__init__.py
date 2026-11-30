# -*- coding: utf-8 -*-
"""``fmg-mes-*`` 技能族的共享工具（被技能脚本与 pytest 共用）。

这里只放**纯标准库**代码：技能脚本经常在子进程、任意 cwd 下运行，不能依赖
项目里其它包是否可导入。

约定（``check_skills.py`` 会把它们当契约校验）：

* 每个技能是一个目录 ``skills/<skill-name>/``，目录名 == frontmatter 的 ``name``；
* ``SKILL.md`` 必须有 YAML frontmatter，至少含 ``name`` / ``description``；
* 若技能可执行，frontmatter 里写 ``entry: scripts/xxx.py``，且文件必须存在；
* 文档里不得出现 Windows 绝对路径（``C:/Users/...``）或 ``.workbuddy`` 残留。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

SKILLS_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SKILLS_DIR.parent

#: 技能可执行时的入口约定
ENTRY_KEY = "entry"
#: 禁止出现在技能文档/脚本里的残留
FORBIDDEN_PATTERNS = (
    (re.compile(r"[A-Za-z]:[\\/]Users[\\/]"), "Windows 用户绝对路径"),
    (re.compile(r"\.workbuddy"), "WorkBuddy 残留路径"),
)


def skill_directories() -> list[Path]:
    """返回所有技能目录（跳过 ``_`` 开头的共享/内部目录）。"""
    return sorted(
        path
        for path in SKILLS_DIR.iterdir()
        if path.is_dir() and not path.name.startswith("_")
    )


def parse_frontmatter(text: str) -> dict[str, str]:
    """解析 ``---`` 包裹的简易 YAML frontmatter（只支持 ``key: value``）。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    data: dict[str, str] = {}
    current: str | None = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if not line.strip():
            continue
        if line[:1].isspace() and current:
            data[current] = f"{data[current]} {line.strip()}".strip()
            continue
        key, _, value = line.partition(":")
        current = key.strip()
        data[current] = value.strip()
    return data


def read_skill(skill_dir: Path) -> dict[str, Any]:
    """读取单个技能的元信息，供检查器与测试使用。"""
    md = skill_dir / "SKILL.md"
    text = md.read_text(encoding="utf-8") if md.exists() else ""
    meta = parse_frontmatter(text)
    entry = meta.get(ENTRY_KEY, "")
    entry_path = (skill_dir / entry) if entry else None
    return {
        "name": meta.get("name", ""),
        "directory": skill_dir.name,
        "path": str(skill_dir),
        "description": meta.get("description", ""),
        "entry": entry,
        "entry_path": str(entry_path) if entry_path else "",
        "has_script": bool(entry_path and entry_path.exists()),
        "body": text,
        "meta": meta,
    }


def all_skills() -> list[dict[str, Any]]:
    return [read_skill(path) for path in skill_directories()]


__all__ = [
    "SKILLS_DIR",
    "PROJECT_ROOT",
    "ENTRY_KEY",
    "FORBIDDEN_PATTERNS",
    "skill_directories",
    "parse_frontmatter",
    "read_skill",
    "all_skills",
]
