# -*- coding: utf-8 -*-
"""``/api/quality/*`` —— 质量中心（长城口径）。

## 为什么返回**裸对象**而不是 ``{code,message,data}`` 信封

这一族接口是给**整段复用的长城页面**用的。长城前端的 ``utils/request.ts`` 是
axios 实例，拦截器直接 ``return response.data``，页面再自己读
``res.devices`` / ``res.items`` / ``body.success`` —— 它不认识 ``code/msg/data``
这层信封。套上信封等于让拷过来的每个页面都改一遍，那就失去「照抄」的意义了。

``/api/v1/quality/*``（华翔原生信封）继续存在，两条线并存互不影响：

==================  ==========================  ==========================
场景                接口                        形状
==================  ==========================  ==========================
华翔内部/AI/技能    ``/api/v1/quality/*``       ``{code, message, data}``
长城页面（照抄）    ``/api/quality/*``          ``{devices:[...]}`` 等裸对象
==================  ==========================  ==========================

## ``success`` 字段

只有**直接返回给页面、页面不做 unwrap** 的那几个接口（``overview`` /
``specifications/coverage`` / ``capability/point-profile`` / ``spc/*``）带
``success`` —— 因为长城侧对它们的类型定义就是 ``{success: boolean, ...}``。
其它接口带了也无害，但别指望前端会读。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from core import device_map, paths, sqlite_store
from services import quality_cc_service as qcs

router = APIRouter(prefix="/api/quality", tags=["quality"])


def _flag(value: Any, default: bool = False) -> bool:
    """查询串里的布尔：``true/1/yes/on`` 为真；缺省走 ``default``。"""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


# --------------------------------------------------------------------------- #
# 概览 / 存储                                                                  #
# --------------------------------------------------------------------------- #


@router.get("/overview")
def overview() -> dict[str, Any]:
    """产线级质量概览（首页卡片 + 质量中心头部）。"""
    return qcs.overview()


@router.get("/storage")
def storage() -> dict[str, Any]:
    """数据落盘位置 —— 前端「数据底座」页面展示用，同时是运维排障入口。"""
    return {
        "success": True,
        "spec_ledger": {
            "path": str(paths.CONF_DIR / "spec_limits.json"),
            "history": str(paths.CONF_DIR / "spec_limits_history.jsonl"),
            "revision": qcs.spec_store.revision(),
            "items": len(qcs.spec_store.list_items()["items"]),
        },
        "snapshots": {
            "path": str(sqlite_store.DB_PATH),
            "capability": sqlite_store.scalar("SELECT COUNT(*) FROM capability_snapshots") or 0,
            "spc_limits": sqlite_store.scalar("SELECT COUNT(*) FROM spc_limits") or 0,
        },
        "device_map": {
            "path": str(device_map.MAP_PATH),
            "generated_at": device_map.generated_at(),
            "age_seconds": round(device_map.age_seconds(), 1),
            "devices": len(device_map.devices()),
        },
    }


# --------------------------------------------------------------------------- #
# 规范限                                                                       #
# --------------------------------------------------------------------------- #


@router.get("/specifications")
def list_specifications(
    device: str = Query("", description="按设备过滤，如 C0700A"),
    param: str = Query("", description="按点位名过滤"),
    enabled_only: str = Query("", description="只看启用的"),
    keyword: str = Query("", description="模糊搜索"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
) -> dict[str, Any]:
    return qcs.list_specs(
        device=device,
        param=param,
        enabled_only=_flag(enabled_only),
        keyword=keyword,
        page=page,
        page_size=page_size,
    )


@router.get("/specifications/coverage")
def spec_coverage(device: str = Query("", description="按设备过滤")) -> dict[str, Any]:
    return qcs.coverage(device)


@router.post("/specifications/bootstrap")
def spec_bootstrap(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """派生试运行限。``dry_run`` 缺省为 **true** —— 必须先看清再落库。"""
    dry_run = body.get("dry_run")
    if dry_run is None:
        dry_run = True
    return qcs.bootstrap_preview(body, dry_run=_flag(dry_run, True))


@router.post("/specifications")
def create_specification(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return qcs.create_spec(body)


@router.get("/specifications/{device_id}/{metric}")
def get_specification(
    device_id: str,
    metric: str,
    raw: str = Query("", description="raw=1 时只回限值字段"),
) -> dict[str, Any]:
    record = qcs.spec_record(device_id, metric)
    if _flag(raw):
        return {
            "device_id": record["device_id"],
            "metric_field": record["metric_field"],
            "lsl": record["lsl"],
            "usl": record["usl"],
            "target": record["target"],
            "unit": record["unit"],
            "enabled": record["enabled"],
            "limit_class": record["limit_class"],
        }
    return record


@router.put("/specifications/{device_id}/{metric}")
def update_specification(
    device_id: str,
    metric: str,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    return qcs.update_spec(device_id, metric, body)


@router.delete("/specifications/{device_id}/{metric}")
def delete_specification(device_id: str, metric: str) -> dict[str, Any]:
    return qcs.delete_spec(device_id, metric)


# --------------------------------------------------------------------------- #
# SPC                                                                          #
# --------------------------------------------------------------------------- #


@router.get("/spc/rules")
def spc_rules_catalog() -> dict[str, Any]:
    return qcs.spc_rules_payload()


@router.get("/spc/control-limits/{device_id}/{metric}")
def spc_control_limits(
    device_id: str,
    metric: str,
    source: str = Query("calculated", description="calculated=现算；history=读上次存下的"),
    chart_type: str = Query("I-MR"),
    k: float = Query(3.0, gt=0, le=6),
    start: str = Query(""),
    end: str = Query(""),
    save: str = Query(""),
    with_violations: str = Query(""),
) -> dict[str, Any]:
    return qcs.spc_control_limits(
        device_id,
        metric,
        source=source,
        chart_type=chart_type,
        k=k,
        start=start,
        stop=end,
        save=_flag(save),
        with_violations=_flag(with_violations),
    )


@router.get("/spc/chart-data/{device_id}/{metric}")
def spc_chart_data(
    device_id: str,
    metric: str,
    chart_type: str = Query("I-MR"),
    k: float = Query(3.0, gt=0, le=6),
    start: str = Query(""),
    end: str = Query(""),
) -> dict[str, Any]:
    return qcs.spc_chart_data(device_id, metric, chart_type=chart_type, k=k, start=start, stop=end)


@router.post("/spc/calculate/{device_id}/{metric}")
def spc_calculate(
    device_id: str,
    metric: str,
    chart_type: str = Query("I-MR"),
    k: float = Query(3.0, gt=0, le=6),
    start: str = Query(""),
    end: str = Query(""),
    save: str = Query(""),
) -> dict[str, Any]:
    """注意：参数全在 **query** 上 —— 长城前端就是这么调的，别改成 body。"""
    return qcs.spc_calculate(
        device_id,
        metric,
        chart_type=chart_type,
        k=k,
        start=start,
        stop=end,
        save=_flag(save),
    )


@router.get("/spc/history/{device_id}/{metric}")
def spc_history(
    device_id: str,
    metric: str,
    chart_type: str = Query(""),
    limit: int = Query(50, ge=1, le=500),
) -> dict[str, Any]:
    return qcs.spc_history(device_id, metric, chart_type=chart_type, limit=limit)


@router.get("/spc/describe/{device_id}/{metric}")
def spc_describe(
    device_id: str,
    metric: str,
    start: str = Query(""),
    end: str = Query(""),
) -> dict[str, Any]:
    return qcs.describe(device_id, metric, start=start, stop=end)


# --------------------------------------------------------------------------- #
# 能力指数                                                                     #
# --------------------------------------------------------------------------- #


@router.get("/capability/index/{device_id}/{metric}")
def capability_index(
    device_id: str,
    metric: str,
    index_type: str = Query("CPK"),
    phase: str = Query("current"),
    calculate: str = Query(""),
    persist: str = Query(""),
    window: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
) -> dict[str, Any]:
    """``calculate=0`` 时只读快照，不重算 —— 列表页首屏靠它提速。"""
    if not _flag(calculate, True):
        rows = sqlite_store.query(
            "SELECT * FROM capability_snapshots WHERE table_name = ? AND column_name = ? "
            "ORDER BY id DESC LIMIT 1",
            [*_key(device_id, metric)],
        )
        if rows:
            row = rows[0]
            return {
                "success": True,
                "device_id": device_id,
                "metric_field": metric,
                "index_type": index_type.upper(),
                "phase": phase,
                "status": row.get("status") or "ok",
                "cpk_value": row.get("cpk"),
                "cp_value": row.get("cp"),
                "ppk_value": row.get("ppk"),
                "pp_value": row.get("pp"),
                "mean_value": row.get("mean"),
                "sigma_value": row.get("stdev"),
                "n": row.get("n"),
                "lsl": row.get("lsl"),
                "usl": row.get("usl"),
                "target": row.get("target"),
                "ts": row.get("ts"),
                "source": "snapshot",
            }
    return qcs.capability(
        device_id,
        metric,
        index_type=index_type,
        phase=phase,
        window=window,
        start=start,
        stop=end,
        persist=_flag(persist),
    )


@router.get("/capability/trend/{device_id}/{metric}")
def capability_trend(
    device_id: str,
    metric: str,
    index_type: str = Query("CPK"),
    phase: str = Query("current"),
    start: str = Query(""),
    end: str = Query(""),
    limit: int = Query(100, ge=1, le=500),
) -> dict[str, Any]:
    return qcs.capability_trend(device_id, metric, index_type=index_type, phase=phase, start=start, stop=end, limit=limit)


@router.get("/capability/distribution/{device_id}/{metric}")
def capability_distribution(
    device_id: str,
    metric: str,
    window: str = Query("-30d"),
    bins: int | None = Query(None, ge=2, le=200),
    start: str = Query(""),
    end: str = Query(""),
    index_type: str = Query("CPK"),
) -> dict[str, Any]:
    return qcs.distribution(device_id, metric, window=window, bins=bins, start=start, stop=end, index_type=index_type)


@router.post("/capability/calculate/{device_id}/{metric}")
def capability_calculate(
    device_id: str,
    metric: str,
    index_type: str = Query("CPK"),
    phase: str = Query("current"),
    window: str = Query(""),
    start: str = Query(""),
    end: str = Query(""),
    persist: str = Query(""),
    material_batch: str = Query(""),
    operator_id: str = Query(""),
) -> dict[str, Any]:
    """参数全在 query 上（长城前端契约）。``material_batch``/``operator_id`` 只做留痕。"""
    payload = qcs.capability(
        device_id,
        metric,
        index_type=index_type,
        phase=phase,
        window=window,
        start=start,
        stop=end,
        persist=_flag(persist, True),
    )
    if material_batch:
        payload["material_batch"] = material_batch
    if operator_id:
        payload["operator_id"] = operator_id
    return payload


@router.post("/capability/calculate-all")
def capability_calculate_all(
    device: str = Query(""),
    index_type: str = Query("CPK"),
    phase: str = Query("current"),
    window: str = Query("-30d"),
    persist: str = Query(""),
    only_configured: str = Query(""),
) -> dict[str, Any]:
    """全量重算。逐点位算，把一个点位算炸了不影响其它点位。"""
    persist_flag = _flag(persist, True)
    device_ids = [device] if device else [str(item.get("deviceId")) for item in device_map.devices()]
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for device_id in device_ids:
        try:
            entries = device_map.points(device_id)
        except Exception as exc:  # pragma: no cover - 设备不存在
            errors.append({"device_id": device_id, "error": str(exc)})
            continue
        for entry in entries:
            param = str(entry.get("param"))
            if _flag(only_configured) and not qcs.spec_record(device_id, param)["has_spec"]:
                continue
            try:
                payload = qcs.capability(
                    device_id,
                    param,
                    index_type=index_type,
                    phase=phase,
                    window=window,
                    persist=persist_flag,
                )
            except Exception as exc:  # pragma: no cover
                errors.append({"device_id": device_id, "param": param, "error": str(exc)})
                continue
            results.append(
                {
                    "device_id": device_id,
                    "metric_field": param,
                    "status": payload.get("status"),
                    "cpk_value": payload.get("cpk_value"),
                    "cp_value": payload.get("cp_value"),
                    "ppk_value": payload.get("ppk_value"),
                    "n": payload.get("sample_size"),
                }
            )
    return {
        "success": True,
        "index_type": index_type.upper(),
        "phase": phase,
        "window": window,
        "items": results,
        "total": len(results),
        "errors": errors,
        "error_count": len(errors),
    }


@router.get("/capability/dashboard")
def capability_dashboard(
    device: str = Query(""),
    index_type: str = Query("CPK"),
    phase: str = Query("current"),
    include_missing: str = Query("true"),
) -> dict[str, Any]:
    return qcs.capability_dashboard(
        device=device,
        index_type=index_type,
        phase=phase,
        include_missing=_flag(include_missing, True),
    )


@router.get("/capability/point-profile/{device_id}/{metric}")
def capability_point_profile(
    device_id: str,
    metric: str,
    window: str = Query("-30d"),
    start: str = Query(""),
    stop: str = Query(""),
    bins: int | None = Query(None, ge=2, le=200),
    with_series: str = Query("true"),
    series_limit: int = Query(500, ge=10, le=5000),
    index_types: str = Query("CPK,CMK"),
    persist: str = Query(""),
) -> dict[str, Any]:
    return qcs.point_profile(
        device_id,
        metric,
        window=window,
        start=start,
        stop=stop,
        bins=bins,
        with_series=_flag(with_series, True),
        series_limit=series_limit,
        index_types=index_types,
        persist=_flag(persist),
    )


def _key(device_id: str, metric: str) -> tuple[str, str]:
    """``(device, metric)`` → ``(table, column)``，给直查快照的接口用。"""
    origin = device_map.origin_of(device_id, metric)
    return (origin["table"], origin["column"])
