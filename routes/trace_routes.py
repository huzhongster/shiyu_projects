# -*- coding: utf-8 -*-
"""
追溯管理★ — 单品序列号全链路追溯 REST API
==========================================
覆盖《座椅骨架产线_生产与供应链_全栈技术方案》追溯管理★子节点。

数据来源（动态推导，不改任何现有表）：
  - InfluxDB（seat_rail_line_data bucket）：
      · ST90 卸装工位以 serial_number Tag 发布合格成品记录
        （RAIL-YYYYMMDD-NNNNNN，NNNNN=当日第 N 件下线成品）
      · 产线仿真模型：1 个 slot = 1 件产品，同一 slot 内全部工位
        （ST00~ST90）共享同一 timestamp → 同一 _time
      · 注意：上游工位 sequence = 全局尝试计数器（含 NG 分流件），
        ST90 sequence = 全局合格下线计数器，二者永不相等
  - 追溯逻辑：
      1) 按 serial_number Tag 定位 ST90 下线记录 → 下线时间 T90
      2) 对 ST00~ST80 逐工位查找 _time == T90（同一 slot）的记录
         → 该件在该工位的加工记录（容差 ±1s）
      3) 取同时间戳的全部字段 → 该件在该工位的工艺参数 / 状态 / 报警码 / 检测结论
         （各工位自带 sequence 字段 = 该件的全局尝试号）

序列号规则（与 mqtt_project/producer_seatrail 一致）：
  RAIL-{生产日期YYYYMMDD}-{当日序号6位}  例：RAIL-20260811-000042

端点前缀: /api/trace/*
"""
from __future__ import annotations

import logging
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Query

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/trace", tags=["追溯管理"])

# ── 技能层依赖：统一经 core.skill_bridge（P1-5，后端不再注入 skills 路径） ──
from core.skill_bridge import LINE_CONFIG, SeatDeviceQuery, SeatTopology  # noqa: E402

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 序列号格式（seat_rail 产线）
_SERIAL_RE = re.compile(r"^RAIL-\d{8}-\d{6}$")

# 末端工位（serial_number Tag 所在工位）
_END_STATION = "ST90"


def _parse_time(ts: Any) -> Optional[datetime]:
    """解析 InfluxDB 返回的时间（RFC3339 字符串或 datetime 对象）→ aware datetime。"""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts
    try:
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s)
    except (ValueError, AttributeError, TypeError):
        return None


def _fmt_time(dt: datetime) -> str:
    """datetime → InfluxDB range 可接受的时间字面量。"""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/serial/{serial}", summary="单品序列号全链路追溯")
