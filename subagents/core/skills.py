# -*- coding: utf-8 -*-
"""技能桥接层：让子代理/主代理能调用 ``skills/`` 下的可执行技能。

真正的实现在仓库根的 ``core/skill_bridge.py``（纯标准库）。这里只做**延迟
导入 + 回退路径补齐**，这样 ``subagents`` 包单独被导入（例如 pytest 直接跑
``subagents/tests``）时也不会因为 ``core`` 不在 ``sys.path`` 而失败。
"""
from __future__ import annotations

import sys
from typing import Any

from . import config


def _bridge() -> Any:
    try:
        from core import skill_bridge  # type: ignore

        return skill_bridge
    except ImportError:
        root = str(config.PROJECT_ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        from core import skill_bridge  # type: ignore

        return skill_bridge


def list_skills_text() -> str:
    bridge = _bridge()
    skills = bridge.discover_skills()
    if not skills:
        return "未发现任何技能。"
    lines = ["| 技能 | 可执行 | 说明 |", "|---|---|---|"]
    for skill in skills:
        lines.append(
            f"| `{skill.name}` | {'是' if skill.has_script else '否（纯 SOP）'} | "
            f"{skill.description[:120]} |"
        )
    return "\n".join(lines)


def run_skill_envelope(
    skill: str,
    args: list[str] | None = None,
    timeout_s: int = 60,
    stdin_text: str | None = None,
) -> dict[str, Any]:
    return _bridge().run_skill(skill, args, timeout_s=timeout_s, stdin_text=stdin_text)


def skill_catalog_text() -> str:
    return _bridge().skill_index()
