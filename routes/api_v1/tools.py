# -*- coding: utf-8 -*-
"""``/api/v1/tools`` —— 确定性工具的统一入口（不经过 LLM）。

agent 用的也是同一批工具（``subagents/tools``），所以这里既能给前端做"点选式"
分析，也能作为 agent 行为的对照基线：同一个问题，模型调用与直接调用必须得到
一致的结构化 SQL。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from services import tool_service

from .envelope import ok

router = APIRouter(prefix="/tools", tags=["tools"])


@router.get("", summary="列出全部确定性工具")
def list_tools() -> dict[str, Any]:
    items = tool_service.tool_catalog()
    return ok(items, total=len(items))


@router.get("/{name}", summary="查看单个工具的参数 schema")
def get_tool(name: str) -> dict[str, Any]:
    return ok(tool_service.tool_schema(name))


@router.post("/{name}", summary="调用工具（参数原样透传）")
def call_tool(name: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return ok(tool_service.invoke_tool(name, payload), tool=name)
