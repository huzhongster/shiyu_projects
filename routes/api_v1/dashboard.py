# -*- coding: utf-8 -*-
"""``/api/v1/dashboard`` —— 平台总览看板。

只有一个接口，返回**一次拿全**的看板数据：

``GET /api/v1/dashboard/overview?days=7&bust=0``

* ``days``：1（今日）/ 7 / 30，其它值回落到 7；
* ``bust``：``1`` 时绕过 60s 服务端缓存（前端「刷新」按钮用）。

为什么不做成多个接口（KPI 一个、趋势一个、排行一个）：看板是**一屏**内容，
拆成 6 个请求会让首屏出现 6 个各自 loading 的骨架，且各段取数时刻不同会出现
「产量是 10:00 的、良率是 10:02 的」这种对不上的组合。一次取全 + 一次缓存，
语义更干净。单段失败只降级该段（见响应里的 ``degraded``），不影响整页。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from services import dashboard_service

from .envelope import ok

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/overview", summary="平台总览看板（制造 KPI 一次拿全）")
def overview(
    days: int = Query(
        dashboard_service.DEFAULT_DAYS,
        ge=1,
        le=30,
        description="时间窗：1=今日，7=近 7 天，30=近 30 天；其它值回落到 7",
    ),
    bust: bool = Query(False, description="为 true 时绕过 60s 服务端缓存"),
) -> dict[str, Any]:
    payload = dashboard_service.overview(days=days, bust=bust)
    return ok(
        payload,
        window=payload.get("window", {}),
        cache_seconds=0 if bust else dashboard_service.CACHE_SECONDS,
    )
