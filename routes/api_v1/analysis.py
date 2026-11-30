# -*- coding: utf-8 -*-
"""``/api/v1/queries/*``、``/trace/*``、``/quality/*``、``/scaffold/*``、``/ddl/*``。

这些端点只**生成 SQL / 代码骨架**，不执行、不落盘（``/ddl/migration`` 生成的是
review-only 迁移脚本，必须人工过评审）。真正的数据执行统一走 ``/sql/run``。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from services import tool_service

from .envelope import ok

router = APIRouter(tags=["analysis"])


def _default_range(days: int = 7) -> tuple[str, str]:
    end = date.today()
    start = end - timedelta(days=days)
    return start.isoformat(), end.isoformat()


class TraceBody(BaseModel):
    code: str = Field(..., min_length=1, description="条码（电池包/模组）")


class FpyBody(BaseModel):
    test_table: str = Field(..., description="六张结构兼容测试表之一")
    start_time: str | None = None
    end_time: str | None = None


class EntityBody(BaseModel):
    table: str
    language: str = Field("python", pattern="^(python|typescript|csharp|java)$")
    namespace: str = "FengMei.Mes"


class ImpactBody(BaseModel):
    table: str
    column: str


class MigrationBody(BaseModel):
    table: str
    change: str = Field(..., description="变更描述，如 add nullable column StationNo")


# ── SQL 起步包 ────────────────────────────────────────────────
@router.get("/queries/oee", summary="OEE / 节拍 / 瓶颈 SQL 起步包")
def oee(
    start_time: str | None = None, end_time: str | None = None
) -> dict[str, Any]:
    start, end = start_time, end_time
    if not start or not end:
        start, end = _default_range()
    payload = {"start_time": start, "end_time": end}
    return ok(tool_service.invoke_tool("build_oee_queries", payload), range=payload)


@router.get("/queries/dashboard", summary="看板 KPI SQL 起步包")
def dashboard(
    domain: str = Query("quality", pattern="^(quality|oee|integration|trace|print)$")
) -> dict[str, Any]:
    return ok(tool_service.invoke_tool("build_dashboard_queries", {"domain": domain}))


@router.get("/queries/integration", summary="接口集成健康 SQL 起步包")
def integration(
    start_time: str | None = None, end_time: str | None = None
) -> dict[str, Any]:
    start, end = start_time, end_time
    if not start or not end:
        start, end = _default_range(1)
    payload = {"start_time": start, "end_time": end}
    return ok(tool_service.invoke_tool("build_integration_queries", payload), range=payload)


# ── 追溯 ──────────────────────────────────────────────────────
@router.post("/trace/pack", summary="电池包全链路追溯 SQL 包")
def trace_pack(body: TraceBody) -> dict[str, Any]:
    return ok(
        tool_service.invoke_tool(
            "build_pack_trace_queries", {"battery_pack_code": body.code}
        ),
        code=body.code,
    )


@router.post("/trace/module", summary="模组全链路追溯 SQL 包")
def trace_module(body: TraceBody) -> dict[str, Any]:
    return ok(
        tool_service.invoke_tool(
            "build_module_trace_queries", {"module_barcode": body.code}
        ),
        code=body.code,
    )


# ── 质量 ──────────────────────────────────────────────────────
@router.post("/quality/fpy", summary="一次通过率（首测事件口径）")
def fpy(body: FpyBody) -> dict[str, Any]:
    start, end = body.start_time, body.end_time
    if not start or not end:
        start, end = _default_range(30)
    payload = {"test_table": body.test_table, "start_time": start, "end_time": end}
    return ok(tool_service.invoke_tool("build_fpy_query", payload), range={"start": start, "end": end})


# ── 代码骨架 ──────────────────────────────────────────────────
@router.post("/scaffold/entity", summary="生成实体类骨架（按真实列）")
def scaffold_entity(body: EntityBody) -> dict[str, Any]:
    return ok(tool_service.invoke_tool("generate_entity_model", body.model_dump()))


# ── 变更影响 ──────────────────────────────────────────────────
@router.post("/ddl/impact", summary="列变更影响面（哪些表/工步会被波及）")
def ddl_impact(body: ImpactBody) -> dict[str, Any]:
    return ok(tool_service.invoke_tool("assess_mes_column_impact", body.model_dump()))


@router.post("/ddl/migration", summary="生成迁移脚本骨架（仅供评审）")
def ddl_migration(body: MigrationBody) -> dict[str, Any]:
    return ok(
        tool_service.invoke_tool("build_ddl_migration", body.model_dump()),
        warning="生成的脚本仅用于评审，禁止直接在生产库执行",
    )
