#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
座椅产线设备统计指标计算 (L1 数据层)
====================================
基于 InfluxDB 时序数据**实时计算**设备/工位的统计指标：

  累计产出 total_output / 累计不良 total_ng / 不良率 ng_rate_pct
  在制 WIP / OEE（可用率×性能率×良品率）/ 低库存报警 low_stock_alarm

核心方法：
  - compute_device_stats(device_id, lookback)   单设备统计（工位/辅助区/设备均支持）
  - compute_line_overview(lookback)             整线总览（主工艺流工位 + 辅助区）

支持多产线：SeatStatsCalculator(bucket=..., topology_path=...) 可指定
InfluxDB bucket 与产线拓扑 JSON（默认产线 FS01-FS11；第二排骨架线 ST00-ST90）。

依赖：
  - seat_device_query.py   InfluxDB 查询（SeatDeviceQuery）
  - seat_topology.py       拓扑遍历（SeatTopology）

指标口径（与 api_docs/seat_line_api.md 第 11 章一致）：
  - 累计产出: 各工位字段优先级映射（本体层 field_semantics 优先，
            回退硬编码 _OUTPUT_FIELD_PRIORITY；检测工位为 ok+ng 合计）
  - 累计不良: 最新 ng_count（无则 null）
  - 不良率:   ng / output × 100%（output 为 0 时返回 null）
  - WIP:      工位 = 上游工艺工位累计产出 − 本工位累计产出（负值截 0）
  - OEE:      可用率 × 性能率 × 良品率
              可用率 = lookback 窗口内 status=="RUNNING"(或 alarm_code==0) 记录占比
              性能率 = min(100, takt_time_s / cycle_time_s 均值 × 100)
              良品率 = (output − ng) / output × 100%
  - 低库存:   A03 最新 low_stock_alarm（0/1；无 A03 的产线返回 null）

使用方式：
    python seat_stats.py FS02                       # 单工位统计（默认产线）
    python seat_stats.py EQ01                       # 设备（展开到安装工位）
    python seat_stats.py --line                     # 整线总览
    python seat_stats.py FS02 --lookback 1h         # 指定回溯窗口
    python seat_stats.py ST50 --bucket seat_rail_line_data \\
        --topo ../_shared/seat_rail_topology.json   # 第二排骨架线
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

# ── 路径注入（复用 seat-device-query / _shared 共享模块） ──
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SKILL_DIR = os.path.dirname(_THIS_DIR)             # seat-device-query/
_SKILLS_DIR = os.path.dirname(_SKILL_DIR)            # skills/
_SHARED_DIR = os.path.join(_SKILLS_DIR, "_shared")   # skills/_shared/
_PROJECT_ROOT = os.path.dirname(_SKILLS_DIR)         # deepagent_plc/

for p in [_PROJECT_ROOT, _SHARED_DIR, _SKILL_DIR]:
    if p not in sys.path:
        sys.path.insert(0, p)

from seat_topology import SeatTopology  # noqa: E402
from seat_device_query import SeatDeviceQuery  # noqa: E402
from db_schema import default_bucket  # noqa: E402

# ── 默认拓扑 JSON（默认产线；实例化时可指定其他产线拓扑文件） ──
_TOPOLOGY_JSON_PATH = os.path.join(_SHARED_DIR, "seat_line_topology.json")
_DEFAULT_TOPO_PATH = _TOPOLOGY_JSON_PATH

# 默认节拍时间（拓扑 _meta.takt_time_s，读取失败时兜底）
DEFAULT_TAKT_TIME_S = 218.0

# 默认 bucket（与 seat_device_query 对齐；新产线实例化时传入对应 bucket）
DEFAULT_BUCKET = os.getenv("SEAT_BUCKET") or default_bucket()