def trace_serial(
    serial: str,
    line: str = Query("seat_rail", description="产线（仅 seat_rail 支持序列号追溯）"),
    direction: str = Query("forward", description="链路方向：forward（ST00→ST90）/ backward（ST90→ST00）"),
    window_hours: int = Query(4, ge=1, le=24, description="上游工位查询窗口（小时）"),
):
    """按序列号追溯一件成品的完整工艺轨迹。

    - 不支持 seat_line（焊装线无序列号 Tag）→ 400
    - 序列号格式不符 → 400（提示 RAIL-YYYYMMDD-NNNNNN）
    - 序列号在 ST90 不存在 → 404
    - 返回：chain（各工位节点：station/name/time/sequence/params/status/
      alarm_code/inspection_result/found）。上游工位按与 ST90 同一 slot
      的时间戳（±1s）匹配记录；上游 sequence 为全局尝试号，ST90
      sequence 为合格下线号。
    """
    if line != "seat_rail":
        raise HTTPException(
            status_code=400,
            detail=(
                f"产线 '{line}' 不支持序列号追溯（仅 seat_rail 的 ST90 工位发布 "
                "serial_number Tag）。焊装线请使用批次/时间追溯接口。"
            ),
        )
    if not _SERIAL_RE.match(serial or ""):
        raise HTTPException(
            status_code=400,
            detail="序列号格式错误，应为 RAIL-YYYYMMDD-NNNNNN（如 RAIL-20260811-000042）",
        )
    if direction not in ("forward", "backward"):
        raise HTTPException(status_code=400, detail="direction 必须为 forward / backward")

    cfg = LINE_CONFIG["seat_rail"]
    try:
        topo = SeatTopology(topology_path=cfg["topology_path"])
        q = SeatDeviceQuery(bucket=cfg["bucket"], topo=topo)
    except Exception as e:  # noqa: BLE001
        logger.warning("追溯初始化失败: %s", e)
        raise HTTPException(status_code=500, detail=f"追溯初始化失败: {e}")

    station_ids: List[str] = list(topo.raw_data["nodes"]["stations"].keys())
    station_names: dict[str, str] = {
        nid: info.get("name", nid)
        for nid, info in topo.raw_data["nodes"]["stations"].items()
    }

    # ── 1) 定位 ST90 下线记录（serial_number 为 Tag） ──
    st90_query = f"""
from(bucket: "{cfg['bucket']}")
  |> range(start: -90d)
  |> filter(fn: (r) => r._measurement == "{_END_STATION}"
                    and r.serial_number == "{serial}")
  |> last()
"""
    try:
        st90_records = q._execute(st90_query)
    except Exception as e:  # noqa: BLE001
        logger.warning("ST90 序列号查询失败: %s", e)
        raise HTTPException(status_code=500, detail=f"追溯查询失败: {e}")

    # 提取 sequence（字段）与下线时间
    sequence_s: Optional[float] = None
    t90: Optional[datetime] = None
    for r in st90_records:
        if r.get("_field") == "sequence":
            try:
                sequence_s = float(r.get("_value"))
            except (TypeError, ValueError):
                pass
        ts = _parse_time(r.get("_time"))
        if ts and (t90 is None or ts > t90):
            t90 = ts

    if sequence_s is None or t90 is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"未找到序列号 {serial} 的下线记录。请核对序列号格式："
                "RAIL-YYYYMMDD-NNNNNN（如 RAIL-20260811-000042）"
            ),
        )

    window_start = _fmt_time(t90 - timedelta(hours=window_hours))
    window_stop = _fmt_time(t90 + timedelta(minutes=2))

    # ── 2) 逐工位按同一 slot 时间戳（±1s）查找该件记录 ──
    # 产线仿真模型：1 个 slot = 1 件产品，全部工位同一 slot 共享同一
    # timestamp（→ InfluxDB _time），故时间戳相等即同一件产品。
    # 上游 sequence 为全局尝试号（含 NG 分流件），与 ST90 合格号不同。
    def _same_slot(a: Optional[datetime], b: Optional[datetime]) -> bool:
        if a is None or b is None:
            return False
        return abs((a - b).total_seconds()) <= 1.0

    def _station_node(nid: str) -> dict[str, Any]:
        query = f"""
from(bucket: "{cfg['bucket']}")
  |> range(start: {window_start}, stop: {window_stop})
  |> filter(fn: (r) => r._measurement == "{nid}")
  |> limit(n: 10000)
"""
        try:
            records = q._execute(query)
        except Exception as e:  # noqa: BLE001
            logger.warning("工位 %s 追溯查询失败: %s", nid, e)
            records = []

        # 与 ST90 同一 slot（时间戳 ±1s）的记录集合
        hit_records = [r for r in records if _same_slot(_parse_time(r.get("_time")), t90)]

        node: dict[str, Any] = {
            "station": nid,
            "name": station_names.get(nid, nid),
            "found": bool(hit_records),
            "time": t90.strftime("%Y-%m-%dT%H:%M:%S.%fZ") if hit_records else None,
            "sequence": None,
            "params": {},
            "status": None,
            "alarm_code": None,
            "inspection_result": None,
        }
        if not hit_records:
            return node

        # 收集该 slot 的全部字段/标签
        params: dict[str, Any] = {}
        for r in hit_records:
            field = r.get("_field")
            if field == "sequence":
                node["sequence"] = r.get("_value")  # 全局尝试号
            elif field:
                params[field] = r.get("_value")
            # status / alarm_code / inspection_result 为 Tag（每条记录均带）
            for tag_key in ("status", "alarm_code", "inspection_result"):
                if tag_key in r and node.get(tag_key) is None:
                    node[tag_key] = r.get(tag_key)
        node["params"] = params
        return node

    # ST00~ST80（ST90 单独处理，参数取自步骤 1 的记录）
    upstream_ids = [s for s in station_ids if s != _END_STATION]
    chain = [_station_node(nid) for nid in upstream_ids]

    # ── 3) ST90 末端节点（参数取自下线记录） ──
    st90_params: dict[str, Any] = {}
    st90_node: dict[str, Any] = {
        "station": _END_STATION,
        "name": station_names.get(_END_STATION, _END_STATION),
        "found": True,
        "time": t90.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "sequence": sequence_s,
        "params": st90_params,
        "status": None,
        "alarm_code": None,
        "inspection_result": None,
    }
    for r in st90_records:
        field = r.get("_field")
        if field and field != "sequence":
            st90_params[field] = r.get("_value")
        for tag_key in ("status", "alarm_code", "inspection_result"):
            if tag_key in r and st90_node.get(tag_key) is None:
                st90_node[tag_key] = r.get(tag_key)
    chain.append(st90_node)

    found_count = sum(1 for n in chain if n["found"])
    if direction == "backward":
        chain = list(reversed(chain))

    # ── 丰富字段：节点级派生信息 ──
    for n in chain:
        n["params_count"] = len(n.get("params") or {})
        n["has_alarm"] = bool(n.get("alarm_code") not in (None, "", 0, "0", "NONE", "None"))
        n["is_ng"] = bool(n.get("inspection_result") in ("NG", "FAIL", "ng", "fail", 0, "0"))

    found_nodes = [n for n in chain if n.get("found")]
    missing_nodes = [n for n in chain if not n.get("found")]
    alarm_nodes = [n for n in chain if n.get("has_alarm")]
    ng_nodes = [n for n in chain if n.get("is_ng")]
    n_stations = len(chain)
    n_found = len(found_nodes)
    ok_rate = round(n_found / n_stations * 100.0, 1) if n_stations else None

    # 生产日期/当日序号（RAIL-YYYYMMDD-NNNNNN）
    production_date = None
    day_sequence = None
    m = _SERIAL_RE.match(serial)
    if m:
        try:
            d = serial[5:13]
            production_date = f"{d[0:4]}-{d[4:6]}-{d[6:8]}"
            day_sequence = int(serial[14:20])
        except (ValueError, IndexError):
            pass

    return {
        "serial": serial,
        "line": line,
        "direction": direction,
        "t90": t90.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "window_hours": window_hours,
        "n_stations": n_stations,
        "n_found": n_found,
        "chain": chain,
        # ── 丰富字段 ──
        "production_date": production_date,
        "day_sequence": day_sequence,
        "n_missing": n_stations - n_found,
        "ok_rate_pct": ok_rate,
        "found_stations": [n["station"] for n in found_nodes],
        "missing_stations": [n["station"] for n in missing_nodes],
        "alarm_stations": [n["station"] for n in alarm_nodes],
        "ng_stations": [n["station"] for n in ng_nodes],
        "first_station": chain[0]["station"] if chain else None,
        "last_station": chain[-1]["station"] if chain else None,
        "trace_complete": n_found == n_stations,
    }


