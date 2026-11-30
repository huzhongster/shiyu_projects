# -*- coding: utf-8 -*-
"""``/api/v1/meta``、``/api/v1/subagents``、``/api/v1/catalog/tables``。

两个路由对象：

* ``router`` —— 无前缀，``/meta`` 与 ``/subagents`` 直接挂在 ``/api/v1`` 下
  （历史路径，前端已在用，不能改）；
* ``catalog_router`` —— 前缀 ``/catalog``，**只剩 ``GET /tables``**。

数据字典 / 关系推断那两组接口（``/api/v1/dict/*`` 与 ``/api/v1/catalog/`` 的其余
端点）已随前端页面一并下线。``/catalog/tables`` 之所以保留，是因为质量中心的
「规格限」页要用它列出真实表供选择（``views/quality/index.vue``），
它是质量中心的依赖，不是字典页面的残留。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from services import catalog_service, tool_service

from .envelope import REQUIRED_ENDPOINTS, ok

router = APIRouter(tags=["system"])

catalog_router = APIRouter(prefix="/catalog", tags=["catalog"])


@router.get("/meta", summary="服务元信息与能力边界")
def meta() -> dict[str, Any]:
    from subagents import SUBAGENT_LOAD_ERRORS
    from subagents.core import dictionary
    from subagents.registry import load_subagents
    from core import skill_bridge
    from core.llm_runtime import describe_llm

    agents = load_subagents()
    agent_tools: set[str] = set()
    for agent in agents:
        for tool in agent.get("tools", []):
            name = getattr(tool, "name", "")
            if name:
                agent_tools.add(name)
    # 工具总数必须等于 GET /api/v1/tools 的 total：agent 声明的是**子集**
    # （元技能里的 build_mes_select_from_meta 等没有挂到任何子代理上）。
    # 早先只数 agent 声明的工具，导致 /meta 报 52 而 /tools 报 54，
    # 前端拿两处数字对不上。现在统一以工具注册表为准。
    registered = {item["name"] for item in tool_service.tool_catalog()}
    skills = skill_bridge.discover_skills()
    return ok(
        {
            "service": "峰梅 MES 数据智能体",
            "llm": describe_llm(),
            "subagents": len(agents),
            "skills": len(skills),
            "skills_executable": sum(1 for skill in skills if skill.has_script),
            "subagent_load_errors": SUBAGENT_LOAD_ERRORS,
            "tools": len(registered),
            "agent_tools": len(agent_tools),
            "tools_not_declared_by_agents": sorted(registered - agent_tools),
            "tables": len(dictionary.table_map()),
            "endpoints": [f"{method} {path}" for method, path in REQUIRED_ENDPOINTS],
        }
    )


@router.get("/subagents", summary="子代理清单（含工具与技能声明）")
def subagents() -> dict[str, Any]:
    from subagents import SUBAGENT_LOAD_ERRORS
    from subagents.registry import load_subagents

    items = []
    for agent in load_subagents():
        items.append(
            {
                "name": agent.get("name", ""),
                "description": agent.get("description", ""),
                "tools": [
                    getattr(tool, "name", "") for tool in agent.get("tools", [])
                ],
                "middleware": [
                    type(mw).__name__ for mw in agent.get("middleware", [])
                ],
                "skills": agent.get("skills", []),
            }
        )
    return ok(items, total=len(items), load_errors=SUBAGENT_LOAD_ERRORS)

# ------------------------------------------------------------------ /catalog
# 字典页面已下线，这里只留质量中心依赖的表清单。


@catalog_router.get("/tables", summary="列出全部表（结构化，供选表用）")
def catalog_tables(
    prefix: str = Query("", max_length=40, description="表名前缀，如 Pack_"),
    domain: str = Query("", max_length=40, description="业务域，如 Pack / Module / LOG"),
    keyword: str = Query("", max_length=80, description="表名或表注释关键词"),
) -> dict[str, Any]:
    items = catalog_service.list_tables(prefix=prefix, domain=domain, keyword=keyword)
    return ok(items, total=len(items), prefix=prefix, domain=domain, keyword=keyword)