# ── 各工位累计产出字段优先级（从前到后取最新存在值） ──
# 特殊项: ok_count+ng_count 表示检测工位的产出 = 合格 + 不良
# 注意: FS08 的 attached_count 是"单周期装配件数"(4~6)，非累计计数，
#       因此用全局累计的 sequence 字段作为其产出代理。
_OUTPUT_FIELD_PRIORITY: Dict[str, List[str]] = {
    # 座椅焊装产线（默认）
    "FS01": ["load_count"],
    "FS02": ["output_count"],
    "FS03": ["ok_count", "ng_count"],
    "FS04": ["load_count"],
    "FS05": ["output_count"],
    "FS06": ["output_count"],
    "FS07": ["output_count"],
    "FS08": ["sequence"],
    "FS09": ["ok_count", "ng_count"],
    "FS10": ["ok_count", "ng_count"],
    "FS11": ["output_count", "total_output_today"],
    "A01": ["slide_rail_assy_count"],
    "A02": ["completed_rework_count"],
    # 第二排座椅骨架装配线（ST00-ST90）
    "ST00": ["load_count"],
    "ST10": ["output_count"],
    "ST20": ["output_count"],
    "ST30": ["output_count"],
    "ST40": ["output_count"],
    "ST50": ["ok_count", "ng_count"],
    "ST60": ["ok_count", "ng_count"],
    "ST70": ["ok_count", "ng_count"],
    "ST80": ["ok_count", "ng_count"],
    "ST90": ["output_count", "total_output_today"],
    "RA01": ["completed_rework_count"],
    # 延锋座椅发泡线（HK1/HK2 高压发泡机 + LOOP 干部环形线）
    "HK1": ["pour_count"],
    "HK2": ["pour_count"],
    "LOOP": ["parts_out", "total_output_today"],
}

# ── 本体层集成（可选）：工位累计产出字段优先从本体读取，失败时回退硬编码 ──
_ONTOLOGY_AVAILABLE = False
_ONTOLOGY_SCRIPTS = os.path.join(_SKILLS_DIR, "ontology", "scripts")
try:
    if _ONTOLOGY_SCRIPTS not in sys.path:
        sys.path.insert(0, _ONTOLOGY_SCRIPTS)
    from ontology_graph import get_ontology  # noqa: E402

    _ONTOLOGY_AVAILABLE = True
except Exception:
    # rdflib 未安装 / 本体模块异常时静默降级为硬编码映射
    _ONTOLOGY_AVAILABLE = False


def _resolve_output_priority(nid: str) -> List[str]:
    """解析工位累计产出字段优先级：本体 field_semantics → 硬编码回退。

    特殊项: 本体输出字段为 ok_count（FS03/FS09/FS10）时按 ok+ng 合计，
    与统计口径保持一致（检测工位产出 = 合格 + 不良）。
    """
    if _ONTOLOGY_AVAILABLE:
        try:
            field = get_ontology().station_output_field(nid)
            if field:
                if field == "ok_count":
                    return ["ok_count", "ng_count"]
                return [field]
        except Exception:
            pass
    return _OUTPUT_FIELD_PRIORITY.get(nid, ["output_count"])


def _to_num(value: Any) -> Optional[float]:
    """将值安全转为 float；无法转换返回 None。"""
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_error_records(records: List[Dict[str, Any]]) -> bool:
    """判断查询结果是否携带 error 标记（连接失败/语法错误）。"""
    return bool(records) and isinstance(records[0], dict) and records[0].get("error")


def _pct_round(value: Optional[float]) -> Optional[float]:
    """百分比保留 1 位小数。"""
    if value is None:
        return None
    return round(value, 1)


