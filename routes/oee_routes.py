# -*- coding: utf-8 -*-
"""OEE / 停机 / 缺口矩阵接口 —— ``/api/oee/*``（7 个端点）。

三条与其他模块不同的约定
------------------------
1. **永不返回 OEE 整值。** ``/readiness`` 的 ``data.oee.value`` 在门禁未放行时
   恒为 ``null``，``data.oee.text`` 恒为「—（整值禁止输出）」。这不是「暂时没算」，
   而是**结论本身**：产量计数与合格/废品数在时序库里完全不存在。
   门禁的唯一实现在 ``cc_kpi.integer_allowed()``，本文件不参与判断。
2. **停机是推断值。** 时序库没有 ``equipment_status`` / ``equipment_alarm``，
   停机时刻由 ``PW_T_CYC`` 相邻读数的间隔反推。所有响应都带
   ``source="inferred"``，前端必须把它显示成「推断」而不是「故障」。
3. **``device`` 可选、缺省自动选。** 只有 ``SP-YZ-JQ0443`` 有足够循环读数，
   ``cc-cycle-time`` 的 ``pick_device()`` 会按数据量自动选。显式传未知设备 → 404。

端点
----
```
GET /api/oee/readiness          三要素就绪度 + 整值门禁 + 六大损失 + 窗口
GET /api/oee/loss-tree          六大损失结构（quantified / attributed 分开标）
GET /api/oee/unlock             要补哪些采集项才能解锁整值
GET /api/oee/downtime/events    停机事件清单（23 次）
GET /api/oee/downtime/summary   停机总览（含 MTBF/MTTR 与损失影响）
GET /api/oee/downtime/mtbf      MTBF / MTTR
GET /api/oee/gap                ?kpi=oee 被哪些缺失采集项卡住
```
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from core import oee_service
from core.oee_service import OeeError

logger = logging.getLogger("changcheng_plc.oee")

router = APIRouter(prefix="/api/oee", tags=["OEE 与停机"])

_TIME_DOC = "开始时间，ISO8601（如 2026-08-01T00:00:00+08:00）或纯日期 2026-08-01"
_DEVICE_DOC = "设备号（如 SP-YZ-JQ0443）；缺省按数据量自动选择"
_SOURCE_DOC = "停机数据源：inferred（推断，缺省）/ mes（需要 MES 停机流，当前不可用会自动回退）"


def _http(exc: OeeError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_dict())


def _ok(data: Any) -> Dict[str, Any]:
    return {"status": "ok", "data": data}


# ---------------------------------------------------------------------------
# OEE 三要素
# ---------------------------------------------------------------------------
@router.get("/readiness", summary="OEE 三要素就绪度与整值门禁")
def oee_readiness(
    device: Optional[str] = Query(None, description=_DEVICE_DOC),
    start: Optional[str] = Query(None, description=_TIME_DOC),
    stop: Optional[str] = Query(None, description=_TIME_DOC),
    with_proxy: bool = Query(True, description="是否计算可用率的循环时间代理值"),
):
    try:
        return _ok(oee_service.readiness(device, start, stop, with_proxy=with_proxy))
    except OeeError as exc:
        raise _http(exc)


@router.get("/loss-tree", summary="六大损失结构")
def oee_loss_tree(
    device: Optional[str] = Query(None, description=_DEVICE_DOC),
    start: Optional[str] = Query(None, description=_TIME_DOC),
    stop: Optional[str] = Query(None, description=_TIME_DOC),
    takt: Optional[float] = Query(None, gt=0, description="理论节拍（秒）；缺省读配置，当前为 null"),
):
    try:
        return _ok(oee_service.loss_tree(device, start, stop, takt=takt))
    except OeeError as exc:
        raise _http(exc)


@router.get("/unlock", summary="出 OEE 整值需要补哪些数据")
def oee_unlock():
    try:
        return _ok(oee_service.unlock_plan())
    except OeeError as exc:
        raise _http(exc)


# ---------------------------------------------------------------------------
# 停机
# ---------------------------------------------------------------------------
@router.get("/downtime/events", summary="停机事件清单")
def downtime_events(
    device: Optional[str] = Query(None, description=_DEVICE_DOC),
    start: Optional[str] = Query(None, description=_TIME_DOC),
    stop: Optional[str] = Query(None, description=_TIME_DOC),
    source: Optional[str] = Query(None, description=_SOURCE_DOC),
):
    try:
        return _ok(oee_service.downtime_events(device, start, stop, source=source))
    except OeeError as exc:
        raise _http(exc)


@router.get("/downtime/summary", summary="停机总览（含 MTBF/MTTR 与损失影响）")
def downtime_summary(
    device: Optional[str] = Query(None, description=_DEVICE_DOC),
    start: Optional[str] = Query(None, description=_TIME_DOC),
    stop: Optional[str] = Query(None, description=_TIME_DOC),
    source: Optional[str] = Query(None, description=_SOURCE_DOC),
    takt: Optional[float] = Query(None, gt=0, description="理论节拍（秒），用于换算损失模次"),
):
    try:
        return _ok(oee_service.downtime_summary(
            device, start, stop, source=source, takt=takt))
    except OeeError as exc:
        raise _http(exc)


@router.get("/downtime/mtbf", summary="MTBF / MTTR")
def downtime_mtbf(
    device: Optional[str] = Query(None, description=_DEVICE_DOC),
    start: Optional[str] = Query(None, description=_TIME_DOC),
    stop: Optional[str] = Query(None, description=_TIME_DOC),
):
    try:
        return _ok(oee_service.downtime_mtbf(device, start, stop))
    except OeeError as exc:
        raise _http(exc)


# ---------------------------------------------------------------------------
# 缺口矩阵
# ---------------------------------------------------------------------------
@router.get("/gap", summary="某个 KPI 被哪些缺失采集项卡住")
def oee_gap(
    kpi: str = Query("oee", description="KPI 编号，见 cc_kpi.all_ids()，如 oee / oee.quality"),
):
    try:
        return _ok(oee_service.gap(kpi))
    except OeeError as exc:
        raise _http(exc)
