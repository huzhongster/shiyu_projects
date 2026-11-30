# -*- coding: utf-8 -*-
"""``/api/oee/*`` —— 照长城 ``src/api/oee.ts`` 的 7 个 GET 接口同形。

与 ``/api/quality/*`` 一样**不做二次包封**：长城页面用 ``unwrapData`` 读
``body.data ?? body``，裸对象两边都能吃；包一层反而会因为 ``data`` 里又出现
``data`` 字段而取错。错误统一走 ``core.api_errors`` 的
``{code, data:null, message, error}`` 信封。

注意参数名：这组接口用 ``start`` / ``stop``（不是 ``end``），页面
``range.value[1]`` 直接作为 ``stop`` 传进来。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from services import oee_service as svc

router = APIRouter(prefix="/api/oee", tags=["oee"])


@router.get("/readiness")
def readiness(
    device: str = Query("", description="设备号；空 / auto 取瓶颈工位"),
    start: str = Query("", description="开始时间，YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS"),
    stop: str = Query("", description="结束时间"),
    with_proxy: bool = Query(True, description="是否附循环时间代理（保留字段）"),
) -> dict[str, Any]:
    """三要素就绪度 + 整值门禁 + 六大损失 + 统计窗口。"""
    return svc.readiness(device=device, start=start, stop=stop, with_proxy=with_proxy)


@router.get("/loss-tree")
def loss_tree(
    device: str = Query(""),
    start: str = Query(""),
    stop: str = Query(""),
    takt: float = Query(0.0, description="覆盖配置节拍（秒）"),
) -> dict[str, Any]:
    """六大损失结构。"""
    return svc.loss_tree(device=device, start=start, stop=stop, takt=takt)


@router.get("/unlock")
def unlock() -> dict[str, Any]:
    """「补到哪些数据就能把口径升级到标准」的清单。"""
    return svc.unlock()


@router.get("/downtime/events")
def downtime_events(
    device: str = Query(""),
    start: str = Query(""),
    stop: str = Query(""),
    source: str = Query("auto", description="auto / mes / inferred"),
) -> dict[str, Any]:
    """停机事件清单。"""
    return svc.downtime_events(device=device, start=start, stop=stop, source=source)


@router.get("/downtime/summary")
def downtime_summary(
    device: str = Query(""),
    start: str = Query(""),
    stop: str = Query(""),
    source: str = Query("auto"),
    takt: float = Query(0.0),
) -> dict[str, Any]:
    """停机总览：分档 / 分班次 / MTBF / 损失影响 / 六大损失映射。"""
    return svc.downtime_summary(
        device=device, start=start, stop=stop, source=source, takt=takt
    )


@router.get("/downtime/mtbf")
def downtime_mtbf(
    device: str = Query(""),
    start: str = Query(""),
    stop: str = Query(""),
    source: str = Query("auto"),
) -> dict[str, Any]:
    """MTBF / MTTR（只统计长停与中停）。"""
    return svc.downtime_mtbf(device=device, start=start, stop=stop, source=source)


@router.get("/gap")
def gap(kpi: str = Query("oee", description="KPI 标识")) -> dict[str, Any]:
    """某个 KPI 被哪些缺失采集项卡住。"""
    return svc.gap(kpi=kpi)