@router.get("/serial", summary="序列号追溯格式说明")
def trace_format_hint():
    """返回序列号格式与追溯能力说明（前端提示用）。"""
    station_list: list[dict[str, Any]] = []
    try:
        cfg = LINE_CONFIG.get("seat_rail")
        if cfg:
            topo = SeatTopology(topology_path=cfg["topology_path"])
            stations = topo.raw_data.get("nodes", {}).get("stations", {})
            station_list = [
                {"station": nid, "name": info.get("name", nid)}
                for nid, info in stations.items()
            ]
    except Exception as e:  # noqa: BLE001
        logger.warning("追溯格式说明读取拓扑失败: %s", e)
    return {
        "supported_lines": ["seat_rail"],
        "serial_format": "RAIL-YYYYMMDD-NNNNNN",
        "example": "RAIL-20260811-000042",
        "endpoint": "/api/trace/serial/{serial}?line=seat_rail&direction=forward",
        "direction": {"forward": "ST00→ST90（默认）", "backward": "ST90→ST00"},
        "note": "焊装线（seat_line）无单品序列号 Tag，暂不支持该追溯方式",
        # ── 丰富字段 ──
        "station_list": station_list,
        "n_stations": len(station_list),
        "query_example": (
            "/api/trace/serial/RAIL-20260811-000042"
            "?line=seat_rail&direction=forward&window_hours=4"
        ),
    }
