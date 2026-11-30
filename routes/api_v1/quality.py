# -*- coding: utf-8 -*-
"""``/api/v1/quality`` —— 规范限账本 + 过程能力 + 控制图。

与既有的 ``POST /api/v1/quality/fpy``（在 ``analysis.py``，返回的是**SQL 文本**）
同一个业务域，但这一组返回**算好的数字**。两者路径不冲突，也刻意不合并：
``/quality/fpy`` 是「给我查询语句」，这一组是「给我结论」。

软失败约定见 ``services/quality_service.py`` 顶部：算不出来返回 200 + ``status``，
只有表/列不存在、SQL 被拒、连不上库才走错误码。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from core.api_errors import ApiError, ErrorCode
from services import quality_ops_service, quality_service, quality_store, spec_store

from .envelope import ok, ok_page

router = APIRouter(prefix="/quality", tags=["quality"])


class SpecBody(BaseModel):
    table: str = Field(..., min_length=1, max_length=120)
    column: str = Field(..., min_length=1, max_length=120)
    lsl: float | None = Field(None, description="下限，单侧规格可只给 usl")
    usl: float | None = Field(None, description="上限")
    target: float | None = None
    unit: str = Field("", max_length=20)
    note: str = Field("", max_length=200, description="限值出处，如「工艺卡 QG-2026-11」")


class SpecUpdateBody(BaseModel):
    lsl: float | None = None
    usl: float | None = None
    target: float | None = None
    unit: str = Field("", max_length=20)
    note: str = Field("", max_length=200)
    source: str = Field("manual", max_length=20)


class CapabilityBody(BaseModel):
    table: str = Field(..., min_length=1, max_length=120)
    column: str = Field(..., min_length=1, max_length=120)
    lsl: float | None = Field(None, description="不传则用规范限账本里的值")
    usl: float | None = None
    target: float | None = None
    group_by: str = Field("", max_length=200, description="逗号分隔的分组列，如 StationCode,EquipmentCode")
    where: str = Field("", max_length=500, description="附加过滤条件（只允许单条 SELECT 内的表达式）")
    start_time: str = Field("", max_length=30)
    end_time: str = Field("", max_length=30)
    max_rows: int = Field(5000, ge=2, le=20000)
    persist: bool = Field(True, description="是否写入能力快照（趋势图数据来源）")


class SpcBody(BaseModel):
    table: str = Field(..., min_length=1, max_length=120)
    column: str = Field(..., min_length=1, max_length=120)
    where: str = Field("", max_length=500)
    start_time: str = Field("", max_length=30)
    end_time: str = Field("", max_length=30)
    max_rows: int = Field(2000, ge=2, le=20000)


# ── 规范限账本 ────────────────────────────────────────────────
@router.get("/specifications", summary="规范限列表（可按表/关键词过滤）")
def list_specs(
    table: str = Query("", max_length=120),
    keyword: str = Query("", max_length=100),
) -> dict[str, Any]:
    payload = spec_store.list_items(table=table, keyword=keyword)
    return ok(payload["items"], total=payload["total"], revision=payload["revision"],
              updated_at=payload["updated_at"], path=payload["path"])


@router.get("/specifications/coverage", summary="规格覆盖率（数值列里有多少已配限值）")
def spec_coverage(table: str = Query("", max_length=120)) -> dict[str, Any]:
    return ok(spec_store.coverage(table=table))


@router.get("/specifications/history", summary="限值变更历史（新→旧）")
def spec_history(
    table: str = Query("", max_length=120),
    column: str = Query("", max_length=120),
    limit: int = Query(100, ge=1, le=1000),
) -> dict[str, Any]:
    payload = spec_store.history(table=table, column=column, limit=limit)
    return ok_page(payload["items"], total=payload["total"], size=payload["limit"],
                   revision=payload["revision"], path=payload["path"])


@router.get("/specifications/{table}/{column}", summary="单条规范限")
def get_spec(table: str, column: str) -> dict[str, Any]:
    item = spec_store.get(table, column)
    if item is None:
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"没有这条规格：{table}.{column}",
            hint="GET /api/v1/quality/specifications 可列出全部规格",
        )
    return ok(item, revision=spec_store.revision())


@router.post("/specifications", summary="新增/覆盖一条规范限")
def create_spec(body: SpecBody) -> dict[str, Any]:
    payload = spec_store.upsert(
        body.table,
        body.column,
        lsl=body.lsl,
        usl=body.usl,
        target=body.target,
        unit=body.unit,
        note=body.note,
        source="manual",
    )
    return ok(payload, message=f"已{payload['action']}，revision={payload['revision']}")


@router.put("/specifications/{table}/{column}", summary="修改一条规范限（留痕）")
def update_spec(table: str, column: str, body: SpecUpdateBody) -> dict[str, Any]:
    payload = spec_store.upsert(
        table,
        column,
        lsl=body.lsl,
        usl=body.usl,
        target=body.target,
        unit=body.unit,
        note=body.note,
        source=body.source,
    )
    return ok(payload, message=f"已{payload['action']}，revision={payload['revision']}")


@router.delete("/specifications/{table}/{column}", summary="删除一条规范限（留痕）")
def delete_spec(table: str, column: str) -> dict[str, Any]:
    return ok(spec_store.delete(table, column))


# ── 过程能力 ──────────────────────────────────────────────────
@router.post("/capability", summary="计算过程能力（Cpk/Ppk），并写快照")
def capability(body: CapabilityBody) -> dict[str, Any]:
    payload = quality_service.capability(
        table=body.table,
        column=body.column,
        lsl=body.lsl,
        usl=body.usl,
        target=body.target,
        group_by=body.group_by,
        where=body.where,
        start_time=body.start_time,
        end_time=body.end_time,
        max_rows=body.max_rows,
        persist=body.persist,
    )
    return ok(payload, message=payload.get("message") or "ok", status=payload.get("status"))


@router.get("/capability/dashboard", summary="能力看板（每列最新快照，Cpk 升序）")
def capability_dashboard(limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    payload = quality_service.dashboard(limit=limit)
    return ok_page(payload["items"], total=payload["count"], size=limit,
                   weakest=payload["weakest"], snapshots=payload["snapshots"])


@router.get("/capability/trend/{table}/{column}", summary="能力趋势（读快照，不重算）")
def capability_trend(
    table: str, column: str, limit: int = Query(100, ge=1, le=1000)
) -> dict[str, Any]:
    payload = quality_service.trend(table=table, column=column, limit=limit)
    return ok(payload, message=payload.get("message") or "ok", status=payload.get("status"))


# ── 控制图 ────────────────────────────────────────────────────
@router.get("/spc/{table}/{column}", summary="I-MR 控制图（含判异）")
def spc(
    table: str,
    column: str,
    where: str = Query("", max_length=500),
    start_time: str = Query("", max_length=30),
    end_time: str = Query("", max_length=30),
    max_rows: int = Query(2000, ge=2, le=20000),
) -> dict[str, Any]:
    payload = quality_service.spc(
        table=table, column=column, where=where,
        start_time=start_time, end_time=end_time, max_rows=max_rows,
    )
    return ok(payload, message=payload.get("message") or "ok", status=payload.get("status"))


@router.post("/spc/{table}/{column}", summary="I-MR 控制图（条件较长时用 POST）")
def spc_post(table: str, column: str, body: SpcBody) -> dict[str, Any]:
    payload = quality_service.spc(
        table=table, column=column, where=body.where,
        start_time=body.start_time, end_time=body.end_time, max_rows=body.max_rows,
    )
    return ok(payload, message=payload.get("message") or "ok", status=payload.get("status"))


@router.get("/spc/history/{table}/{column}", summary="控制图历史快照（等同趋势接口）")
def spc_history(
    table: str, column: str, limit: int = Query(100, ge=1, le=1000)
) -> dict[str, Any]:
    payload = quality_service.trend(table=table, column=column, limit=limit)
    return ok(payload, message=payload.get("message") or "ok", status=payload.get("status"))


# ── 质量运营（EOL / 拧紧 / 焊接 / 涂胶）────────────────────────
@router.get("/ops/overview", summary="质量运营总览（EOL/拧紧/焊接/涂胶头部 KPI）")
def quality_ops_overview(
    window: str = Query("-30d", max_length=20, description="相对时间窗，如 -30d"),
    start: str = Query("", max_length=30),
    stop: str = Query("", max_length=30),
    station: str = Query("", max_length=60),
    product: str = Query("", max_length=60),
) -> dict[str, Any]:
    return ok(
        quality_ops_service.overview(
            window=window, start=start, stop=stop, station=station, product=product
        )
    )


@router.get("/ops/eol", summary="EOL 终检：首测/最终/复测/NG 测试项")
def quality_ops_eol(
    window: str = Query("-30d", max_length=20),
    start: str = Query("", max_length=30),
    stop: str = Query("", max_length=30),
    station: str = Query("", max_length=60),
    product: str = Query("", max_length=60),
    work_order: str = Query("", max_length=60),
) -> dict[str, Any]:
    return ok(
        quality_ops_service.eol_quality(
            window=window, start=start, stop=stop,
            station=station, product=product, work_order=work_order,
        )
    )


@router.get("/ops/screw", summary="拧紧：首测/末次/重试/位置 Pareto")
def quality_ops_screw(
    window: str = Query("-30d", max_length=20),
    start: str = Query("", max_length=30),
    stop: str = Query("", max_length=30),
    station: str = Query("", max_length=60),
    product: str = Query("", max_length=60),
) -> dict[str, Any]:
    return ok(
        quality_ops_service.screw_quality(
            window=window, start=start, stop=stop, station=station, product=product
        )
    )


@router.get("/ops/welding", summary="焊接：检测 NG + 参数-质量关联")
def quality_ops_welding(
    window: str = Query("-30d", max_length=20),
    start: str = Query("", max_length=30),
    stop: str = Query("", max_length=30),
    station: str = Query("", max_length=60),
    product: str = Query("", max_length=60),
) -> dict[str, Any]:
    return ok(
        quality_ops_service.welding_quality(
            window=window, start=start, stop=stop, station=station, product=product
        )
    )


@router.get("/ops/glue", summary="涂胶：参数分布 + 规格限错配提示")
def quality_ops_glue(
    window: str = Query("-30d", max_length=20),
    start: str = Query("", max_length=30),
    stop: str = Query("", max_length=30),
    station: str = Query("", max_length=60),
    product: str = Query("", max_length=60),
) -> dict[str, Any]:
    return ok(
        quality_ops_service.glue_window(
            window=window, start=start, stop=stop, station=station, product=product
        )
    )


# ── 总览 ──────────────────────────────────────────────────────
@router.get("/overview", summary="质量总览（规格覆盖 + 能力 + 快照量）")
def overview() -> dict[str, Any]:
    return ok(quality_service.overview())


@router.post("/snapshots/purge", summary="清理老快照（默认 dry_run）")
def purge_snapshots(
    days: int = Query(180, ge=1, le=3650),
    dry_run: bool = Query(True),
) -> dict[str, Any]:
    return ok(quality_store.purge(days=days, dry_run=dry_run))


__all__ = ["router"]