class SeatStatsCalculator:
    """座椅产线设备统计指标计算器。

    按 (bucket, topology_path) 缓存实例：不同产线 / 不同 bucket 各自独立，
    避免跨产线串数据。不带参数实例化时行为与历史版本一致
    （默认产线 seat_line_topology.json + 默认 bucket seat_line_data）。

    使用方式：
        calc = SeatStatsCalculator()                                    # 默认产线
        rail = SeatStatsCalculator(
            bucket="seat_rail_line_data",
            topology_path=".../seat_rail_topology.json",
        )                                                              # 第二排骨架线
    """

    _instances: Dict[tuple, "SeatStatsCalculator"] = {}

    def __new__(
        cls,
        bucket: Optional[str] = None,
        topology_path: Optional[str] = None,
    ) -> "SeatStatsCalculator":
        bucket = bucket or DEFAULT_BUCKET
        topo_path = os.path.abspath(topology_path or _DEFAULT_TOPO_PATH)
        key = (bucket, topo_path)
        if key not in cls._instances:
            inst = super().__new__(cls)
            inst._init(bucket, topo_path)
            cls._instances[key] = inst
        return cls._instances[key]

    def _init(self, bucket: str, topo_path: str) -> None:
        self.bucket = bucket
        self.topo = SeatTopology(topology_path=topo_path)
        self.sq = SeatDeviceQuery(bucket=bucket, topo=self.topo)
        self._takt_time: Optional[float] = None
        self._load_takt_time()

    # ------------------------------------------------------------------
    # 产线级配置（随拓扑变化，不硬编码）
    # ------------------------------------------------------------------
    def _load_takt_time(self) -> float:
        """从本实例拓扑 JSON 读取节拍时间 _meta.takt_time_s。"""
        try:
            meta = self.topo.raw_data.get("_meta", {})
            self._takt_time = float(meta.get("takt_time_s", DEFAULT_TAKT_TIME_S))
        except Exception:  # noqa: BLE001
            self._takt_time = DEFAULT_TAKT_TIME_S
        return self._takt_time

    def takt_time(self) -> float:
        """当前产线节拍（秒）。"""
        if self._takt_time is None:
            self._load_takt_time()
        return self._takt_time or DEFAULT_TAKT_TIME_S

    def process_stations(self) -> List[str]:
        """主工艺流工位（拓扑 nodes.stations 键，顺序 = JSON 定义顺序 = 工艺流顺序）。"""
        return list(self.topo.raw_data.get("nodes", {}).get("stations", {}).keys())

    def auxiliary_stations(self) -> List[str]:
        """辅助区（拓扑 nodes.auxiliary 键）。"""
        return list(self.topo.raw_data.get("nodes", {}).get("auxiliary", {}).keys())

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------
    def latest_values(self, nid: str, lookback: str = "1h") -> Dict[str, Any]:
        """获取工位最新各字段值（field → value），并附带最新状态标签。

        status / alarm_code 在 InfluxDB 中是 **Tag 列**（每条记录均带），
        一并收集到返回值，供前端直接判断工位当前状态：
          - status: "RUNNING"（运行）/"WAITING"（待料/待分流）/"ALARM"（报警）
          - alarm_code: 0=正常；非 0=故障码（如 1010=扭矩不足、1020=焊接异常）
        """
        records = self.sq.query_device_latest(nid, lookback)
        if _is_error_records(records):
            return {}
        # InfluxDB last() 按 tag 组合返回多条序列，必须按 _time 取每个字段
        # 时间最新的一条（tie 时取后出现者），而非按返回顺序取首条。
        latest: Dict[str, Any] = {}
        field_ts: Dict[str, str] = {}
        best_key = ""
        best_tags: Dict[str, Any] = {}
        for r in records:
            key = str(r.get("_time") or "")
            if key > best_key:
                best_key = key
                best_tags = {k: r.get(k) for k in ("status", "alarm_code") if k in r}
            field = r.get("_field", "")
            if field and (field not in field_ts or key >= field_ts[field]):
                field_ts[field] = key
                latest[field] = r.get("_value")
        latest.update(best_tags)
        if best_key:
            latest["_latest_time"] = best_key
        return latest

    # ------------------------------------------------------------------
    # 单项指标
    # ------------------------------------------------------------------
    def cumulative_output(self, nid: str, latest: Optional[Dict[str, Any]] = None) -> Optional[float]:
        """累计产出（按工位字段优先级映射）。"""
        if latest is None:
            latest = self.latest_values(nid)
        priority = _resolve_output_priority(nid)
        for f in priority:
            if f not in latest:
                continue
            v = _to_num(latest[f])
            if v is None:
                continue
            # 检测工位: ok + ng 合计为产出
            if f == "ok_count" and "ng_count" in latest:
                ng = _to_num(latest["ng_count"])
                if ng is not None:
                    return v + ng
            return v
        return None

    def cumulative_ng(self, nid: str, latest: Optional[Dict[str, Any]] = None) -> Optional[float]:
        """累计不良（最新 ng_count，无则 None）。"""
        if latest is None:
            latest = self.latest_values(nid)
        if "ng_count" not in latest:
            return None
        return _to_num(latest["ng_count"])

    def mean_cycle_time(self, nid: str, lookback: str = "1h") -> Optional[float]:
        """lookback 窗口内节拍时间均值（整体窗口单次聚合）。"""
        records = self.sq.query_device_aggregate(
            nid, f"-{lookback}", None, lookback, "mean", ["cycle_time_s"]
        )
        if _is_error_records(records):
            return None
        for r in records:
            if r.get("_field") == "cycle_time_s":
                v = _to_num(r.get("_value"))
                if v is not None:
                    return v
        return None

    def availability(self, nid: str, lookback: str = "1h") -> Optional[float]:
        """可用率（0~1）：窗口内 status=="RUNNING" 或 alarm_code==0 的记录占比。

        status / alarm_code 在 InfluxDB 中是 **Tag 列**（每条记录均带），
        因此直接读取记录列，而非按 _field 过滤。

        无 status/alarm_code 列（或全空）时返回 None，避免误报 100%。
        """
        records = self.sq.query_device_timerange(
            nid, f"-{lookback}", None, fields=None, limit=50000
        )
        if _is_error_records(records):
            return None
        running = 0
        total = 0
        for r in records:
            status_val = r.get("status")
            alarm_val = r.get("alarm_code")
            if status_val is not None:
                total += 1
                if str(status_val).strip().upper() == "RUNNING":
                    running += 1
            elif alarm_val is not None:
                total += 1
                if _to_num(alarm_val) == 0:
                    running += 1
        if total == 0:
            return None
        return running / total

    # ------------------------------------------------------------------
    # WIP：上游工艺工位累计产出 − 本工位累计产出（负值截 0）
    # ------------------------------------------------------------------
    def process_upstream(self, nid: str) -> Optional[str]:
        """获取直接工艺流上游工位（不含物料/返修来源）。"""
        path = self.topo.get_path_to_root(nid)
        return path[1] if len(path) > 1 else None

    def station_wip(self, nid: str, output: Optional[float],
                    outputs: Optional[Dict[str, float]] = None,
                    lookback: str = "1h") -> Optional[float]:
        """工位在制 WIP。outputs 为预计算的 {station: output} 映射（整线复用）。"""
        if output is None:
            return None
        up = self.process_upstream(nid)
        if up is None:
            return 0.0
        if outputs is not None:
            up_output = outputs.get(up)
        else:
            up_output = self.cumulative_output(up, self.latest_values(up, lookback))
        if up_output is None:
            return 0.0
        return max(0.0, up_output - output)

    def low_stock_alarm(self) -> Optional[float]:
        """原料料架仓储区（A03）低库存报警标志（0/1）。

        仅默认产线存在 A03 料架区；其他产线（如第二排骨架线）
        无料架区时返回 None，避免误报。
        """
        try:
            self.topo.normalize_device_id("A03")
        except ValueError:
            return None
        latest = self.latest_values("A03")
        return _to_num(latest.get("low_stock_alarm"))

    # ------------------------------------------------------------------
    # OEE = 可用率 × 性能率 × 良品率
    # ------------------------------------------------------------------
    def _oee_parts(self, nid: str, output: Optional[float], ng: Optional[float],
                   lookback: str) -> Dict[str, Optional[float]]:
        """计算 OEE 三要素（均为百分比；缺数据时为 None）。"""
        takt = self.takt_time()
        cycle_mean = self.mean_cycle_time(nid, lookback)
        avail = self.availability(nid, lookback)

        # 良品率
        quality_pct: Optional[float] = None
        if output is not None and output > 0 and ng is not None:
            quality_pct = (output - ng) / output * 100.0

        # 性能率
        performance_pct: Optional[float] = None
        if cycle_mean is not None and cycle_mean > 0:
            performance_pct = min(100.0, takt / cycle_mean * 100.0)

        # 可用率
        availability_pct: Optional[float] = None
        if avail is not None:
            availability_pct = avail * 100.0

        # OEE = A × P × Q（三者均为百分比，转为小数相乘后还原百分比）
        oee_pct: Optional[float] = None
        if availability_pct is not None and performance_pct is not None and quality_pct is not None:
            oee_pct = availability_pct * performance_pct * quality_pct / 10000.0

        return {
            "oee_pct": _pct_round(oee_pct),
            "availability_pct": _pct_round(availability_pct),
            "performance_pct": _pct_round(performance_pct),
            "quality_pct": _pct_round(quality_pct),
        }

    # ------------------------------------------------------------------
    # 单工位统计
    # ------------------------------------------------------------------
    def compute_station_stats(self, nid: str, lookback: str = "1h",
                              outputs: Optional[Dict[str, float]] = None,
                              stock_alarm: Optional[float] = None) -> Dict[str, Any]:
        """计算单个工位/辅助区的完整统计。

        Args:
            nid: 工位 ID（FS01-FS11 / A01-A03）
            lookback: 统计回溯窗口
            outputs: 预计算的 {station: output} 映射（整线/WIP 复用）
            stock_alarm: 预查询的 A03 低库存标志（避免重复查询）

        Returns:
            {
                "device_id", "device_name", "generated_at", "lookback",
                "realtime": {...最新字段值...}, "latest_time",
                "stats": { total_output, total_ng, ng_rate_pct, wip,
                           oee_pct, availability_pct, performance_pct,
                           quality_pct, cycle_time_s, low_stock_alarm }
            }
        """
        latest = self.latest_values(nid, lookback)
        output = self.cumulative_output(nid, latest)
        ng = self.cumulative_ng(nid, latest)

        # 整线复用输出映射时补全本工位
        if outputs is not None and output is not None:
            outputs.setdefault(nid, output)

        wip = self.station_wip(nid, output, outputs, lookback)
        oee = self._oee_parts(nid, output, ng, lookback)
        cycle_mean = self.mean_cycle_time(nid, lookback)
        if stock_alarm is None:
            stock_alarm = self.low_stock_alarm()

        # 不良率
        ng_rate_pct: Optional[float] = None
        if output is not None and output > 0 and ng is not None:
            ng_rate_pct = ng / output * 100.0

        # 运行状态归一化: RUNNING=正常 / ALARM=报警 / WAITING=待料待分流 / 其余=未知
        raw_status = str(latest.get("status", "")).strip().upper()
        alarm_val = _to_num(latest.get("alarm_code"))
        if raw_status == "RUNNING" or (alarm_val == 0 and raw_status == ""):
            run_status = "RUNNING"
        elif raw_status == "ALARM" or (alarm_val is not None and alarm_val > 0):
            run_status = "ALARM"
        elif raw_status == "WAITING":
            run_status = "WAITING"
        else:
            run_status = "UNKNOWN"

        return {
            "device_id": nid,
            "device_name": self.topo.get_name(nid),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "lookback": lookback,
            "status": raw_status or None,
            "alarm_code": alarm_val,
            "run_status": run_status,
            "realtime": {k: v for k, v in latest.items() if k != "_latest_time"},
            "latest_time": latest.get("_latest_time"),
            "stats": {
                "total_output": None if output is None else int(output),
                "total_ng": None if ng is None else int(ng),
                "ng_rate_pct": _pct_round(ng_rate_pct),
                "wip": None if wip is None else int(wip),
                "oee_pct": oee["oee_pct"],
                "availability_pct": oee["availability_pct"],
                "performance_pct": oee["performance_pct"],
                "quality_pct": oee["quality_pct"],
                "cycle_time_s": _pct_round(cycle_mean),
                "low_stock_alarm": stock_alarm,
            },
        }

    # ------------------------------------------------------------------
    # 设备（EQxx）：展开到安装工位
    # ------------------------------------------------------------------
    def compute_equipment_stats(self, nid: str, lookback: str = "1h") -> Dict[str, Any]:
        """设备统计：展开到其安装工位，返回各工位明细 + 汇总。"""
        stations = self.topo.get_station_for_eq(nid)
        station_stats = [
            self.compute_station_stats(s, lookback) for s in stations
        ]
        return {
            "device_id": nid,
            "device_name": self.topo.get_name(nid),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "lookback": lookback,
            "is_equipment": True,
            "stations": station_stats,
            "summary": self._aggregate(station_stats),
        }

    @staticmethod
    def _aggregate(
        station_stats: List[Dict[str, Any]], exclude_ids: Iterable[str] = ()
    ) -> Dict[str, Any]:
        """多工位统计汇总（用于设备展开 / 整线）。

        Args:
            station_stats: 工位统计列表（含 device_id / stats）。
            exclude_ids: 从均值计算中排除的工位 ID（如 ST90 仅发布合格品记录，
                其可用率/性能率恒 100%，会拉高整线均值）；求和口径不受影响。
        """
        exclude = set(exclude_ids)
        stats_list = [s["stats"] for s in station_stats]
        mean_stats_list = [
            s["stats"] for s in station_stats if s.get("device_id") not in exclude
        ]

        def _sum_of(key: str) -> Optional[float]:
            vals = [st[key] for st in stats_list if st.get(key) is not None]
            return sum(vals) if vals else None

        def _mean_of(key: str) -> Optional[float]:
            vals = [st[key] for st in mean_stats_list if st.get(key) is not None]
            return (sum(vals) / len(vals)) if vals else None

        total_output = _sum_of("total_output")
        total_ng = _sum_of("total_ng")
        ng_rate: Optional[float] = None
        if total_output is not None and total_output > 0 and total_ng is not None:
            ng_rate = total_ng / total_output * 100.0

        low_alarm = _sum_of("low_stock_alarm")
        low_alarm = 1.0 if (low_alarm is not None and low_alarm > 0) else (0.0 if low_alarm is not None else None)

        return {
            "total_output": None if total_output is None else int(total_output),
            "total_ng": None if total_ng is None else int(total_ng),
            "ng_rate_pct": _pct_round(ng_rate),
            "wip": None if _sum_of("wip") is None else int(_sum_of("wip")),
            "oee_pct": _pct_round(_mean_of("oee_pct")),
            "availability_pct": _pct_round(_mean_of("availability_pct")),
            "performance_pct": _pct_round(_mean_of("performance_pct")),
            "quality_pct": _pct_round(_mean_of("quality_pct")),
            "cycle_time_s": _pct_round(_mean_of("cycle_time_s")),
            "low_stock_alarm": low_alarm,
        }

    # ------------------------------------------------------------------
    # 单设备统一入口（工位 / 辅助区 / 设备）
    # ------------------------------------------------------------------
    def compute_device_stats(self, device_id: str, lookback: str = "1h") -> Dict[str, Any]:
        """单设备统计入口。设备（EQxx）自动展开到安装工位。"""
        nid = self.topo.normalize_device_id(device_id)
        if self.topo.is_equipment(nid):
            return self.compute_equipment_stats(nid, lookback)
        return self.compute_station_stats(nid, lookback)

    # ------------------------------------------------------------------
    # 当日产量与目标达成率
    # ------------------------------------------------------------------
    def _daily_metrics(self, lookback: str = "1h") -> Dict[str, Any]:
        """当日产量与目标达成率（生产日口径）。

        total_output_today 为生产日每日重置字段（rail=ST90 / FS=FS11）；
        目标值来自拓扑 _meta（seat_rail 线配置 target_daily_output 等），
        默认产线缺省时返回 None 容错。
        """
        output_today: Optional[float] = None
        production_date: Optional[str] = None
        shift: Optional[str] = None
        for s in self.process_stations():
            records = self.sq.query_device_latest(s, lookback)
            if _is_error_records(records):
                continue
            latest: Dict[str, Any] = {}
            field_ts: Dict[str, str] = {}
            best_key = ""
            best_r: Dict[str, Any] = {}
            for r in records:
                key = str(r.get("_time") or "")
                if key > best_key:
                    best_key = key
                    best_r = r
                field = r.get("_field", "")
                if field and (field not in field_ts or key >= field_ts[field]):
                    field_ts[field] = key
                    latest[field] = r.get("_value")
            if best_r.get("shift") is not None:
                shift = best_r.get("shift")
            if latest.get("total_output_today") is not None:
                output_today = _to_num(latest["total_output_today"])
                production_date = best_r.get("production_date") or latest.get("production_date")
                break

        meta = (self.topo.raw_data.get("_meta") or {})
        target_daily = _to_num(meta.get("target_daily_output"))
        target_annual = _to_num(meta.get("target_annual_output"))
        working_days = _to_num(meta.get("working_days_per_year"))

        achievement_pct: Optional[float] = None
        if output_today is not None and target_daily:
            achievement_pct = output_today / target_daily * 100.0

        return {
            "production_date": production_date,
            "shift": shift,
            "output_today": None if output_today is None else int(output_today),
            "target_daily_output": None if target_daily is None else int(target_daily),
            "achievement_pct": _pct_round(achievement_pct),
            "target_annual_output": None if target_annual is None else int(target_annual),
            "working_days_per_year": None if working_days is None else int(working_days),
        }

    # ------------------------------------------------------------------
    # 整线总览
    # ------------------------------------------------------------------
    def compute_line_overview(self, lookback: str = "1h") -> Dict[str, Any]:
        """整线总览：主工艺流工位统计 + 整线合计 + 辅助区信息 + 当日产量。

        工位范围来自本实例拓扑（默认产线 FS01-FS11；第二排骨架线 ST00-ST90）。
        """
        process_stations = self.process_stations()
        # 先统一计算所有工位产出（与工位统计同一 lookback），供 WIP 跨工位复用
        outputs: Dict[str, float] = {}
        for s in process_stations:
            latest = self.latest_values(s, lookback)
            out = self.cumulative_output(s, latest)
            if out is not None:
                outputs[s] = out

        stock_alarm = self.low_stock_alarm()

        stations = [
            self.compute_station_stats(s, lookback, outputs, stock_alarm)
            for s in process_stations
        ]
        auxiliary = [
            self.compute_station_stats(a, lookback, outputs, stock_alarm)
            for a in self.auxiliary_stations()
        ]

        # ST90 仅发布合格品记录 → 可用率/性能率恒 100%，排除出整线均值（求和不受影响）
        exclude_ids: set = {"ST90"} if "ST90" in process_stations else set()
        line = self._aggregate(stations, exclude_ids=exclude_ids)

        # 整线状态: 任一工位 ALARM → 整线报警；否则任一 WAITING → 等待；
        # 否则全部有状态且为 RUNNING → 正常；无状态数据 → UNKNOWN
        alarm_stations = [
            {"device_id": s["device_id"], "alarm_code": s.get("alarm_code"),
             "device_name": s["device_name"]}
            for s in stations
            if s.get("run_status") == "ALARM"
        ]
        waiting_stations = [
            s["device_id"] for s in stations if s.get("run_status") == "WAITING"
        ]
        statuses = {s.get("run_status") for s in stations if s.get("run_status")}
        if alarm_stations:
            line_status = "ALARM"
        elif "WAITING" in statuses:
            line_status = "WAITING"
        elif statuses == {"RUNNING"}:
            line_status = "RUNNING"
        else:
            line_status = "UNKNOWN"

        return {
            "status": "ok",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "lookback": lookback,
            "line_status": line_status,
            "alarm_stations": alarm_stations,
            "waiting_stations": waiting_stations,
            "line": line,
            "stations": stations,
            "auxiliary": auxiliary,
            "daily": self._daily_metrics(lookback),
        }


# ── CLI ──
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="座椅产线设备统计指标计算")
    parser.add_argument("device_id", nargs="?", help="设备/工位 ID（如 FS02, EQ01, A03）")
    parser.add_argument("--line", action="store_true", help="整线总览")
    parser.add_argument("--lookback", default="1h", help="统计回溯窗口（默认 1h）")
    parser.add_argument("--bucket", default=None, help="InfluxDB bucket（默认 seat_line_data）")
    parser.add_argument(
        "--topo", default=None,
        help="拓扑 JSON 路径（默认 seat_line_topology.json；第二排骨架线用 seat_rail_topology.json）",
    )
    args = parser.parse_args()

    calc = SeatStatsCalculator(bucket=args.bucket, topology_path=args.topo)
    if args.line:
        result = calc.compute_line_overview(args.lookback)
    elif args.device_id:
        result = calc.compute_device_stats(args.device_id, args.lookback)
    else:
        parser.print_help()
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
