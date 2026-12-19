#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
汽车座椅产线 — REST API 路由
============================
面向座椅产线（默认工位 FS01-FS11 / 辅助区 A01-A03 / 设备 EQ01-EQ05；
第二排骨架线 ST00-ST90 / 设备 EQ-R10~R90）的数据查询接口：

  1) 拓扑查询：根据设备号获取上下游节点编号、设备↔工位关联、物料/返修/缺陷关系
  2) 设备清单：获取所有设备号/设备名称/ID 列表（支持类别、关键字过滤与字段选择）
  3) 时序查询：根据设备号返回 InfluxDB 原始数据、窗口聚合、最新状态、综合摘要

多产线支持：所有端点均可通过 `?line=` 指定产线
  - seat_line  （默认）座椅焊装产线 → bucket seat_line_data / seat_line_topology.json
  - seat_rail            第二排座椅骨架装配线 → bucket seat_rail_line_data / seat_rail_topology.json

端点前缀: /api/seat/*

拓扑:
  GET  /api/seat/topology                        全量拓扑（节点 + 边）
  GET  /api/seat/topology/devices                所有工位/设备清单（含名称/类型）
  GET  /api/seat/topology/{device_id}            单设备完整摘要（上下游/设备/物料/返修）
  GET  /api/seat/topology/{device_id}/neighbors  直接上下游邻居
  GET  /api/seat/topology/{device_id}/upstream   上游链路（depth 层，-1=追溯到源头）
  GET  /api/seat/topology/{device_id}/downstream 下游链路（depth 层，-1=追溯到底）

设备清单:
  GET  /api/seat/devices                         所有设备号/名称/ID 列表（category/keyword/fields 过滤）

InfluxDB 时序:
  GET  /api/seat/devices/batch                   批量查询多设备（ids 逗号分隔）
  GET  /api/seat/devices/{device_id}             设备综合摘要（最新值+统计+拓扑）
  GET  /api/seat/devices/{device_id}/latest      设备最新状态
  GET  /api/seat/devices/{device_id}/data        时间范围原始数据
  GET  /api/seat/devices/{device_id}/aggregate   窗口聚合（mean/sum/max/min/count/last）
  GET  /api/seat/devices/{device_id}/stock       物料库存（A03 原料料架仓储区）

依赖:
  - skills/_shared/seat_topology.py         拓扑遍历（SeatTopology）
  - skills/seat-device-query/scripts/seat_device_query.py  InfluxDB 查询（SeatDeviceQuery）
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/seat", tags=["汽车座椅产线"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5） ──
from core.skill_bridge import (  # noqa: E402
    DEFAULT_LINE,
    LINE_CONFIG,
    SeatDeviceQuery,
    SeatStatsCalculator,
    SeatTopology,
)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 聚合函数白名单（与 seat_device_query.py CLI 保持一致）
_AGG_FNS = {"mean", "sum", "min", "max", "count", "last"}

# ── 单例缓存（按产线名缓存，惰性初始化，不阻塞服务启动） ──
_topo_cache: Dict[str, SeatTopology] = {}
_query_cache: Dict[str, SeatDeviceQuery] = {}
_stats_cache: Dict[str, SeatStatsCalculator] = {}


def _resolve_line_cfg(line: str) -> Dict[str, str]:
    """解析产线名 → {bucket, topology_path, description}；未知产线抛 400。"""
    try:
        return LINE_CONFIG[line]
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


def get_topo(line: str = DEFAULT_LINE) -> SeatTopology:
    """获取指定产线的 SeatTopology 实例（按产线缓存）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _topo_cache:
        _topo_cache[line] = SeatTopology(topology_path=cfg["topology_path"])
    return _topo_cache[line]


def get_device_query(line: str = DEFAULT_LINE) -> SeatDeviceQuery:
    """获取指定产线的 SeatDeviceQuery 实例（按产线缓存，首次调用时才建 InfluxDB 客户端）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _query_cache:
        _query_cache[line] = SeatDeviceQuery(bucket=cfg["bucket"], topo=get_topo(line))
    return _query_cache[line]


def get_stats(line: str = DEFAULT_LINE) -> SeatStatsCalculator:
    """获取指定产线的 SeatStatsCalculator 实例（按产线缓存，内部复用 topo + device query）。"""
    cfg = _resolve_line_cfg(line)
    if line not in _stats_cache:
        _stats_cache[line] = SeatStatsCalculator(
            bucket=cfg["bucket"], topology_path=cfg["topology_path"]
        )
    return _stats_cache[line]


def _load_topology_json(line: str = DEFAULT_LINE) -> Dict[str, Any]:
    """读取指定产线拓扑 JSON 全量数据。"""
    cfg = _resolve_line_cfg(line)
    with open(cfg["topology_path"], "r", encoding="utf-8") as f:
        return json.load(f)


def _normalize_or_404(device_id: str, line: str = DEFAULT_LINE) -> str:
    """标准化设备 ID；未知 ID 抛出 404（携带已知 ID 列表提示）。"""
    try:
        return get_topo(line).normalize_device_id(device_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


def _resolve_device(device_id: str, line: str = DEFAULT_LINE) -> Tuple[str, str]:
    """跨产线解析设备 ID：优先在指定产线解析，未命中时自动搜索其它产线。

    解决前端不带 line 参数（如 /api/seat/devices/ST10）时 404 的问题：
    ST10 属于 seat_rail 装配线，但默认 line=seat_line 焊装线。

    Returns:
        (normalized_id, resolved_line)

    Raises:
        HTTPException(404): 所有产线均无法解析该设备 ID
    """
    try:
        return get_topo(line).normalize_device_id(device_id), line
    except ValueError:
        pass

    # 自动搜索其它产线（前端无需关心设备属于哪条产线）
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


def _discover_numeric_fields(
    device_id: str,
    line: str = DEFAULT_LINE,
    start: Optional[str] = None,
    end: Optional[str] = None,
    lookback: str = "24h",
) -> List[str]:
    """探测设备的数值型字段列表（用于聚合自动降级）。

    默认取最近 24h（模拟时钟落后于真实时间，1h 窗口常查不到数据导致降级失效），
    可传入与失败查询相同的时间范围以保证探测窗口覆盖数据。
    """
    records = (
        get_device_query(line).query_device_timerange(device_id, start, end, limit=2000)
        if start
        else get_device_query(line).query_device_latest(device_id, lookback)
    )
    fields: List[str] = []
    for r in records:
        if isinstance(r.get("_value"), (int, float)) and r.get("_field") not in fields:
            fields.append(r["_field"])
    return fields


# ============================================================
# 拓扑查询
# ============================================================

@router.get("/topology")
def seat_topology_full(
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """全量产线拓扑：节点、各关系边、有效 ID 列表（只读原始图谱）。"""
    try:
        data = _load_topology_json(line)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拓扑数据读取失败: {e}")
    return {
        "status": "ok",
        "meta": data.get("_meta", {}),
        "nodes": data.get("nodes", {}),
        "edges": data.get("edges", {}),
        "eq_to_stations": data.get("eq_to_stations", {}),
        "station_to_eq": data.get("station_to_eq", {}),
        "valid_station_ids": data.get("valid_station_ids", []),
        "valid_equipment_ids": data.get("valid_equipment_ids", []),
        "valid_material_ids": data.get("valid_material_ids", []),
        "valid_product_ids": data.get("valid_product_ids", []),
        "valid_error_ids": data.get("valid_error_ids", []),
    }


@router.get("/topology/devices")
def seat_topology_devices(
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """所有工位/辅助区/设备清单（含名称、类型、InfluxDB measurement、MQTT topic）。"""
    try:
        data = _load_topology_json(line)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"拓扑数据读取失败: {e}")

    devices: List[Dict[str, Any]] = []
    nodes = data.get("nodes", {})
    for cat, cat_nodes in nodes.items():
        for nid, info in cat_nodes.items():
            devices.append({
                "id": nid,
                "name": info.get("name", nid),
                "category": cat,
                "type": info.get("type") or info.get("category") or cat,
                "measurement": info.get("measurement"),
                "mqtt_topic": info.get("mqtt_topic"),
            })
    return {"status": "ok", "count": len(devices), "devices": devices}


def _station_neighbors(topo: SeatTopology, nid: str) -> Dict[str, List[str]]:
    """工位/辅助区的直接上下游邻居。"""
    return topo.get_neighbors(nid)


def _equipment_neighbors(topo: SeatTopology, nid: str) -> Dict[str, Any]:
    """设备的邻居：展开到其安装工位，返回每个工位的邻居 + 去重汇总。"""
    stations = topo.get_station_for_eq(nid)
    up, down = [], []
    detail = []
    for s in stations:
        nb = topo.get_neighbors(s)
        detail.append({"station": s, "name": topo.get_name(s), **nb})
        for u in nb["upstream"]:
            if u not in up:
                up.append(u)
        for d in nb["downstream"]:
            if d not in down:
                down.append(d)
    return {"stations": detail, "upstream": up, "downstream": down}


@router.get("/topology/{device_id}")
def seat_topology_device(
    device_id: str,
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """单设备完整拓扑摘要：上下游、设备关联、物料、返修、缺陷、关键字段。"""
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    try:
        summary = topo.summary(nid)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"status": "ok", "data": summary}


@router.get("/topology/{device_id}/neighbors")
def seat_topology_neighbors(
    device_id: str,
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """直接上下游邻居（depth=1）。

    - 工位/辅助区：返回直接上游、直接下游
    - 设备（EQxx）：展开到其安装工位，返回各工位邻居 + 汇总
    """
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    result: Dict[str, Any] = {
        "device_id": nid,
        "name": topo.get_name(nid),
        "is_station": topo.is_station(nid),
        "is_equipment": topo.is_equipment(nid),
    }
    if topo.is_equipment(nid):
        result.update(_equipment_neighbors(topo, nid))
    else:
        result.update(_station_neighbors(topo, nid))
    return {"status": "ok", "data": result}


@router.get("/topology/{device_id}/upstream")
def seat_topology_upstream(
    device_id: str,
    depth: int = Query(1, ge=-1, description="追溯层数：1=直接上游，2=前两层，-1=追溯到源头（含物料/返修来源）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """上游设备节点编号链路。

    设备（EQxx）会自动展开到其安装工位后再追溯上游。
    """
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    stations: List[str]
    if topo.is_equipment(nid):
        stations = topo.get_station_for_eq(nid)
    else:
        stations = [nid]

    result: Dict[str, Any] = {
        "device_id": nid,
        "name": topo.get_name(nid),
        "depth": depth,
        "upstream": [],
    }
    seen: List[str] = []
    per_station: List[Dict[str, Any]] = []
    for s in stations:
        chain = topo.get_upstream(s, depth)
        per_station.append({"station": s, "upstream": chain})
        for c in chain:
            if c not in seen:
                seen.append(c)
    result["upstream"] = seen
    result["detail_by_station"] = per_station
    return {"status": "ok", "data": result}


@router.get("/topology/{device_id}/downstream")
def seat_topology_downstream(
    device_id: str,
    depth: int = Query(1, ge=-1, description="追溯层数：1=直接下游，2=后两层，-1=追溯到底（含缺陷/返修去向）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """下游设备节点编号链路。

    设备（EQxx）会自动展开到其安装工位后再追溯下游。
    """
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    stations: List[str]
    if topo.is_equipment(nid):
        stations = topo.get_station_for_eq(nid)
    else:
        stations = [nid]

    result: Dict[str, Any] = {
        "device_id": nid,
        "name": topo.get_name(nid),
        "depth": depth,
        "downstream": [],
    }
    seen: List[str] = []
    per_station: List[Dict[str, Any]] = []
    for s in stations:
        chain = topo.get_downstream(s, depth)
        per_station.append({"station": s, "downstream": chain})
        for c in chain:
            if c not in seen:
                seen.append(c)
    result["downstream"] = seen
    result["detail_by_station"] = per_station
    return {"status": "ok", "data": result}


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
def seat_devices_list(
    category: Optional[str] = Query(
        None,
        description="按类别过滤，逗号分隔可多选：station/equipment/auxiliary/material/product/error",
    ),
    fields: Optional[str] = Query(
        None,
        description="返回字段（逗号分隔）：id/name/category/type/measurement/mqtt_topic，默认 id,name",
    ),
    keyword: Optional[str] = Query(None, description="按设备号(ID)或名称模糊过滤，大小写不敏感"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """获取所有设备/工位/物料/产品等节点清单（设备号、名称、ID 等列表信息）。

    - 默认返回每个节点的 `id` 与 `name`，可通过 `fields` 选择更多字段
    - 支持按 `category` 过滤、按 `keyword` 模糊搜索
    """
    try:
        data = _load_topology_json(line)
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
# InfluxDB 时序查询
# ============================================================

@router.get("/devices/batch")
def seat_devices_batch(
    ids: str = Query(..., description="逗号分隔的设备/工位 ID，如 FS02,FS03,A03"),
    start: str = Query("-24h", description="起始时间（InfluxDB 格式，如 -24h / 2026-07-31T00:00:00Z）"),
    end: Optional[str] = Query(None, description="结束时间（默认 now）"),
    fields: Optional[str] = Query(None, description="限定字段（逗号分隔）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """批量查询多个设备的原始时序数据（设备级并行，单设备失败不影响整体）。"""
    raw_ids = [i.strip() for i in ids.split(",") if i.strip()]
    if not raw_ids:
        raise HTTPException(status_code=400, detail="ids 不能为空")
    if len(raw_ids) > 20:
        raise HTTPException(status_code=400, detail="单次最多查询 20 个设备")

    topo = get_topo(line)
    sq = get_device_query(line)
    field_list = _split_fields(fields)

    result: Dict[str, Any] = {}
    for rid in raw_ids:
        try:
            nid, rid_line = _resolve_device(rid, line)
        except HTTPException as e:
            result[rid] = {"error": e.detail}
            continue
        # 跨产线解析命中其它产线时，使用该产线的 query/topo
        if rid_line != line:
            topo = get_topo(rid_line)
            sq = get_device_query(rid_line)
        records = sq.query_device_timerange(nid, start, end, field_list)
        if records and isinstance(records[0], dict) and records[0].get("error"):
            result[nid] = {"error": records[0]["error"]}
        else:
            result[nid] = {
                "device_id": nid,
                "device_name": topo.get_name(nid),
                "count": len(records),
                "records": records,
            }
    return {"status": "ok", "start": start, "end": end or "now", "data": result}


@router.get("/devices/{device_id}")
def seat_device_summary(
    device_id: str,
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """设备综合摘要：最新各字段值 + 数据点数量 + 拓扑关系。"""
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    summary = get_device_query(line).query_station_summary(nid, lookback)
    if "error" in summary:
        raise HTTPException(status_code=502, detail=str(summary["error"]))
    summary["device_name"] = topo.get_name(nid)
    return {"status": "ok", "data": summary}


@router.get("/devices/{device_id}/latest")
def seat_device_latest(
    device_id: str,
    lookback: str = Query("5m", description="回溯窗口（默认 5 分钟）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """设备最新一条实时数据。"""
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    records = get_device_query(line).query_device_latest(nid, lookback)
    _raise_if_query_error(records, nid)

    # ── 丰富字段：最新值字典 / 最新时间 / 运行状态归一化 ──
    latest_values: Dict[str, Any] = {}
    latest_time: Optional[str] = None
    run_status: str = "UNKNOWN"
    alarm_code: Any = None
    for r in records:
        field = r.get("_field")
        if field:
            latest_values[field] = r.get("_value")
        ts = r.get("_time")
        if ts and (latest_time is None or str(ts) > latest_time):
            latest_time = str(ts)
        st = str(r.get("status") or "").upper()
        if st in ("RUNNING", "ALARM", "WAITING", "IDLE"):
            run_status = st
        ac = r.get("alarm_code")
        if ac not in (None, "", 0, "0"):
            alarm_code = ac
    if run_status == "UNKNOWN" and alarm_code not in (None, ""):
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
        "latest_values": latest_values,
        "latest_time": latest_time,
        "run_status": run_status,
        "run_status_label": run_status_label.get(run_status, run_status),
        "alarm_code": alarm_code,
        "n_fields": len(latest_values),
    }


@router.get("/devices/{device_id}/data")
def seat_device_data(
    device_id: str,
    start: str = Query("-24h", description="起始时间（InfluxDB 格式，如 -24h / 2026-07-31T00:00:00Z）"),
    end: Optional[str] = Query(None, description="结束时间（默认 now）"),
    fields: Optional[str] = Query(None, description="限定字段（逗号分隔）"),
    limit: int = Query(5000, ge=1, le=100000, description="最大记录数"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """按时间范围查询设备原始时序数据。"""
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    records = get_device_query(line).query_device_timerange(
        nid, start, end, _split_fields(fields), limit
    )
    _raise_if_query_error(records, nid)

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


@router.get("/devices/{device_id}/aggregate")
def seat_device_aggregate(
    device_id: str,
    start: str = Query("-24h", description="起始时间（InfluxDB 格式）"),
    end: Optional[str] = Query(None, description="结束时间（默认 now）"),
    window: str = Query("5m", description="聚合窗口（如 5m / 1h）"),
    fn: str = Query("mean", description="聚合函数：mean/sum/max/min/count/last"),
    fields: Optional[str] = Query(None, description="限定字段（逗号分隔）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """按窗口聚合设备时序数据（如 5 分钟均值）。"""
    if fn not in _AGG_FNS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的聚合函数: {fn}，可选: {sorted(_AGG_FNS)}",
        )
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    sq = get_device_query(line)
    field_list = _split_fields(fields)
    records = sq.query_device_aggregate(nid, start, end, window, fn, field_list)

    # 自动降级：聚合因混入字符串字段（如 datetime）失败且未指定 fields 时，
    # 探测数值字段后仅对数值字段重试聚合。
    fallback_used = False
    numeric: Optional[List[str]] = None
    if records and isinstance(records[0], dict) and records[0].get("error") and not field_list:
        numeric = _discover_numeric_fields(nid, line, start=start, end=end)
        if numeric:
            records = sq.query_device_aggregate(nid, start, end, window, fn, numeric)
            fallback_used = True
    _raise_if_query_error(records, nid)
    return {
        "status": "ok",
        "device_id": nid,
        "device_name": topo.get_name(nid),
        "start": start,
        "end": end or "now",
        "window": window,
        "fn": fn,
        "fallback_numeric_fields": numeric if fallback_used else None,
        "count": len(records),
        "records": records,
    }


@router.get("/devices/{device_id}/stock")
def seat_device_stock(
    device_id: str = "A03",
    lookback: str = Query("10m", description="回溯窗口（默认 10 分钟）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """物料库存当前状态（默认 A03 原料料架仓储区）。

    仅返回字段名包含 _stock 的库存字段。
    """
    nid, line = _resolve_device(device_id, line)
    topo = get_topo(line)
    records = get_device_query(line).query_device_latest(nid, lookback)
    _raise_if_query_error(records, nid)

    stock: Dict[str, Any] = {}
    for r in records:
        field = r.get("_field", "")
        if "_stock" in field:
            stock[field] = r.get("_value")
    return {
        "status": "ok",
        "device_id": nid,
        "device_name": topo.get_name(nid),
        "lookback": lookback,
        "count": len(stock),
        "stock": stock,
    }


# ============================================================
# 统计指标（累计产出 / 不良率 / WIP / OEE / 低库存报警）


@router.get("/devices/{device_id}/stats")
def seat_device_stats(
    device_id: str,
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h，如 5m/30m/1h/8h/24h）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """单设备统计指标。

    - 设备 ID（EQxx）自动展开到其下的所有工位，返回 stations + summary
    - 工位 ID（FSxx / Axx）返回单工位实时统计
    - 指标: 累计产出、累计不良、不良率、WIP、OEE(可用率×性能率×良品率)、低库存报警
    """
    nid, line = _resolve_device(device_id, line)
    result = get_stats(line).compute_device_stats(nid, lookback)
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])
    return {"status": "ok", "data": result}


@router.get("/line/stats")
def seat_line_stats(
    lookback: str = Query("1h", description="统计回溯窗口（默认 1h，如 5m/30m/1h/8h/24h）"),
    line: str = Query(DEFAULT_LINE, description="产线：seat_line=座椅焊装线, seat_rail=第二排骨架线"),
) -> Dict[str, Any]:
    """整线统计总览（主工艺流工位 + 辅助区）。

    返回 line（汇总指标）、stations（各工位统计）、
    auxiliary（辅助区统计）。
    """
    result = get_stats(line).compute_line_overview(lookback)
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])

    # ── 丰富字段：拓扑 meta（节拍/目标产量）+ 规模信息 ──
    meta: Dict[str, Any] = {}
    try:
        topo_data = _load_topology_json(line)
        meta = topo_data.get("_meta", {}) or {}
    except Exception as e:
        logger.warning("line/stats 读取拓扑 meta 失败(%s): %s", line, e)
    stations = result.get("stations") or []
    auxiliary = result.get("auxiliary") or []
    return {
        "status": "ok",
        "data": result,
        # ── 丰富字段 ──
        "meta": {
            "takt_time_s": meta.get("takt_time_s"),
            "target_daily_output": meta.get("target_daily_output"),
            "target_annual_output": meta.get("target_annual_output"),
            "working_days_per_year": meta.get("working_days_per_year"),
        },
        "station_count": len(stations),
        "auxiliary_count": len(auxiliary),
        "n_alarm_stations": sum(
            1 for s in stations
            if str(s.get("status") or "").upper() == "ALARM"
            or (s.get("alarm_code") not in (None, "", 0, "0"))
        ),
    }
