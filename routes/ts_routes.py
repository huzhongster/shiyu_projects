# -*- coding: utf-8 -*-
"""``/api/ts/*`` —— 时序数据接口（对齐长城 ``api/diecast.ts`` 的 13 个 GET）。

## 这一组接口为什么不做信封

长城前端用 ``unwrapData`` / ``unwrapList`` 解析响应：``unwrapData`` **只在
``data`` 是对象时才下钻**，``unwrapList`` 认 ``devices`` / ``points`` /
``items`` / ``samples`` 这些键。也就是说 —— 裸对象和 ``{data: {...}}`` 两种都能
吃。这里统一给**裸对象**：少一层嵌套，出问题时看抓包更直观。

## 参数命名的一个坑

``/api/ts/*`` 用 ``start`` / ``end``（长城的时序接口就是这么写的），
而 ``/api/oee/*`` 用 ``start`` / ``stop``。两套都要支持，不能统一 —— 页面是
原样拷过来的，改不了。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from core import ts_source

router = APIRouter(prefix="/api/ts", tags=["ts"])


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


@router.get("/config", summary="时序源配置：产线、设备粒度、行数上限")
def get_config() -> dict[str, Any]:
    return ts_source.config_payload()


@router.get("/line", summary="产线元信息（班次、节拍、工位清单）")
def get_line(live: str = Query("", description="传 true 时附带各设备最新读数")) -> dict[str, Any]:
    payload = dict(ts_source.line_info())
    if _flag(live):
        payload["devices"] = ts_source.list_devices()["devices"]
    return payload


@router.get("/range", summary="全库真实有数的时间范围（OEE 页首屏用它定窗口）")
def get_range() -> dict[str, Any]:
    return ts_source.data_range()


@router.get("/devices", summary="设备清单")
def get_devices(
    keyword: str = Query("", description="按设备号/名称/设备类型模糊匹配"),
    kind: str = Query("", description="按设备类型过滤"),
) -> dict[str, Any]:
    return ts_source.list_devices(keyword=keyword, kind=kind)


@router.get("/devices/{device_id}", summary="设备详情（含点位清单）")
def get_device(device_id: str, live: str = Query("")) -> dict[str, Any]:
    return ts_source.device_detail(device_id, live=_flag(live))


@router.get("/devices/{device_id}/points", summary="设备点位清单")
def get_device_points(
    device_id: str,
    keyword: str = Query("", description="按 param / 中文名 / 来源列模糊匹配"),
    usable_only: str = Query("", description="只要可统计的点位"),
    live: str = Query("", description="附带每个点位的最新读数"),
) -> dict[str, Any]:
    return ts_source.list_points(
        device_id,
        keyword=keyword,
        usable_only=_flag(usable_only),
        live=_flag(live),
    )


@router.get("/devices/{device_id}/points/{param}", summary="单点位详情（含最近 20 个读数）")
def get_device_point(device_id: str, param: str) -> dict[str, Any]:
    return ts_source.point_meta(device_id, param)


@router.get("/devices/{device_id}/data", summary="多点位原始曲线")
def get_device_data(
    device_id: str,
    params: str = Query("", description="逗号分隔的点位名；为空取该设备全部"),
    start: str = Query("", description="YYYY-MM-DD HH:MM:SS"),
    end: str = Query(""),
    limit: int | None = Query(None, description="每个点位的最大行数，上限 20000"),
) -> dict[str, Any]:
    entries = ts_source.eval_params(device_id, params)
    series: dict[str, Any] = {}
    for entry in entries:
        one = ts_source.series(
            device_id,
            str(entry["param"]),
            start=start,
            stop=end,
            limit=limit,
        )
        series[str(entry["param"])] = {
            "unit": one["unit"],
            "points": one["points"],
            "n": one["n"],
        }
    return {
        "deviceId": device_id,
        "series": series,
        "start": start,
        "stop": end,
        "n": sum(int(item["n"]) for item in series.values()),
    }


@router.get("/devices/{device_id}/latest", summary="多点位最新读数")
def get_device_latest(
    device_id: str,
    params: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
) -> dict[str, Any]:
    return ts_source.latest(device_id, params=params, start=start, stop=end)


@router.get("/devices/{device_id}/aggregate", summary="按时间桶聚合")
def get_device_aggregate(
    device_id: str,
    params: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
    window: str = Query("-1h", description="桶宽，如 -1h / -30min / -1d"),
    fn: str = Query("avg", description="avg/min/max/sum/count/last"),
) -> dict[str, Any]:
    return ts_source.aggregate(
        device_id, params=params, start=start, stop=end, window=window, fn=fn
    )


@router.get("/devices/{device_id}/stats", summary="多点位统计摘要")
def get_device_stats(
    device_id: str,
    params: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
) -> dict[str, Any]:
    return ts_source.stats(device_id, params=params, start=start, stop=end)


@router.get("/devices/{device_id}/samples", summary="单点位原始读数（趋势图用）")
def get_device_samples(
    device_id: str,
    param: str = Query(..., description="点位名"),
    start: str = Query(""),
    end: str = Query(""),
    limit: int | None = Query(None),
    profile: str = Query("raw", description="raw = 原样；spc = 相邻重复值合并"),
    with_values: str = Query("", description="附带原始字符串值"),
) -> dict[str, Any]:
    return ts_source.samples(
        device_id,
        param,
        start=start,
        stop=end,
        limit=limit,
        profile=profile,
        with_values=_flag(with_values),
    )


@router.get("/devices/{device_id}/readiness", summary="点位可统计性体检")
def get_device_readiness(
    device_id: str,
    param: str = Query(..., description="点位名"),
    start: str = Query(""),
    end: str = Query(""),
) -> dict[str, Any]:
    return ts_source.readiness(device_id, param, start=start, stop=end)
