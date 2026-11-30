# -*- coding: utf-8 -*-
"""``/api/v1/plan`` —— 生产计划达成看板。

三个接口，共用 :mod:`services.plan_service` 的同一份取数与口径：

``GET /api/v1/plan/board``
    一屏聚合：锚点时钟、窗口、5 个 KPI、趋势、工位表、瓶颈、风险、口径说明、
    门禁（算不出来的指标）。前端首屏一次拿全。

``GET /api/v1/plan/orders``
    工单明细分页（欠产 / 达成率 / 时间进度 / 风险等级已算好）。

``GET /api/v1/plan/caliber``
    口径字典（静态）：工位命名差异、指标公式、计划量口径、生产日锚点。

**时钟不要用 GETDATE()**：演示数据是冻结的（最新业务时间停在 2026-11-25），
``anchor=auto`` 取「数据最新时刻」并把整段历史平移到窗口里，页面才有东西看；
``anchor=now`` 才用数据库当前时间。响应里的 ``anchor.is_stale`` 告诉前端
数据落后多少秒。

**工位计划量是派生量**：库里只有工单级计划量，工位级是「每包过四站」的推论
（``plan_basis=wo``）或按工序定额秒数分摊（``plan_basis=takt``）。后者因为
四站定额都是 700 s，分摊出来是四个相同数字、且与实测节拍不自洽，
所以响应里带 ``gapComparable=false``，前端必须显示 ``—`` 而不是差异值。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from services import plan_service

from ._params import pick_span
from .envelope import ok, ok_page

router = APIRouter(prefix="/plan", tags=["plan"])

_ANCHOR_DESC = (
    "时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；"
    "`now` = 用数据库当前时间。"
)
_WINDOW_DESC = "相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。"
_START_DESC = "起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`；与 stop 一起可覆盖默认窗口。"
_STOP_DESC = "结束时间；留空表示到锚点为止。"
_STATION_DESC = "只看某个工位，如 `C0700A`；留空表示全线。"
_BASIS_DESC = (
    "计划量口径：`wo`（默认）= 工单计划量按「每包过四站」摊到工位，"
    "与工单可对账；`takt` = 按工序定额秒数分摊 —— 本库四站定额相同（700 s），"
    "分摊结果是四个相同数字且与实测节拍不自洽，仅作演示，响应里 `gapComparable=false`。"
)
_PARTS_DESC = (
    "只返回指定段落，逗号分隔：`kpis,trend,stations,bottleneck,risk,orders,split`；默认全给。"
)


@router.get("/board", summary="计划达成看板（KPI/趋势/工位/瓶颈/风险一次拿全）")
def board(
    start: str = Query("", description=_START_DESC),
    stop: str = Query("", description=_STOP_DESC),
    window: str = Query("", description=_WINDOW_DESC),
    station: str = Query("", description=_STATION_DESC),
    plan_basis: str = Query("wo", description=_BASIS_DESC),
    anchor: str = Query("auto", description=_ANCHOR_DESC),
    parts: str = Query("all", description=_PARTS_DESC),
    bust: bool = Query(False, description="为 true 时绕过 30s 缓存"),
) -> dict[str, Any]:
    payload = plan_service.board(
        start=pick_span(start, window),
        stop=stop,
        station=station,
        anchor_mode=anchor,
        plan_basis=plan_basis,
        parts=parts,
        bust=bust,
    )
    return ok(
        payload,
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        scope=payload.get("scope", {}),
        cache_seconds=0 if bust else plan_service.CACHE_SECONDS,
    )


@router.get("/orders", summary="工单明细（分页，含欠产与风险等级）")
def orders(
    start: str = Query("", description=_START_DESC),
    stop: str = Query("", description=_STOP_DESC),
    window: str = Query("", description=_WINDOW_DESC),
    anchor: str = Query("auto", description=_ANCHOR_DESC),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    size: int = Query(50, ge=1, le=plan_service.MAX_ORDERS, description="每页条数"),
) -> dict[str, Any]:
    payload = plan_service.orders(
        start=pick_span(start, window),
        stop=stop,
        page=page,
        size=size,
        anchor_mode=anchor,
    )
    return ok_page(
        payload.get("items") or [],
        total=payload.get("total"),
        page=payload.get("page"),
        size=payload.get("size"),
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        degraded=payload.get("degraded") or [],
    )


@router.get("/caliber", summary="口径字典（工位命名差异 / 指标公式 / 生产日锚点）")
def caliber() -> dict[str, Any]:
    data = plan_service.caliber()
    return ok(data, source="services.plan_service.caliber")
