# -*- coding: utf-8 -*-
"""系统类接口：``/health``、``/meta``、``/skills``、``/subagents``、``/download``。

这些接口**不依赖 LLM**：没有密钥时 ``/health`` 依旧返回 200 并说明原因，方便
现场排查"到底是模型没配还是服务没起"。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse

from core import api_errors, app_lifecycle, paths, skill_bridge

router = APIRouter(tags=["system"])


def _subagent_view() -> dict[str, Any]:
    try:
        from subagents import SUBAGENT_LOAD_ERRORS
        from subagents.registry import load_subagents
    except Exception as exc:  # noqa: BLE001 - 子代理包坏了也要能响应
        return {"count": 0, "items": [], "errors": {"__package__": str(exc)}}
    items = [
        {
            "name": agent.get("name", ""),
            "description": agent.get("description", ""),
            "tools": [getattr(tool, "name", "") for tool in agent.get("tools", [])],
        }
        for agent in load_subagents()
    ]
    return {"count": len(items), "items": items, "errors": SUBAGENT_LOAD_ERRORS}


@router.get("/health", summary="健康检查（deep=1 时探活 LLM 与数据库）")
def health(deep: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    return app_lifecycle.health_report(deep=bool(deep))


@router.get("/meta", summary="服务元信息")
def meta(request: Request) -> dict[str, Any]:
    from core.app_runtime import resolve

    skills = skill_bridge.discover_skills()
    subagents = _subagent_view()
    return {
        "service": resolve("SERVICE_NAME", "峰梅 MES 数据智能体"),
        "version": resolve("APP_VERSION", "0.1.0"),
        "port": resolve("PORT"),
        "llm": app_lifecycle.health_report()["llm"],
        "skills": {
            "total": len(skills),
            "executable": sum(1 for skill in skills if skill.has_script),
        },
        "subagents": {"count": subagents["count"]},
        "tables": len(_table_names()),
        "docs": "/docs",
        "client": request.client.host if request.client else None,
    }


def _table_names() -> list[str]:
    from subagents.core import dictionary

    return list(dictionary.table_map())


@router.get("/skills", summary="技能清单")
def skills() -> dict[str, Any]:
    items = [skill.to_dict() for skill in skill_bridge.discover_skills()]
    return {
        "total": len(items),
        "executable": sum(1 for item in items if item.get("has_script")),
        "items": items,
    }


@router.get("/subagents", summary="子代理清单")
def subagents() -> dict[str, Any]:
    return _subagent_view()


@router.get("/download", summary="下载输出目录内的文件（限定根目录）")
def download(path: str = Query(..., description="相对项目根或输出目录的路径")) -> FileResponse:
    candidate = paths.PROJECT_ROOT / path
    resolved = candidate.resolve()
    if not paths.is_downloadable(resolved):
        raise api_errors.ApiError(
            api_errors.ErrorCode.PATH_FORBIDDEN,
            "该路径不允许下载",
            hint="只允许 log/output、log/reports、data/uploads、data/exports、tmp 下的文件",
        )
    return FileResponse(resolved, filename=resolved.name)
