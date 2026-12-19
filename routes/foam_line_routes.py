#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
延锋座椅发泡线 — REST API 路由
==============================
面向发泡线（HK1/HK2 高压发泡机 + LOOP 干部环形线）的数据查询接口：

  1) 拓扑查询：全量拓扑、设备清单
  2) 设备时序：HK1/HK2/LOOP 最新状态、时间范围原始数据
  3) 产线专项：整线总览、模具温度、浇筑重量偏差、混合头温度、报警总览
  4) 统计指标：整线统计（复用 SeatStatsCalculator）

数据源:
  - MQTT topic: foam_line/HK1/pouring, foam_line/HK2/pouring, foam_line/LOOP/mold_temp
  - InfluxDB bucket: foam_line_data（measurement = 设备号 HK1 / HK2 / LOOP）
  - 拓扑 JSON: skills/_shared/foam_line_topology.json

产线节拍: 22.5s（HK1/HK2 交替浇筑，单机 45s）
目标产量: ~2,850 件/日，~71 万件/年

端点前缀: /api/foam/*

拓扑:
  GET  /api/foam/topology              全量拓扑（节点 + 边）
  GET  /api/foam/devices               设备/物料/产品清单（类别过滤/关键字/字段选择）

总览:
  GET  /api/foam/overview              整线总览（浇筑计数/产出/空浇率/重量偏差/混合头温度/报警）

InfluxDB 时序:
  GET  /api/foam/devices/{device_id}/latest   设备最新状态（含运行状态归一化）
  GET  /api/foam/devices/{device_id}/data     时间范围原始数据（含字段统计）

产线专项:
  GET  /api/foam/molds/temps            模具温度（LOOP 40 个模架）
  GET  /api/foam/pouring/weight-deviation  浇筑重量偏差（HK1/HK2）
  GET  /api/foam/mixhead/temps          混合头温度（HK1/HK2 ISO/POLY）
  GET  /api/foam/alarms                 报警总览（三设备当前报警码 + 窗口内报警次数）

统计:
  GET  /api/foam/stats                  整线统计总览（复用 SeatStatsCalculator）

依赖:
  - skills/_shared/seat_topology.py         拓扑遍历（SeatTopology）
  - skills/seat-device-query/scripts/seat_device_query.py  InfluxDB 查询（SeatDeviceQuery）
  - skills/seat-device-query/scripts/seat_stats.py        统计计算（SeatStatsCalculator）
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/foam", tags=["延锋发泡线"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    LINE_CONFIG,
    SeatDeviceQuery,
    SeatStatsCalculator,
    SeatTopology,
)
from db_schema import list_measurements  # noqa: E402

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 本路由固定的产线名
FOAM_LINE = "foam_line"

# 发泡线采集设备清单来自 schema 真相源（measurement = 设备号）
# sorted 保证字典序 HK1 < HK2 < LOOP，与历史枚举顺序一致
FOAM_DEVICES = tuple(sorted(list_measurements(FOAM_LINE)))

# 聚合函数白名单（与 seat_device_query.py CLI 保持一致）
_AGG_FNS = {"mean", "sum", "min", "max", "count", "last"}

# ── 单例缓存（惰性初始化，不阻塞服务启动） ──
_topo_cache: Dict[str, SeatTopology] = {}
_query_cache: Dict[str, SeatDeviceQuery] = {}
_stats_cache: Dict[str, SeatStatsCalculator] = {}


def _resolve_line_cfg(line: str) -> Dict[str, str]:
    """解析产线名 → {bucket, topology_path, description}；未知产线抛 400。"""
    try:
        return LINE_CONFIG[line]
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


def get_topo(line: str = FOAM_LINE) -> SeatTopology:
    """获取指定产线的 SeatTopology 实例（按产线缓存）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _topo_cache:
        _topo_cache[line] = SeatTopology(topology_path=cfg["topology_path"])
    return _topo_cache[line]


def get_device_query(line: str = FOAM_LINE) -> SeatDeviceQuery:
    """获取指定产线的 SeatDeviceQuery 实例（按产线缓存，首次调用时才建 InfluxDB 客户端）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _query_cache:
        _query_cache[line] = SeatDeviceQuery(bucket=cfg["bucket"], topo=get_topo(line))
    return _query_cache[line]


def get_stats(line: str = FOAM_LINE) -> SeatStatsCalculator:
    """获取指定产线的 SeatStatsCalculator 实例（按产线缓存，内部复用 topo + device query）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _stats_cache:
        _stats_cache[line] = SeatStatsCalculator(
            bucket=cfg["bucket"], topology_path=cfg["topology_path"]
        )
    return _stats_cache[line]


def _load_topology_json(line: str = FOAM_LINE) -> Dict[str, Any]:
    """读取指定产线拓扑 JSON 全量数据。"""
    cfg = _resolve_line_cfg(line)
    with open(cfg["topology_path"], "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_device(device_id: str, line: str = FOAM_LINE) -> Tuple[str, str]:
    """跨产线解析设备 ID：优先在指定产线解析，未命中时自动搜索其它产线。

    Returns:
        (normalized_id, resolved_line)

    Raises:
        HTTPException(404): 所有产线均无法解析该设备 ID
    """
    try:
        return get_topo(line).normalize_device_id(device_id), line
    except ValueError:
        pass

    for alt_line, cfg in LINE_CONFIG.items():
        if alt_line == line:
            continue
        try:
            nid = get_topo(alt_line).normalize_device_id(device_id)
            logger.info(
                "设备 %s 不在产线 %s，自动解析到产线 %s",
                device_id, line, alt_line,
            )
            return nid, alt_line
        except ValueError:
            continue

    raise HTTPException(
        status_code=404,
        detail=(
            f"未知设备 ID: '{device_id}'（标准化: '{device_id.strip().upper()}'）。"
            f" 已在产线 {sorted(LINE_CONFIG.keys())} 中全部查找，均未找到，"
            f" 请确认设备编号是否正确"
        ),
    )


def _raise_if_query_error(records: List[Dict[str, Any]], device_id: str) -> None:
    """InfluxDB 查询结果首条含 error 键时抛出 502（连接失败/查询语法错误）。"""
    if records and isinstance(records[0], dict) and records[0].get("error"):
        raise HTTPException(status_code=502, detail=records[0]["error"])


def _split_fields(fields: Optional[str]) -> Optional[List[str]]:
    """将逗号分隔的字段参数解析为列表。"""
    if not fields:
        return None
    return [f.strip() for f in fields.split(",") if f.strip()]


def _latest_values(records: List[Dict[str, Any]]) -> Tuple[Dict[str, Any], Optional[str]]:
    """从查询记录中提取各字段最新值（field → value）与最新时间。

    InfluxDB last() 按 tag 组合返回多条序列（同一字段可能出现在多条记录中），
    必须按 _time 取每个字段时间最新的一条，而不是按返回顺序取首条/末条。
    status / alarm_code 是 Tag 列，取全局时间最新记录的 Tag。
    """
    latest: Dict[str, Any] = {}
    field_ts: Dict[str, str] = {}
    best_key = ""
    best_tags: Dict[str, Any] = {}
    for r in records:
        key = str(r.get("_time") or "")
        if key > best_key:
            best_key = key
            best_tags = {k: r.get(k) for k in ("status", "alarm_code") if k in r}
        field = r.get("_field")
        if field and (field not in field_ts or key >= field_ts[field]):
            field_ts[field] = key
            latest[field] = r.get("_value")
    latest.update(best_tags)
    return latest, best_key or None


def _record_has_alarm(r: Dict[str, Any]) -> bool:
    """判断记录是否处于报警状态（alarm_code 非空且非 0）。"""
    ac = r.get("alarm_code")
    if ac in (None, "", 0, "0"):
        return False
    try:
        return float(ac) != 0
    except (TypeError, ValueError):
        return True


# ============================================================
# 拓扑查询
# ============================================================

@router.get("/topology")
def foam_topology_full() -> Dict[str, Any]:
    """全量发泡线拓扑：节点、各关系边、有效 ID 列表（只读原始图谱）。"""
    try:
        data = _load_topology_json(FOAM_LINE)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拓扑数据读取失败: {e}")
    return {
        "status": "ok",
        "meta": data.get("_meta", {}),
        "nodes": data.get("nodes", {}),
        "edges": data.get("edges", {}),
        "eq_to_stations": data.get("eq_to_stations", {}),
        "station_to_eq": data.get("station_to_eq", {}),
        "station_fields": data.get("station_fields", {}),
        "valid_station_ids": data.get("valid_station_ids", []),
        "valid_equipment_ids": data.get("valid_equipment_ids", []),
        "valid_material_ids": data.get("valid_material_ids", []),
        "valid_product_ids": data.get("valid_product_ids", []),
        "valid_error_ids": data.get("valid_error_ids", []),
    }


# ============================================================
# 设备清单（列表信息）
# ============================================================

# 拓扑 JSON 中的节点类别（支持单复数别名）
_CATEGORY_ALIASES = {
    "station": "stations", "stations": "stations",
    "equipment": "equipment", "device": "equipment", "devices": "equipment",
    "auxiliary": "auxiliary", "aux": "auxiliary", "area": "auxiliary",
    "material": "materials", "materials": "materials",
    "product": "products", "products": "products",
    "error": "errors", "errors": "errors", "defect": "errors",
}
# 返回字段白名单
_DEVICE_FIELD_WHITELIST = {"id", "name", "category", "type", "measurement", "mqtt_topic"}


@router.get("/devices")
def foam_devices_list(
    category: Optional[str] = Query(
        None,
        description="按类别过滤，逗号分隔可多选：station/equipment/auxiliary/material/product/error",
    ),
    fields: Optional[str] = Query(
        None,
        description="返回字段（逗号分隔）：id/name/category/type/measurement/mqtt_topic，默认 id,name",
    ),
    keyword: Optional[str] = Query(None, description="按设备号(ID)或名称模糊过滤，大小写不敏感"),
) -> Dict[str, Any]:
    """获取发泡线所有设备/工位/物料/产品节点清单（设备号、名称、ID 等列表信息）。

    - 默认返回每个节点的 `id` 与 `name`，可通过 `fields` 选择更多字段
    - 支持按 `category` 过滤、按 `keyword` 模糊搜索
    """
    try:
        data = _load_topology_json(FOAM_LINE)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拓扑数据读取失败: {e}")

    # 类别过滤（支持单复数别名）
    selected_cats: Optional[Set[str]] = None
    if category:
        raw_cats = [c.strip().lower() for c in category.split(",") if c.strip()]
        selected_cats = set()
        unknown: List[str] = []
        for c in raw_cats:
            resolved = _CATEGORY_ALIASES.get(c)
            if resolved is None:
                unknown.append(c)
            else:
                selected_cats.add(resolved)
        if unknown:
            raise HTTPException(
                status_code=400,
                detail=f"未知类别: {unknown}，可选: {sorted(set(_CATEGORY_ALIASES.values()))}",
            )

    # 返回字段选择
    out_fields: List[str] = ["id", "name"]
    if fields:
        out_fields = [f.strip().lower() for f in fields.split(",") if f.strip()]
        unknown_fields = [f for f in out_fields if f not in _DEVICE_FIELD_WHITELIST]
        if unknown_fields:
            raise HTTPException(
                status_code=400,
                detail=f"未知字段: {unknown_fields}，可选: {sorted(_DEVICE_FIELD_WHITELIST)}",
            )

    devices: List[Dict[str, Any]] = []
    by_category: Dict[str, int] = {}
    nodes = data.get("nodes", {})
    for cat, cat_nodes in nodes.items():
        if selected_cats is not None and cat not in selected_cats:
            continue
        for nid, info in cat_nodes.items():
            name = info.get("name", nid)
            if keyword:
                kw = keyword.strip().lower()
                if kw and kw not in nid.lower() and kw not in name.lower():
                    continue
            item = {
                "id": nid,
                "name": name,
                "category": cat,
                "type": info.get("type") or info.get("category") or cat,
                "measurement": info.get("measurement"),
                "mqtt_topic": info.get("mqtt_topic"),
            }
            by_category[cat] = by_category.get(cat, 0) + 1
            devices.append({k: item[k] for k in out_fields})
    return {
        "status": "ok",
        "count": len(devices),
        "devices": devices,
        # ── 丰富字段：分类汇总 ──
        "summary": {
            "by_category": by_category,
            "n_categories": len(by_category),
        },
    }


# ============================================================
# 整线总览
# ============================================================

@router.get("/overview")
def foam_line_overview(
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h，如 5m/30m/1h/8h/24h）"),
) -> Dict[str, Any]:
    """发泡线整线总览。

    汇总三台设备（HK1/HK2/LOOP）的实时数据：
      - production: 各机累计浇筑数 / 当日总产出 / 空浇次数与空浇率
      - quality:    平均重量偏差 / 模具温度超差计数
      - process:    混合头温度（ISO/POLY）最新值
      - alarms:     三设备当前状态与报警码
    """
    sq = get_device_query(FOAM_LINE)
    topo = get_topo(FOAM_LINE)

    # ── 最新值（HK1 / HK2 / LOOP） ──
    latest_all: Dict[str, Dict[str, Any]] = {}
    latest_time: Optional[str] = None
    for dev in FOAM_DEVICES:
        records = sq.query_device_latest(dev, lookback)
        if records and isinstance(records[0], dict) and records[0].get("error"):
            raise HTTPException(status_code=502, detail=records[0]["error"])
        vals, ts = _latest_values(records)
        latest_all[dev] = vals
        if ts and (latest_time is None or ts > latest_time):
            latest_time = ts

    hk1 = latest_all["HK1"]
    hk2 = latest_all["HK2"]
    loop = latest_all["LOOP"]

    # ── 空浇统计（HK1 有 unplanned_empty_pour 信号点） ──
    empty_pour_count = 0
    pour_slots = 0
    hk1_records = sq.query_device_timerange("HK1", f"-{lookback}", None, None, 20000)
    if not (hk1_records and isinstance(hk1_records[0], dict) and hk1_records[0].get("error")):
        for r in hk1_records:
            if r.get("_field") == "unplanned_empty_pour":
                pour_slots += 1
                try:
                    if float(r.get("_value", 0)) > 0:
                        empty_pour_count += 1
                except (TypeError, ValueError):
                    pass

    # ── 平均重量偏差（窗口聚合 mean） ──
    def _mean_field(dev: str, field: str) -> Optional[float]:
        records = sq.query_device_aggregate(
            dev, f"-{lookback}", None, lookback, "mean", [field]
        )
        if records and isinstance(records[0], dict) and records[0].get("error"):
            return None
        for r in records:
            if r.get("_field") == field:
                try:
                    return round(float(r.get("_value")), 3)
                except (TypeError, ValueError):
                    return None
        return None

    # ── 运行状态归一化 ──
    def _status_of(dev: str, vals: Dict[str, Any]) -> Dict[str, Any]:
        st = str(vals.get("status") or "").strip().upper()
        ac = vals.get("alarm_code")
        label = {"RUNNING": "运行中", "ALARM": "报警", "WAITING": "等待",
                 "IDLE": "空闲", "UNKNOWN": "未知"}
        if st not in label:
            st = "UNKNOWN"
        if st == "UNKNOWN" and ac not in (None, "", 0, "0"):
            st = "ALARM"
        return {"device_id": dev, "name": topo.get_name(dev), "status": st,
                "status_label": label.get(st, st), "alarm_code": ac}

    empty_pour_rate = None
    if pour_slots > 0:
        empty_pour_rate = round(empty_pour_count / pour_slots * 100, 2)

    return {
        "status": "ok",
        "lookback": lookback,
        "latest_time": latest_time,
        "production": {
            "hk1_pour_count": hk1.get("pour_count"),
            "hk2_pour_count": hk2.get("pour_count"),
            "total_pours": None if hk1.get("pour_count") is None or hk2.get("pour_count") is None
            else hk1["pour_count"] + hk2["pour_count"],
            "loop_parts_out": loop.get("parts_out"),
            "total_output_today": loop.get("total_output_today"),
            "empty_pour_count": empty_pour_count,
            "empty_pour_slots": pour_slots,
            "empty_pour_rate_pct": empty_pour_rate,
        },
        "quality": {
            "avg_weight_deviation_g": {
                "HK1": _mean_field("HK1", "weight_deviation_g"),
                "HK2": _mean_field("HK2", "weight_deviation_g"),
            },
            "mold_temp_exceed_count": loop.get("mold_temp_exceed_count"),
        },
        "process": {
            "hk1_iso_mixhead_temp_c": hk1.get("iso1_mixhead_temp_c"),
            "hk1_poly_mixhead_temp_c": hk1.get("poly1_mixhead_temp_c"),
            "hk2_iso_mixhead_temp_c": hk2.get("iso1_mixhead_temp_c"),
            "hk2_poly_mixhead_temp_c": hk2.get("poly1_mixhead_temp_c"),
            "loop_line_speed_m_min": loop.get("line_speed_m_min"),
        },
        "alarms": [_status_of(d, latest_all[d]) for d in FOAM_DEVICES],
    }


# ============================================================
# InfluxDB 时序查询
# ============================================================

@router.get("/devices/{device_id}/latest")
def foam_device_latest(
    device_id: str,
    lookback: str = Query("5m", description="回溯窗口（默认 5 分钟）"),
) -> Dict[str, Any]:
    """设备最新一条实时数据（HK1 / HK2 / LOOP）。"""
    nid, line = _resolve_device(device_id, FOAM_LINE)
    topo = get_topo(line)
    records = get_device_query(line).query_device_latest(nid, lookback)
    _raise_if_query_error(records, nid)

    latest_values, latest_time = _latest_values(records)

    # ── 运行状态归一化 ──
    run_status = str(latest_values.get("status") or "").strip().upper()
    alarm_code = latest_values.get("alarm_code")
    if run_status not in ("RUNNING", "ALARM", "WAITING", "IDLE"):
        run_status = "UNKNOWN"
    if run_status == "UNKNOWN" and _record_has_alarm({"alarm_code": alarm_code}):
        run_status = "ALARM"
    run_status_label = {
        "RUNNING": "运行中", "ALARM": "报警", "WAITING": "等待",
        "IDLE": "空闲", "UNKNOWN": "未知",
    }
    return {
        "status": "ok",
        "device_id": nid,
        "device_name": topo.get_name(nid),
        "lookback": lookback,
        "count": len(records),
        "records": records,
        # ── 丰富字段 ──
        "latest_values": {k: v for k, v in latest_values.items()
                          if k not in ("status", "alarm_code")},
        "latest_time": latest_time,
        "run_status": run_status,
        "run_status_label": run_status_label.get(run_status, run_status),
        "alarm_code": alarm_code,
        "n_fields": sum(1 for k in latest_values if k not in ("status", "alarm_code")),
    }


@router.get("/devices/{device_id}/data")
def foam_device_data(
    device_id: str,
    start: str = Query("-24h", description="起始时间（InfluxDB 格式，如 -24h / 2026-08-21T00:00:00Z）"),
    end: Optional[str] = Query(None, description="结束时间（默认 now）"),
    fields: Optional[str] = Query(None, description="限定字段（逗号分隔）"),
    limit: int = Query(5000, ge=1, le=100000, description="最大记录数"),
) -> Dict[str, Any]:
    """按时间范围查询设备原始时序数据（HK1 / HK2 / LOOP）。"""
    nid, line = _resolve_device(device_id, FOAM_LINE)
    topo = get_topo(line)
    records = get_device_query(line).query_device_timerange(
        nid, start, end, _split_fields(fields), limit
    )
    _raise_if_query_error(records, nid)
    # Flux limit(n) 是按 tag 系列分别截断，这里再全局截断，
    # 保证接口语义（limit = 最大记录数）
    records = records[:limit]

    # ── 丰富字段：数值字段统计（count/min/max/mean/sum） ──
    field_summary: Dict[str, Any] = {}
    for r in records:
        field = r.get("_field")
        v = r.get("_value")
        if field is None or not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        s = field_summary.setdefault(field, {
            "count": 0, "min": None, "max": None, "sum": 0.0, "mean": None,
        })
        s["count"] += 1
        s["sum"] += v
        s["min"] = v if s["min"] is None else min(s["min"], v)
        s["max"] = v if s["max"] is None else max(s["max"], v)
    for f, s in field_summary.items():
        s["sum"] = round(s["sum"], 4)
        s["mean"] = round(s["sum"] / s["count"], 4) if s["count"] else None
        s["min"] = round(s["min"], 4) if isinstance(s["min"], (int, float)) else s["min"]
        s["max"] = round(s["max"], 4) if isinstance(s["max"], (int, float)) else s["max"]

    return {
        "status": "ok",
        "device_id": nid,
        "device_name": topo.get_name(nid),
        "start": start,
        "end": end or "now",
        "count": len(records),
        "records": records,
        # ── 丰富字段 ──
        "field_summary": field_summary,
        "n_fields": len(field_summary),
    }


# ============================================================
# 产线专项端点
# ============================================================

@router.get("/molds/temps")
def foam_mold_temps(
    lookback: str = Query("5m", description="回溯窗口（默认 5 分钟）"),
) -> Dict[str, Any]:
    """模具温度（LOOP 干部环形线 40 个模架）。

    返回每个模架的设定/实际温度、超差计数、整线温度 min/max/mean。
    """
    records = get_device_query(FOAM_LINE).query_device_latest("LOOP", lookback)
    _raise_if_query_error(records, "LOOP")

    molds_map: Dict[int, Dict[str, Any]] = {}
    exceed_count: Optional[Any] = None
    exceed_key = ""
    for r in records:
        field = str(r.get("_field") or "")
        ts_key = str(r.get("_time") or "")
        if field == "mold_temp_exceed_count":
            if ts_key > exceed_key:
                exceed_key = ts_key
                exceed_count = r.get("_value")
            continue
        # mold01_actual_temp_c / mold01_set_temp_c 形式
        if not field.startswith("mold") or not field.endswith("_temp_c"):
            continue
        try:
            idx = int(field[4:].split("_", 1)[0])  # 去掉 "mold" 前缀，取首个下划线前的序号
        except ValueError:
            continue
        key = "set" if "_set_temp_c" in field else "actual"
        entry = molds_map.setdefault(
            idx, {"mold_no": idx, "set_temp_c": None, "actual_temp_c": None,
                  "_set_ts": "", "_actual_ts": ""}
        )
        ts_slot = f"_{key}_ts"
        if ts_key >= entry[ts_slot]:
            entry[ts_slot] = ts_key
            entry[f"{key}_temp_c"] = r.get("_value")

    molds = list(molds_map.values())
    for m in molds:
        m.pop("_set_ts", None)
        m.pop("_actual_ts", None)
    molds.sort(key=lambda m: m["mold_no"])
    actuals = [m["actual_temp_c"] for m in molds
               if isinstance(m["actual_temp_c"], (int, float))]
    summary: Dict[str, Any] = {
        "n_molds": len(molds),
        "mold_temp_exceed_count": exceed_count,
        "min_actual_temp_c": round(min(actuals), 2) if actuals else None,
        "max_actual_temp_c": round(max(actuals), 2) if actuals else None,
        "mean_actual_temp_c": round(sum(actuals) / len(actuals), 2) if actuals else None,
    }
    return {"status": "ok", "lookback": lookback, "summary": summary, "molds": molds}


@router.get("/pouring/weight-deviation")
def foam_pouring_weight_deviation(
    device_id: str = Query("HK1", description="浇筑设备：HK1 / HK2（逗号分隔可查多台）"),
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h）"),
) -> Dict[str, Any]:
    """浇筑重量偏差统计（HK1/HK2）。

    返回每台设备窗口内 weight_deviation_g 的记录数、均值、min/max，
    以及最新一次的设定/实际浇筑重量。
    """
    raw_ids = [d.strip().upper() for d in device_id.split(",") if d.strip()]
    sq = get_device_query(FOAM_LINE)
    topo = get_topo(FOAM_LINE)
    result: Dict[str, Any] = {}
    for rid in raw_ids:
        if rid not in ("HK1", "HK2"):
            result[rid] = {"error": f"不支持的浇筑设备: '{rid}'，可选: HK1, HK2"}
            continue
        records = sq.query_device_timerange(
            rid, f"-{lookback}", None, ["weight_deviation_g", "pour_actual_weight_kg",
                                         "pour_set_weight_kg"], 20000
        )
        if records and isinstance(records[0], dict) and records[0].get("error"):
            result[rid] = {"error": records[0]["error"]}
            continue

        devs: List[float] = []
        latest_pour: Dict[str, Any] = {}
        pour_ts: Dict[str, str] = {}
        latest_time: Optional[str] = None
        for r in records:
            field = r.get("_field")
            v = r.get("_value")
            if field == "weight_deviation_g" and isinstance(v, (int, float)):
                devs.append(float(v))
                continue
            if field in ("pour_actual_weight_kg", "pour_set_weight_kg"):
                key = str(r.get("_time") or "")
                if field not in pour_ts or key >= pour_ts[field]:
                    pour_ts[field] = key
                    latest_pour[field] = v
                if latest_time is None or key > latest_time:
                    latest_time = key
        result[rid] = {
            "device_id": rid,
            "device_name": topo.get_name(rid),
            "n_samples": len(devs),
            "mean_deviation_g": round(sum(devs) / len(devs), 3) if devs else None,
            "min_deviation_g": round(min(devs), 3) if devs else None,
            "max_deviation_g": round(max(devs), 3) if devs else None,
            "latest_pour": latest_pour,
            "latest_time": latest_time,
        }
    return {"status": "ok", "lookback": lookback, "data": result}


@router.get("/mixhead/temps")
def foam_mixhead_temps(
    device_id: str = Query("HK1", description="浇筑设备：HK1 / HK2（逗号分隔可查多台）"),
    lookback: str = Query("5m", description="回溯窗口（默认 5 分钟）"),
) -> Dict[str, Any]:
    """混合头温度（HK1/HK2 的 ISO/POLY 混合头）。

    返回每台设备最新 ISO1/ISO2/POLY1-4 混合头温度。
    """
    raw_ids = [d.strip().upper() for d in device_id.split(",") if d.strip()]
    sq = get_device_query(FOAM_LINE)
    topo = get_topo(FOAM_LINE)
    result: Dict[str, Any] = {}
    for rid in raw_ids:
        if rid not in ("HK1", "HK2"):
            result[rid] = {"error": f"不支持的浇筑设备: '{rid}'，可选: HK1, HK2"}
            continue
        records = sq.query_device_latest(rid, lookback)
        if records and isinstance(records[0], dict) and records[0].get("error"):
            result[rid] = {"error": records[0]["error"]}
            continue
        temps: Dict[str, Any] = {}
        temp_ts: Dict[str, str] = {}
        latest_time: Optional[str] = None
        for r in records:
            field = str(r.get("_field") or "")
            if field.endswith("_mixhead_temp_c"):
                key = str(r.get("_time") or "")
                if field not in temp_ts or key >= temp_ts[field]:
                    temp_ts[field] = key
                    temps[field] = r.get("_value")
                if latest_time is None or key > latest_time:
                    latest_time = key
        result[rid] = {
            "device_id": rid,
            "device_name": topo.get_name(rid),
            "latest_time": latest_time,
            "temps": temps,
        }
    return {"status": "ok", "lookback": lookback, "data": result}


@router.get("/alarms")
def foam_alarms(
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h）"),
) -> Dict[str, Any]:
    """报警总览（HK1/HK2/LOOP）。

    返回每台设备当前报警码/状态，以及窗口内报警记录次数（alarm_code != 0）。
    """
    sq = get_device_query(FOAM_LINE)
    topo = get_topo(FOAM_LINE)

    label = {"RUNNING": "运行中", "ALARM": "报警", "WAITING": "等待",
             "IDLE": "空闲", "UNKNOWN": "未知"}
    devices: List[Dict[str, Any]] = []
    for dev in FOAM_DEVICES:
        latest_records = sq.query_device_latest(dev, lookback)
        if latest_records and isinstance(latest_records[0], dict) and latest_records[0].get("error"):
            raise HTTPException(status_code=502, detail=latest_records[0]["error"])
        latest, latest_time = _latest_values(latest_records)

        # 窗口内报警记录次数（按 alarm_code != 0 的记录计）
        alarm_count = 0
        window_records = sq.query_device_timerange(dev, f"-{lookback}", None, None, 20000)
        if not (window_records and isinstance(window_records[0], dict) and window_records[0].get("error")):
            for r in window_records:
                if _record_has_alarm(r):
                    alarm_count += 1

        st = str(latest.get("status") or "").strip().upper()
        if st not in label:
            st = "UNKNOWN"
        ac = latest.get("alarm_code")
        if st == "UNKNOWN" and ac not in (None, "", 0, "0"):
            st = "ALARM"
        devices.append({
            "device_id": dev,
            "device_name": topo.get_name(dev),
            "status": st,
            "status_label": label.get(st, st),
            "alarm_code": ac,
            "alarm_records_in_window": alarm_count,
            "latest_time": latest_time,
        })

    active = [d for d in devices if d["status"] == "ALARM"]
    return {
        "status": "ok",
        "lookback": lookback,
        "line_status": "ALARM" if active else ("UNKNOWN" if all(
            d["status"] == "UNKNOWN" for d in devices) else "NORMAL"),
        "active_alarm_devices": active,
        "devices": devices,
    }


# ============================================================
# 统计指标（整线统计，复用 SeatStatsCalculator）
# ============================================================

@router.get("/stats")
def foam_line_stats(
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h，如 5m/30m/1h/8h/24h）"),
) -> Dict[str, Any]:
    """发泡线整线统计总览（复用 SeatStatsCalculator）。

    返回 line（汇总指标）、stations（LOOP 工位统计）、daily（当日产量与目标达成率）。
    """
    result = get_stats(FOAM_LINE).compute_line_overview(lookback)
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])
    result["line_name"] = "延锋座椅发泡线"
    return result
