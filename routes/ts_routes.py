# -*- coding: utf-8 -*-
"""时序取数接口 —— 对应源项目 ``routes/seat_line_routes.py`` 的等价能力。

迁移时的三处刻意差异
--------------------
1. **产线参数消失**。源项目靠 ``?line=seat_line|seat_rail`` 在多条产线间切换，
   长城只有一条 ``CC-DIECAST`` 压铸线，设备号本身就带线别，因此不再有 ``line``。
2. **``fields`` → ``params``**。源项目的点位轴是 InfluxDB 的 ``_field``；
   长城底座里 ``_field`` 恒为 ``paramValue``，点位轴是 tag ``paramCode``。
   为兼容既有调用方，``params`` 与 ``fields`` 两个参数名**都接受**。
3. **``limit`` 是 per-series**。Flux 的 ``limit(n)`` 天然按 series 截断，
   本层不偷偷改成全局截断，而是在响应里用 ``capped`` / ``truncated_params``
   如实说明（详见 ``core/ts_source.py`` 模块注释）。

没有迁移的端点
--------------
``/topology*``（拓扑 JSON）、``/stock``（物料库存）、``/devices/{id}/stats``
与 ``/line/stats``（OEE / 累计产出 / WIP）—— 它们依赖源项目的
``seat_stats_calculator`` 与拓扑配置，长城侧没有对应数据源。
本文件用 ``/line/overview`` 与 ``/stats`` 提供同目的但口径诚实的替代。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from core import ts_source
from core.ts_source import (
    AGG_FNS, AGG_WINDOWS, DEFAULT_LIMIT, MAX_LIMIT, TsError,
)

logger = logging.getLogger("changcheng_plc.ts")

router = APIRouter(prefix="/api/ts", tags=["时序取数"])


def _http(exc: TsError) -> HTTPException:
    return HTTPException(
        status_code=exc.status,
        detail={"error": exc.code, "message": str(exc)},
    )


def _params(params: Optional[str], fields: Optional[str]) -> Optional[List[str]]:
    """``params`` 与 ``fields`` 都接受（后者为源项目的历史参数名）。"""
    raw = params or fields
    if not raw:
        return None
    got = [p.strip() for p in str(raw).split(",") if p.strip()]
    return got or None


# ---------------------------------------------------------------------------
# 元信息
# ---------------------------------------------------------------------------
@router.get("/line", summary="产线主数据与整体数据范围")
def ts_line(
    live: bool = Query(False, description="是否连库核对真实行数与数据范围（较慢）"),
) -> Dict[str, Any]:
    """产线信息 + 设备清单 + 点位守卫汇总。"""
    try:
        return ts_source.line_overview(live=live)
    except TsError as exc:
        raise _http(exc)


@router.get("/devices", summary="设备清单")
def ts_devices(
    keyword: Optional[str] = Query(None, description="按设备号/名称/工位号模糊匹配"),
    kind: Optional[str] = Query(
        None, description="按设备类型过滤，逗号分隔：die_casting_machine,machining_center,..."),
    fields: Optional[str] = Query(
        None, description="返回字段（逗号分隔），默认 deviceId,deviceName"),
) -> Dict[str, Any]:
    """设备清单（离线读 ``dict/device_dictionary.json``，含点位数与行数）。"""
    try:
        cols = [f.strip() for f in fields.split(",") if f.strip()] if fields else None
        return ts_source.list_devices(keyword=keyword, kind=kind, fields=cols)
    except TsError as exc:
        raise _http(exc)


@router.get("/devices/{device_id}", summary="单设备详情")
def ts_device(
    device_id: str,
    live: bool = Query(False, description="是否连库核对真实行数"),
) -> Dict[str, Any]:
    """设备主数据 + 点位清单 + 守卫汇总。"""
    try:
        dev = ts_source.resolve_device(device_id)
        points = ts_source.list_points(dev["deviceId"])
        item = {k: dev.get(k) for k in ts_source.DEVICE_FIELDS}
        if live:
            item["live_rows"] = ts_source.count_rows(dev["deviceId"])
        return {
            "status": "ok",
            "data": item,
            "points": points["points"],
            "summary": points["summary"],
        }
    except TsError as exc:
        raise _http(exc)


@router.get("/devices/{device_id}/points", summary="设备点位清单")
def ts_device_points(
    device_id: str,
    keyword: Optional[str] = Query(None, description="按编码/名称/物理量模糊匹配"),
    usable_only: bool = Query(
        False, description="只返回可分析点位（剔除恒定/全无效/开关量/样本不足）"),
    live: bool = Query(
        False,
        description="用库内实测读数条数/首末时间覆盖字典里的 CSV 剖面（时间轴才拉得到全部历史）"),
) -> Dict[str, Any]:
    """点位清单，每条带单位确认状态、规范限与守卫结论。

    注意 ``stats`` 的默认来源是 ``dict/point_dictionary.json`` —— 那是**灌库
    当时那份 CSV 的剖面**。后来倒灌了历史数据，必须带 ``live=true`` 才能拿到
    真实的条数与首末时间，否则前端的时间轴会被夹在那一天里。
    """
    try:
        return ts_source.list_points(device_id, keyword=keyword,
                                    usable_only=usable_only, live=live)
    except TsError as exc:
        raise _http(exc)


@router.get("/devices/{device_id}/points/{param}", summary="单点位元信息")
def ts_device_point(
    device_id: str,
    param: str,
) -> Dict[str, Any]:
    """单点位的物理含义、单位、规范限、值模式与守卫结论。"""
    try:
        return {
            "status": "ok",
            "point": ts_source.point_meta(device_id, param),
            "spc_config": _spc_config(),
        }
    except TsError as exc:
        raise _http(exc)


def _spc_config() -> Dict[str, Any]:
    try:
        from core import samples

        return samples.spc_config()
    except Exception as exc:  # noqa: BLE001
        logger.warning("SPC 配置读取失败：%s", exc)
        return {}


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------
@router.get("/devices/{device_id}/data", summary="按时间范围查原始读数")
def ts_device_data(
    device_id: str,
    start: Optional[str] = Query(
        None, description="起始时间；省略时用库内真实起点。支持 2026-08-01 / "
                          "2026-08-01T00:00:00 / -24h / 13 位毫秒戳"),
    end: Optional[str] = Query(None, description="结束时间；省略时用库内真实终点"),
    params: Optional[str] = Query(None, description="点位编码，逗号分隔；省略=全部点位"),
    fields: Optional[str] = Query(None, description="同 params（历史参数名，兼容用）"),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT,
                       description="**每个点位**最多返回的条数"),
) -> Dict[str, Any]:
    """按时间范围取原始读数。

    ``records`` 每条同时给出 ``_field`` 与 ``paramCode``（同值），
    ``_value`` 与 ``paramValue``（同值），保证旧调用方零改动可用。
    """
    try:
        return ts_source.data(device_id, _params(params, fields), start, end,
                              limit=limit)
    except TsError as exc:
        raise _http(exc)


@router.get("/devices/{device_id}/latest", summary="各点位最新读数")
def ts_device_latest(
    device_id: str,
    params: Optional[str] = Query(None, description="点位编码，逗号分隔"),
    fields: Optional[str] = Query(None, description="同 params（历史参数名）"),
    start: Optional[str] = Query(None, description="窗口起点；省略=库内真实起点"),
    end: Optional[str] = Query(None, description="窗口终点；省略=库内真实终点"),
) -> Dict[str, Any]:
    """每个点位取窗口内最后一条读数。

    ``run_status`` 恒为 ``UNKNOWN``：``equipment_status`` / ``equipment_alarm``
    两张表是 0 行，没有数据源；不会用 ``paramValue > 0`` 之类的信号去猜。
    """
    try:
        return ts_source.latest(device_id, start=start, stop=end,
                                params=_params(params, fields))
    except TsError as exc:
        raise _http(exc)


@router.get("/devices/{device_id}/aggregate", summary="按窗口聚合")
def ts_device_aggregate(
    device_id: str,
    start: Optional[str] = Query(None, description="起始时间"),
    end: Optional[str] = Query(None, description="结束时间"),
    window: str = Query("5m", description=f"聚合窗口（Flux duration）：{' / '.join(AGG_WINDOWS)}"),
    fn: str = Query("mean", description=f"聚合函数：{'/'.join(AGG_FNS)}"),
    params: Optional[str] = Query(None, description="点位编码，逗号分隔"),
    fields: Optional[str] = Query(None, description="同 params（历史参数名）"),
) -> Dict[str, Any]:
    """``aggregateWindow`` 聚合。

    某个点位不可聚合时会**逐点位重试**并丢弃失败序列，
    ``degraded_params`` 如实列出被丢弃的点位，不影响其余点位的结果。
    """
    try:
        return ts_source.aggregate(
            device_id, start=start, stop=end, window=window, fn=fn,
            params=_params(params, fields),
        )
    except TsError as exc:
        raise _http(exc)


@router.get("/devices/{device_id}/stats", summary="描述统计")
def ts_device_stats(
    device_id: str,
    start: Optional[str] = Query(None, description="起始时间"),
    end: Optional[str] = Query(None, description="结束时间"),
    params: Optional[str] = Query(None, description="点位编码，逗号分隔"),
    fields: Optional[str] = Query(None, description="同 params（历史参数名）"),
) -> Dict[str, Any]:
    """按点位给出 count/min/max/mean/std/cv/p50/p95 + 守卫结论。

    替代源项目的 ``/devices/{id}/stats``（那是 OEE / 累计产出，长城侧无数据源）。
    """
    try:
        return ts_source.stats(device_id, start=start, stop=end,
                               params=_params(params, fields))
    except TsError as exc:
        raise _http(exc)


# ---------------------------------------------------------------------------
# 样本（数据准备后的口径）
# ---------------------------------------------------------------------------
@router.get("/devices/{device_id}/samples", summary="样本序列（含数据准备说明）")
def ts_device_samples(
    device_id: str,
    param: str = Query(..., description="点位编码，单个"),
    start: Optional[str] = Query(None, description="起始时间"),
    end: Optional[str] = Query(None, description="结束时间"),
    profile: str = Query("spc", description="raw=原样返回；spc=冻结裁剪+长读数剔除+重复压并"),
    with_values: bool = Query(True, description="是否返回 samples 数组（点数多时建议关）"),
) -> Dict[str, Any]:
    """取一条样本序列，并**说明做了哪些数据准备**。

    质量层（``/api/quality/*``）内部固定用 ``profile=spc``。
    """
    from core import samples

    try:
        prof = str(profile or "spc").strip().lower()
        pairs, pinfo = samples.load(device_id, param, start, end, profile=prof)
        out: Dict[str, Any] = {
            "status": "ok",
            "device_id": ts_source.resolve_device(device_id)["deviceId"],
            "param": str(param).strip().upper(),
            "count": len(pairs),
            "pipeline_info": pinfo,
            "profile_list": list(samples.PROFILES),
        }
        if with_values:
            out["samples"] = [{"ts_ms": ts, "time": ts_source._ms_text(ts), "value": v}
                              for ts, v in pairs]
        return out
    except TsError as exc:
        raise _http(exc)
    except ValueError as exc:
        raise HTTPException(status_code=400,
                            detail={"error": "bad_argument", "message": str(exc)})


@router.get("/devices/{device_id}/readiness", summary="点位可分析性判定")
def ts_device_readiness(
    device_id: str,
    param: str = Query(..., description="点位编码，单个"),
    start: Optional[str] = Query(None, description="起始时间"),
    end: Optional[str] = Query(None, description="结束时间"),
) -> Dict[str, Any]:
    """该点位能不能出统计结论 —— 给出守卫码、原因和处置建议。

    这是「0 异常」与「本来就没法判断」的分界线，前端/Agent 必须读它。
    """
    from core import samples

    try:
        return {"status": "ok", "data": samples.readiness(device_id, param, start, end)}
    except TsError as exc:
        raise _http(exc)


# ---------------------------------------------------------------------------
# 库概况
# ---------------------------------------------------------------------------
@router.get("/range", summary="库内数据真实范围")
def ts_range() -> Dict[str, Any]:
    """库内数据的首末时间与行数（默认时间范围的来源）。"""
    try:
        return {"status": "ok", "data": ts_source.data_range()}
    except TsError as exc:
        raise _http(exc)


@router.get("/config", summary="时序底座配置（脱敏）")
def ts_config() -> Dict[str, Any]:
    """当前 bucket / measurement / 聚合口径等运行期配置，token 不外露。"""
    try:
        from core import samples

        st = ts_source._settings()
        return {
            "status": "ok",
            "influxdb": {
                "url": getattr(st, "url", None),
                "org": getattr(st, "org", None),
                "bucket": getattr(st, "bucket", None),
                "measurement": getattr(st, "measurement", None),
                "reject_measurement": getattr(st, "reject_measurement", None),
                "token": "***",
            },
            "agg_fns": list(AGG_FNS),
            "agg_windows": list(AGG_WINDOWS),
            "limit_default": DEFAULT_LIMIT,
            "limit_max": MAX_LIMIT,
            "spc_config": samples.spc_config(),
        }
    except TsError as exc:
        raise _http(exc)
