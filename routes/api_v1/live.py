# -*- coding: utf-8 -*-
"""``/api/v1/live`` —— 产线实时快照与工位明细。

两个接口，共用同一份取数与统计口径（:mod:`services.live_service`）：

``GET /api/v1/live/snapshot?anchor=auto&window_min=1440&parts=all&bust=0``
    一屏用的全部实时数据：锚点时钟、窗口、KPI、12 个工位、24 台设备、
    事件流、分桶趋势。

``GET /api/v1/live/stations/{code}?anchor=auto&window_min=1440&bust=0``
    单个工位的下钻：过程分布、名下设备、趋势、最近 50 条工序。

**为什么前端要轮询而不是推送**：后端没有 WebSocket/MQTT 客户端通道，
``Pack_*`` 是别人的生产库，我们没有写入权也没有 CDC。所以「实时」= 前端
定时拉一次、后端 1.5s 内单飞复用。响应里的 ``anchor.is_stale`` 说明数据是否
落后于数据库时钟，``parts`` 允许前端只要 KPI（首屏轻量）。

**口径不要在前端重算**：NG 率、节拍 p90、在制数、工位状态灯全部由服务端算好，
前端只做格式化。快照与明细走同一批 SQL 构造器，同窗口下两边的数字必然一致。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Path, Query

from services import live_service

from .envelope import ok

router = APIRouter(prefix="/live", tags=["live"])

_WINDOW_DESC = (
    "取数窗口（分钟），只接受 480=8h / 1440=24h / 4320=3d / 10080=7d，"
    "其它值吸附到最近的档位。实测顶层已完成工序只有 ~33 条/天，"
    "1~2 小时的窗口里常常一条都没有，所以最小档位是 8 小时。"
)
_ANCHOR_DESC = (
    "时间锚点：`auto` = 取 5 张表各自最新一条业务时间的最大值（演示数据冻结时"
    "也能看到真实分布）；`now` = 用数据库 `GETDATE()`（库若是实时库，两者等价）。"
)
_PARTS_DESC = (
    "只返回指定段落，逗号分隔：`kpis,stations,series,events,devices`；"
    "默认全给。总览页顶部的实时带只要 `kpis` 即可，省一次全量聚合。"
)


@router.get("/snapshot", summary="产线实时快照（工位/设备/事件/趋势一次拿全）")
def snapshot(
    anchor: str = Query(live_service.ANCHOR_MODES[0], description=_ANCHOR_DESC),
    window_min: int = Query(
        live_service.DEFAULT_WINDOW_MIN,
        ge=1,
        le=10080,
        description=_WINDOW_DESC,
    ),
    parts: str = Query("all", description=_PARTS_DESC),
    bust: bool = Query(False, description="为 true 时绕过 1.5s 单飞缓存"),
) -> dict[str, Any]:
    payload = live_service.snapshot(
        anchor=anchor,
        window_min=window_min,
        parts=parts,
        bust=bust,
    )
    return ok(
        payload,
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        parts=payload.get("parts", []),
        cache_seconds=0 if bust else live_service.CACHE_SECONDS,
    )


@router.get("/stations/{code}", summary="单个工位实时明细（下钻页）")
def station(
    code: str = Path(description="工位编号，如 `ST001`；大小写不敏感"),
    anchor: str = Query(live_service.ANCHOR_MODES[0], description=_ANCHOR_DESC),
    window_min: int = Query(
        live_service.DEFAULT_WINDOW_MIN,
        ge=1,
        le=10080,
        description=_WINDOW_DESC,
    ),
    bust: bool = Query(False, description="为 true 时绕过 1.5s 单飞缓存"),
) -> dict[str, Any]:
    payload = live_service.station_detail(
        code,
        anchor=anchor,
        window_min=window_min,
        bust=bust,
    )
    return ok(
        payload,
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        cache_seconds=0 if bust else live_service.CACHE_SECONDS,
    )
