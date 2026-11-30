# -*- coding: utf-8 -*-
"""``/api/v1/skills`` —— 技能目录与执行（与 agent 的 ``run_mes_skill`` 同一条链路）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from core.api_errors import ApiError, ErrorCode
from core.skill_bridge import discover_skills
from services import tool_service

from .envelope import ok

router = APIRouter(prefix="/skills", tags=["skills"])


class SkillRunBody(BaseModel):
    argv: list[str] = Field(default_factory=list, description="命令行参数尾部")
    stdin_text: str = Field("", description="写入子进程 stdin 的内容（可选）")
    timeout_s: int = Field(60, ge=1, le=300)


@router.get("", summary="技能清单（是否可执行 / 覆盖范围）")
def list_skills() -> dict[str, Any]:
    items = [
        {
            "name": skill.name,
            "executable": skill.has_script,
            "entry": str(skill.entry) if skill.entry else "",
            "description": skill.description,
        }
        for skill in discover_skills()
    ]
    return ok(items, total=len(items), executable=sum(1 for i in items if i["executable"]))


@router.post("/{name}/run", summary="执行技能脚本")
def run_skill(name: str, body: SkillRunBody) -> dict[str, Any]:
    skills = {skill.name: skill for skill in discover_skills()}
    if name not in skills:
        raise ApiError(
            ErrorCode.UNKNOWN_SKILL,
            f"未知技能：{name}",
            hint="GET /api/v1/skills 可查看全部技能名",
        )
    if not skills[name].has_script:
        raise ApiError(
            ErrorCode.UNPROCESSABLE,
            f"技能 {name} 是 SOP 类技能，没有可执行脚本",
            hint="SOP 技能由 agent 阅读 SKILL.md 后按流程执行",
        )
    result = tool_service.invoke_tool(
        "run_mes_skill",
        {
            "skill": name,
            "argv": body.argv,
            "timeout_s": body.timeout_s,
            "stdin_text": body.stdin_text,
        },
    )
    return ok(result, skill=name)
