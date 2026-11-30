# -*- coding: utf-8 -*-
"""技能契约检查器：``python skills/_shared/check_skills.py [--strict]``

检查项（每一条都是过去真实踩过的坑）：

1. ``SKILL.md`` 必须存在且有 frontmatter；
2. frontmatter ``name`` == 目录名（SkillsMiddleware 按 name 匹配，不一致就调不到）；
3. ``description`` 长度 >= 40（主代理靠它决定是否调用技能）；
4. 声明了 ``entry`` 则文件必须存在；存在 ``scripts/*.py`` 却未声明 ``entry`` 视为
   "幽灵脚本"（技能文档说能跑、实际 agent 调不到）；
5. 文档/脚本里不得有 ``C:/Users/...``、``.workbuddy`` 残留（换机器即失效）；
6. 文档里出现的 ``Pack_/Module_/Factory_/...`` 表名必须真实存在于数据字典。

``--strict`` 额外要求数据字典必须存在（CI 用，避免字典缺失时"假通过"）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SHARED_DIR = Path(__file__).resolve().parent
SKILLS_DIR = SHARED_DIR.parent
PROJECT_ROOT = SKILLS_DIR.parent
sys.path.insert(0, str(SKILLS_DIR))

from _shared import (  # noqa: E402  （先插路径再导入，供直接执行时使用）
    FORBIDDEN_PATTERNS,
    all_skills,
    skill_directories,
)

TABLE_PATTERN = re.compile(
    r"\b((?:Pack|Module|Factory|SYS|LOG|Basic|Print)_[A-Za-z0-9_]+)(?![A-Za-z0-9_*])"
)
DICT_CANDIDATES = (
    "skills/fmg-mes-dict/assets/data_dict.json",
    "subagents/assets/data_dict.json",
)


def load_tables() -> set[str]:
    """从数据字典读真实表名（去掉 ``dbo.`` schema 前缀，技能文档里只写裸表名）。"""
    for relative in DICT_CANDIDATES:
        path = PROJECT_ROOT / relative
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            tables = data.get("tables", data)
        else:
            tables = data
        names: set[str] = set()
        for table in tables:
            if isinstance(table, dict):
                raw = table.get("table") or ""
            elif isinstance(table, str):
                raw = table
            else:
                continue
            raw = raw.split(".")[-1].strip()
            if raw:
                names.add(raw)
        if names:
            return names
    return set()


def _script_files(skill_dir: Path) -> list[Path]:
    scripts = skill_dir / "scripts"
    return sorted(scripts.glob("*.py")) if scripts.is_dir() else []


def _ghost_tables(body: str, tables: set[str]) -> tuple[list[str], list[str]]:
    """找出文档里引用了但不存在的表名。

    两类**合理**引用不算问题（但会作为警告输出，方便人工复核）：
    * 前缀参数（``er --prefix Pack_Test``）——它是前缀，本身不是表名；
    * 示例/用例里的虚构表（``CREATE TABLE [SYS_Xxx] (...)``、名字里带
      ``Placeholder``）。
    """
    errors: list[str] = []
    warnings: list[str] = []
    if not tables:
        return errors, warnings
    for line_no, line in enumerate(body.splitlines(), start=1):
        for ref in TABLE_PATTERN.findall(line):
            if ref in tables:
                continue
            if any(name.startswith(ref) for name in tables):
                warnings.append(f"第 {line_no} 行 `{ref}` 是表名前缀（非表名），已忽略")
                continue
            if "CREATE TABLE" in line.upper() or "PLACEHOLDER" in ref.upper():
                warnings.append(f"第 {line_no} 行 `{ref}` 为示例表名，已忽略")
                continue
            errors.append(f"第 {line_no} 行引用不存在的表 {ref}")
    return errors, warnings


def check(skill: dict[str, Any], tables: set[str]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    label = skill["directory"]
    skill_dir = Path(skill["path"])

    if not skill["body"]:
        return [f"{label}: 缺 SKILL.md"], warnings
    if not skill["meta"]:
        errors.append(f"{label}: SKILL.md 缺 frontmatter")
    if skill["name"] != label:
        errors.append(f"{label}: frontmatter name={skill['name']!r} 与目录名不一致")
    if len(skill["description"]) < 40:
        errors.append(f"{label}: description 过短（{len(skill['description'])}）")

    scripts = _script_files(skill_dir)
    if skill["entry"]:
        if not skill["has_script"]:
            errors.append(f"{label}: entry={skill['entry']!r} 文件不存在")
    elif scripts:
        errors.append(
            f"{label}: 有 {len(scripts)} 个脚本但未声明 entry，agent 无法直接执行"
        )

    for path in [skill_dir / "SKILL.md", *scripts]:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern, reason in FORBIDDEN_PATTERNS:
            if pattern.search(text):
                errors.append(f"{label}: {path.name} 含{reason}")

    ghost_errors, ghost_warnings = _ghost_tables(skill["body"], tables)
    errors.extend(f"{label}: {item}" for item in ghost_errors)
    warnings.extend(f"{label}: {item}" for item in ghost_warnings)

    if scripts:
        body = skill["body"]
        if "## 异常处置" not in body:
            errors.append(f"{label}: SKILL.md 缺「## 异常处置」章节（数据异常时无从下手）")
        elif "脚本失败怎么办" not in body:
            errors.append(f"{label}: 「## 异常处置」缺「脚本失败怎么办」（技术异常没交代）")
    return errors, warnings


def run(strict: bool = False) -> int:
    tables = load_tables()
    errors: list[str] = []
    warnings: list[str] = []
    if not tables:
        message = "未找到数据字典，跳过表名校验"
        if strict:
            errors.append(message)
        else:
            print(f"! {message}")

    execs = 0
    skills = all_skills()
    for skill in skills:
        skill_errors, skill_warnings = check(skill, tables)
        errors.extend(skill_errors)
        warnings.extend(skill_warnings)
        execs += 1 if skill["has_script"] else 0

    total = len(skill_directories())
    print(f"技能目录 {total} 个｜可执行 {execs} 个｜SOP-only {total - execs} 个")
    if not errors:
        if warnings:
            print(f"· 忽略 {len(warnings)} 条合理引用：")
            for item in warnings:
                print(f"  - {item}")
        print("✓ 技能契约检查通过")
        return 0
    print(f"✗ 发现 {len(errors)} 个问题：")
    for item in errors:
        print(f"  - {item}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="fmg-mes-* 技能契约检查")
    parser.add_argument("--strict", action="store_true", help="数据字典缺失也视为失败")
    args = parser.parse_args()
    return run(strict=args.strict)


if __name__ == "__main__":
    raise SystemExit(main())
