#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序 —— 元信息词典生成器。

扫描源 CSV，自动生成三份词典并渲染字段字典文档：

    dict/device_dictionary.json   设备主数据 + 每台设备的序列/topic/查询入口
    dict/point_dictionary.json    78 个点位的物理中文含义、物理量、值模式、
                                  统计特征、以及「点位 → 时序库表/字段」映射
    dict/ts_mapping.json          「与时序库 topic/表的关系」权威登记表
    docs/压铸设备时序数据_字段字典.md   人读版（自动生成，勿手改）

设计原则
--------
1. **生成物与人工补全严格分层**。本脚本只写 ``*_dictionary.json`` /
   ``ts_mapping.json``；人工补全写在 ``dict/point_override.json``，
   每次生成时**合并**而非覆盖，重跑永不丢人工内容。
2. **绝不编造物理含义**。``meaning`` 直接取源 CSV 的 ``property_name``
   （厂商自己给的中文名），并标注 ``meaningSource: "csv.property_name"``
   与 ``meaningConfirmed: false``；``unit`` / ``lsl`` / ``usl`` / ``target``
   一律留 ``null``，另给 ``unitCandidate`` 提示，由 ``--check`` 暴露待办。
3. ``dict/point_override.json`` 只在你显式执行 ``--emit-pending`` 时生成骨架。

用法::

    python3 mqtt_project/build_dictionary.py                  # 生成三份词典
    python3 mqtt_project/build_dictionary.py --emit-doc       # 附带生成 md 文档
    python3 mqtt_project/build_dictionary.py --check          # 列出待人工补全项
    python3 mqtt_project/build_dictionary.py --emit-pending   # 导出待填骨架
    python3 mqtt_project/build_dictionary.py --limit 5000     # 快速试跑
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from paths import Paths                                          # noqa: E402
from ts_common import (                                          # noqa: E402
    CONSTANT_VALUE_MODES, DATA_TYPE_ANALOG, DATA_TYPE_SWITCH,
    DEFAULT_INVALID_VALUES, VALUE_MODE_CONSTANT, BadRow,
    BuildOptions, Counter, aggregation_for, build_event, classify_category,
    classify_data_type, classify_quantity, decimals_for, iter_csv_rows,
    load_json, ms_to_local_text, ms_to_local_text_ms, normalize_label,
    normalize_point_code, now_utc8_text, percentile, point_key,
    safe_table_name, save_json, semantics_for, setpoint_evidence,
    setup_logging, sha256_file, unit_candidate_for, verify_header,
)
from tsdb_schema import (                                        # noqa: E402
    FIELD_KEYS, FLUX_SHIFT_EXPR, MEASUREMENT_MODEL, OPTIONAL_FIELD_KEYS,
    RESERVED_MEASUREMENTS, SERIES_IDENTITY, SERIES_KEY_NOTE,
    SHIFT_AS_FIELD_NOTE, TAG_IMMUTABILITY_NOTE, TAG_KEYS, TIMEZONE_NOTE,
    describe_schema, to_line_protocol,
)

LOG = setup_logging("INFO")

DICT_VERSION = "1.0.0"

#: 已确认与待补全的标记
SOURCE_CSV = "csv.property_name"
SOURCE_PENDING = "pending"


# ---------------------------------------------------------------------------
# 单点位累加
# ---------------------------------------------------------------------------
class PointAcc:
    """一个 (设备, 点位) 的流式统计与样本采集。"""

    __slots__ = (
        "device_id", "device_name", "d_id", "param_code", "property_name_raw",
        "count", "invalid_marker", "values", "vmin", "vmax", "vsum",
        "first_ms", "last_ms", "timestamps", "bad",
    )

    def __init__(self, device_id: str, param_code: str) -> None:
        self.device_id = device_id
        self.device_name = ""
        self.d_id = ""
        self.param_code = param_code
        self.property_name_raw = ""
        self.count = 0
        self.invalid_marker = 0
        self.values: set = set()
        self.vmin: Optional[float] = None
        self.vmax: Optional[float] = None
        self.vsum = 0.0
        self.first_ms: Optional[int] = None
        self.last_ms: Optional[int] = None
        self.timestamps: List[int] = []
        self.bad = 0

    def push(self, event) -> None:
        self.count += 1
        self.device_name = event.device_name or self.device_name
        self.d_id = event.src_device_id or self.d_id
        if not self.property_name_raw:
            self.property_name_raw = event.property_name
        v = event.value
        self.vsum += v
        self.vmin = v if self.vmin is None else min(self.vmin, v)
        self.vmax = v if self.vmax is None else max(self.vmax, v)
        if len(self.values) < 20_000:
            self.values.add(v)
        self.first_ms = event.ts_ms if self.first_ms is None else min(self.first_ms, event.ts_ms)
        self.last_ms = event.ts_ms if self.last_ms is None else max(self.last_ms, event.ts_ms)
        self.timestamps.append(event.ts_ms)
        if event.quality != "good":
            self.invalid_marker += 1


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------
def scan(csv_path: Path, *, options: BuildOptions,
         limit: Optional[int] = None) -> Tuple[Dict[str, PointAcc], Dict[str, Any]]:
    """单遍扫描，返回 ``(点位累加器, 全局统计)``。"""
    verify_header(csv_path)
    points: Dict[str, PointAcc] = {}
    device_rows = Counter()
    device_meta: Dict[str, Dict[str, str]] = {}
    bad = Counter()
    ts_min: Optional[int] = None
    ts_max: Optional[int] = None
    rows = 0

    for _, row in iter_csv_rows(csv_path, limit=limit):
        rows += 1
        device_id = normalize_label(row.get("device_id"))
        device_rows.add(device_id)
        if device_id not in device_meta:
            device_meta[device_id] = {
                "deviceName": normalize_label(row.get("device_name")),
                "dId": normalize_label(row.get("dId")),
            }
        try:
            event = build_event(row, options=options)
        except BadRow as exc:
            bad.add(exc.reason)
            key = point_key(device_id, row.get("pId") or "")
            if key in points:
                points[key].bad += 1
            continue

        ts_min = event.ts_ms if ts_min is None else min(ts_min, event.ts_ms)
        ts_max = event.ts_ms if ts_max is None else max(ts_max, event.ts_ms)

        acc = points.get(event.key)
        if acc is None:
            acc = points[event.key] = PointAcc(event.device_id, event.param_code)
        acc.push(event)

    stats = {
        "rows": rows,
        "valid": rows - bad.total(),
        "invalid": bad.total(),
        "badByReason": dict(bad),
        "deviceRows": dict(device_rows),
        "deviceMeta": device_meta,
        "minTsMs": ts_min,
        "maxTsMs": ts_max,
    }
    return points, stats


# ---------------------------------------------------------------------------
# 元信息推导
# ---------------------------------------------------------------------------
def derive_value_mode(*, count: int, distinct: int, data_type: str,
                      p50: Optional[float], p95: Optional[float],
                      invalid_rows: int = 0) -> str:
    """判断点位的取值形态，决定后续聚合与建模方式。

    判定顺序刻意如此：**先排除无效，再看是否恒定**。否则一条全天都是
    ``-1e7`` 哨兵的点位会被误判成「工艺设定值」，这是最危险的误判 ——
    它会让 SPC 把无效数据当成稳定基准。

    周期判定用的是**双向离散度** ``max(p95/p50, p50/p95)``，而不是只看
    ``p95/p50``。原因：设备常有「3 秒一次突发 + 60 秒长间隔」的批量上报
    形态，此时 p95 会**小于** p50，单看 p95/p50 得出的 0.05 会被误读成
    「非常稳定」。双向比值才能识别出这种突发性。
    """
    if count <= 0:
        return "unknown"
    if invalid_rows >= count:
        return "all_invalid"           # 全天无可信值 → 不可用于任何统计
    if distinct == 1:
        return "static_config"          # 全天恒定 → 工艺设定值，非测量值
    if count < 10:
        return "sparse"                 # 稀疏/一次性上报
    if data_type == DATA_TYPE_SWITCH:
        return "state"                  # 开关/选择量
    if p50 and p95 and p50 > 0:
        spread = max(p95 / p50, p50 / p95)
        if spread <= 1.25:              # 间隔分布紧致 → 真周期上报
            secs = round(p50 / 1000.0, 1)
            if secs > 0 and abs(p50 - secs * 1000) / (secs * 1000) <= 0.03:
                return f"periodic_{secs:g}s"
        return "event_driven"           # 突发/循环驱动，间隔不可信
    return "unknown"


def pick_samples(values: Sequence[float], n: int = 5) -> List[float]:
    """从去重值集合中均匀取 n 个代表值（保留首尾）。"""
    vals = sorted(values)
    if not vals:
        return []
    if len(vals) <= n:
        return vals
    step = (len(vals) - 1) / (n - 1)
    picked = [vals[round(i * step)] for i in range(n)]
    out: List[float] = []
    for v in picked:                      # 去重且保持顺序
        if not out or out[-1] != v:
            out.append(v)
    return out


def build_point_entry(acc: PointAcc, *, measurement: str, reject_measurement: str,
                      mqtt_topic: str, line_code: str,
                      override: Dict[str, Any]) -> Dict[str, Any]:
    """把累加器 + 人工补全 → 一条点位词典条目。"""
    acc.timestamps.sort()
    # 注意：对已排序序列做相邻差分，得到的 gaps **不是**升序的
    # （[0,10,13] → [10,3]）。percentile() 要求入参已排序，漏了这一步会让
    # p50/p95 变成无意义的值（表现为 p95 < p50、出现 40.5s/49.5s 这类假间隔）。
    gaps = sorted(b - a for a, b in zip(acc.timestamps, acc.timestamps[1:]) if b > a)
    p50 = percentile(gaps, 50)
    p95 = percentile(gaps, 95)

    property_name = normalize_label(acc.property_name_raw)
    category = classify_category(acc.param_code, property_name)
    quantity = classify_quantity(acc.param_code, property_name)
    data_type = classify_data_type(acc.param_code, property_name)
    distinct = len(acc.values)

    value_mode = derive_value_mode(
        count=acc.count, distinct=distinct, data_type=data_type, p50=p50, p95=p95,
        invalid_rows=acc.invalid_marker,
    )
    if acc.invalid_marker <= 0:
        data_quality = "good"
    elif acc.invalid_marker >= acc.count:
        data_quality = "all_invalid"
    else:
        data_quality = "partial_invalid"

    # 「全天恒定」有两种截然不同的成因，必须区分：
    #   static_config       → 恒定 + 名称/编码有设定语义 → 真正的工艺设定值
    #   constant_measurement → 恒定但没有设定语义       → 恒定测量值（如炉温）
    # 旧实现只凭 distinct==1 就判 setpoint，把 78 个点位里的 53 个（含炉温）
    # 全打成设定值，aggregation 也随之错成 last。
    setpoint = setpoint_evidence(
        param_code=acc.param_code, property_name=property_name,
        value_mode=value_mode, data_type=data_type,
    )
    if value_mode == "static_config" and not setpoint["isSetpoint"]:
        value_mode = VALUE_MODE_CONSTANT

    # 单日恒定 ≠ 真的恒定：设定值/配方类点位常在换模换型时才变化。
    needs_longer_window = (
        value_mode in CONSTANT_VALUE_MODES
        or (data_type == DATA_TYPE_SWITCH and distinct <= 2)
    )

    semantics = semantics_for(quantity, data_type, value_mode,
                              is_setpoint=setpoint["isSetpoint"])
    aggregation = aggregation_for(semantics)
    unit_candidate, unit_basis = unit_candidate_for(quantity)
    samples = pick_samples(acc.values)
    decimals = override.get("decimals") or decimals_for(samples)

    # 低基数的枚举候选**只对 SWITCH 生效**。
    #
    # 旧实现的第二个分支 `distinct <= 2 and values <= {0.0, 1.0}` 是个陷阱：
    # 任何恒定为 1.0 的 ANALOG 点位都会命中 —— 实测真的把
    # PW_TMP_M（熔炉金属温度）、PW_P_VACC1/2（真空压力）、RE_P_IMI1/2/3
    # 全部标成了 {"1": "开/已选择"}。物理上这些点位根本不存在「开/关」语义。
    # 枚举映射必须由「点位定义是开关量」来决定，不能由「碰巧只出现过 0 和 1」来决定。
    enum_candidate: Dict[str, str] = {}
    if data_type == DATA_TYPE_SWITCH:
        observed = sorted(acc.values)
        enum_candidate = {
            "0": "待确认（推断：关/未选择）",
            "1": "待确认（推断：开/已选择）",
        }
        if observed:
            # 只有出现了 {0,1} 之外的取值才算异常。
            # 注意不能写成 observed != [0.0, 1.0]：开关量只出现过 0 也完全正常
            # （例如某模温冷却选择全天未投用），那样会误报「出现 0/1 之外的取值：0」。
            unexpected = [v for v in observed if v not in (0.0, 1.0)]
            if unexpected:
                enum_candidate["_unexpectedValues"] = (
                    "开关量出现 0/1 之外的取值："
                    + ", ".join(f"{v:g}" for v in unexpected[:5])
                )

    entry: Dict[str, Any] = {
        "deviceId": acc.device_id,
        "deviceName": acc.device_name,
        "dId": acc.d_id,
        "paramCode": acc.param_code,
        "propertyName": property_name,
        "propertyNameRaw": acc.property_name_raw,
        "category": category,
        "physicalQuantity": quantity,
        "dataType": data_type,
        "valueMode": value_mode,
        "needsLongerWindow": needs_longer_window,
        "setpointEvidence": {
            "isSetpoint": setpoint["isSetpoint"],
            "basis": setpoint["basis"],
            "confidence": setpoint["confidence"],
            "nameHints": setpoint["nameHints"],
        },
        "semantics": semantics,
        "aggregation": aggregation,
        "decimals": decimals,

        # ---- 物理中文含义（来自源数据，未经人工确认）----
        "meaning": property_name or None,
        "meaningSource": SOURCE_CSV if property_name else SOURCE_PENDING,
        "meaningConfirmed": False,

        # ---- 单位：主字段留空，仅给候选 ----
        "unit": None,
        "unitCandidate": unit_candidate,
        "unitCandidateBasis": unit_basis,
        "unitSource": SOURCE_PENDING,

        # ---- 工艺规格限：全部待人工补充 ----
        "target": None,
        "lsl": None,
        "usl": None,
        "limitSource": SOURCE_PENDING,
        "isCtk": None,

        # ---- 数据质量 ----
        "invalidValues": list(DEFAULT_INVALID_VALUES),
        "invalidRows": acc.invalid_marker,
        "dataQuality": data_quality,
        "usableForStatistics": data_quality != "all_invalid",
        "enumMapCandidate": enum_candidate,
        "enumSource": SOURCE_PENDING if enum_candidate else None,

        # ---- 统计特征（由源数据实测）----
        "stats": {
            "count": acc.count,
            "badRows": acc.bad,
            "distinct": distinct,
            "min": acc.vmin,
            "max": acc.vmax,
            "mean": round(acc.vsum / acc.count, 6) if acc.count else None,
            "sampleValues": samples,
            "firstTsMs": acc.first_ms,
            "lastTsMs": acc.last_ms,
            "firstTsLocal": ms_to_local_text(acc.first_ms) if acc.first_ms else None,
            "lastTsLocal": ms_to_local_text(acc.last_ms) if acc.last_ms else None,
            "intervalP50Ms": p50,
            "intervalP95Ms": p95,
            "intervalMaxMs": max(gaps) if gaps else None,
            "intervalSpread": (
                round(max(p95 / p50, p50 / p95), 4) if p50 and p95 else None
            ),
        },

        # ---- 与时序库的映射关系 ----
        #
        # tags 只有三个，且都是「永不变更」的维度。deviceName / lineCode /
        # workshop 会改名、shift 会因班次表调整而变，一旦进 tag 就等于把同一
        # 测点拆成多条序列（InfluxDB 的 tag 不可 UPDATE）。它们改放在
        # joinDims 里（来自 dict/device_dictionary.json），查询期 join。
        "tsdb": {
            "sink": "influxdb",
            "bucket": None,           # 由 main() 统一回填
            "measurement": measurement,
            "seriesIdentity": list(SERIES_IDENTITY),
            "seriesKeyText": (
                f'deviceId="{acc.device_id}",paramCode="{acc.param_code}",'
                f'dataType="{data_type}"'
            ),
            "tags": {
                "deviceId": acc.device_id,
                "paramCode": acc.param_code,
                "dataType": data_type,
            },
            "fields": {
                "paramValue": "float（主测点值）",
                "batchId": "str（源 CSV id，非唯一）",
                "arriveLagMs": "int（arriveTime - collectTime）",
                "shift": "<A|B>  ← field 而非 tag，换班不断流",
            },
            "optionalFields": list(OPTIONAL_FIELD_KEYS),
            "fieldName": "paramValue",
            "fieldType": "float",
            "rejectMeasurement": reject_measurement,
            "rejectTags": ["deviceId", "paramCode", "reason"],
            "fluxFilter": (
                f'|> filter(fn: (r) => r._measurement == "{measurement}" '
                f'and r.deviceId == "{acc.device_id}" and r.paramCode == "{acc.param_code}"'
            ),
        },

        # ---- 不进时序库、查询期 join 的维度 ----
        "joinDims": {
            "deviceName": acc.device_name,
            "dId": acc.d_id,
            "lineCode": line_code,
            "workshop": None,     # 回填
            "note": "这些维度不作为 tag 存储，查询时从 dict/device_dictionary.json 关联，"
                    "避免改名产生并存序列",
        },
        "mqtt": {
            "topic": mqtt_topic,
            "paramCode": acc.param_code,
            "equipmentId": acc.device_id,
            "payloadFields": {
                "paramValue": "float，来自 errorValue",
                "dataType": data_type,
                "tsUtc8": "yyyy-MM-ddTHH:mm:ss.fffZ（东八区壁钟）",
            },
        },
    }

    _apply_override(entry, override)
    return entry


def _apply_override(entry: Dict[str, Any], override: Dict[str, Any]) -> None:
    """把 ``point_override.json`` 里的人工内容合并进条目（只覆盖显式给出的键）。"""
    if not override:
        return

    # 人工显式判定「这是/不是设定值」时，以人工为准，并同步语义与聚合方式。
    # 必须放在 manual_fields 循环**之前**：这样人工同时给出的
    # valueMode / semantics / aggregation 仍然具有最高优先级。
    if override.get("isSetpoint") is not None:
        is_sp = bool(override["isSetpoint"])
        entry["setpointEvidence"] = {
            "isSetpoint": is_sp,
            "basis": "人工确认（point_override.json → isSetpoint）",
            "confidence": "high",
            "nameHints": entry["setpointEvidence"].get("nameHints") or [],
        }
        if is_sp:
            entry["valueMode"] = VALUE_MODE_STATIC_CONFIG
            entry["semantics"] = "setpoint"
            entry["aggregation"] = "last"
        elif entry["valueMode"] == VALUE_MODE_STATIC_CONFIG:
            entry["valueMode"] = VALUE_MODE_CONSTANT
            entry["semantics"] = semantics_for(
                entry["physicalQuantity"], entry["dataType"], entry["valueMode"],
                is_setpoint=False,
            )
            entry["aggregation"] = aggregation_for(entry["semantics"])

    manual_fields = ("unit", "meaning", "target", "lsl", "usl", "isCtk",
                     "decimals", "enumMap", "note", "dataType", "aggregation",
                     "semantics", "valueMode")
    for key in manual_fields:
        if key not in override:
            continue
        value = override[key]
        entry[key] = value
        if key == "unit" and value is not None:
            entry["unitSource"] = "manual"
        elif key == "meaning" and value:
            entry["meaningSource"] = "manual"
            entry["meaningConfirmed"] = True
        elif key in ("lsl", "usl", "target") and value is not None:
            entry["limitSource"] = "manual"
        elif key == "enumMap" and value:
            entry["enumSource"] = "manual"

    # 人工给了枚举映射但由 build 侧预填了候选 → 以人工为准
    if entry.get("enumSource") is None and (override.get("enumMap") or {}):
        entry["enumSource"] = "manual"

    # 人工若显式给了空值，视为「确认无此项」
    for key in override.get("_confirmedEmpty", []) or []:
        if key in entry:
            entry[f"{key}Source"] = "manual_confirmed_empty"


# ---------------------------------------------------------------------------
# 设备词典
# ---------------------------------------------------------------------------
def build_device_dict(*, stats: Dict[str, Any], entries: List[Dict[str, Any]],
                      device_conf: Dict[str, Any], sink_conf: Dict[str, Any],
                      csv_path: Path, csv_sha: Optional[str]) -> Dict[str, Any]:
    """生成 ``dict/device_dictionary.json``。"""
    line = device_conf.get("line") or {}
    conf_devices = {d.get("deviceId"): d for d in (device_conf.get("devices") or [])}
    mqtt_topic = (sink_conf.get("mqtt") or {}).get("topic", "")
    bucket = (sink_conf.get("influxdb") or {}).get("bucket", "")
    measurement = (sink_conf.get("influxdb") or {}).get("measurement", "equipment_ts")

    devices: List[Dict[str, Any]] = []
    for device_id, rows in sorted(stats["deviceRows"].items(), key=lambda kv: -kv[1]):
        meta = conf_devices.get(device_id) or {}
        csv_meta = (stats["deviceMeta"] or {}).get(device_id) or {}
        pts = [e for e in entries if e["deviceId"] == device_id]
        device_name = meta.get("deviceName") or csv_meta.get("deviceName") or device_id
        devices.append({
            "dId": meta.get("dId") or csv_meta.get("dId") or "",
            "deviceId": device_id,
            "deviceName": device_name,
            "deviceKind": meta.get("deviceKind") or "unknown",
            "deviceKindName": meta.get("deviceKindName") or "待确认",
            "vendor": meta.get("vendor") or None,
            "workstationCode": meta.get("workstationCode") or None,
            "lineCode": meta.get("lineCode") or line.get("lineCode") or "CC-DIECAST",
            "workshop": meta.get("workshop") or line.get("workshop") or "压铸车间",
            "rowCount": rows,
            "pointCount": len(pts),
            "rowShare": round(rows / stats["valid"], 6) if stats["valid"] else None,
            "tsdbSeries": meta.get("tsdbSeries") or safe_table_name(f"cc_diecast_{device_id}"),
            "influxdb": {
                "bucket": bucket,
                "measurement": measurement,
                "seriesFilter": f'r.deviceId == "{device_id}"',
                "fluxQuery": (
                    f'from(bucket: "{bucket}")\n'
                    f'  |> range(start: -30d)\n'
                    f'  |> filter(fn: (r) => r._measurement == "{measurement}" '
                    f'and r.deviceId == "{device_id}" and r._field == "paramValue")'
                ),
            },
            "mqtt": {"topic": mqtt_topic, "equipmentId": device_id},
            "paramCodes": sorted(p["paramCode"] for p in pts),
            "note": meta.get("note") or ("自动发现，设备类型/厂商待补充"
                                          if not meta.get("deviceKind") else ""),
            "configSource": "conf/device_line_config.json" if meta else "csv 自动发现",
        })

    unknown = [d["deviceId"] for d in devices if d["deviceKind"] == "unknown"]

    return {
        "_meta": {
            "generated_by": "mqtt_project/build_dictionary.py",
            "generated_at": now_utc8_text(),
            "dictVersion": DICT_VERSION,
            "sourceFile": str(csv_path),
            "sourceSha256": csv_sha,
            "sourceRows": stats["rows"],
            "description": "长城汽车压铸车间设备主数据词典：设备 → 点位 → 时序库序列/MQTT topic",
            "note": "生成物。人工补充请写入 dict/point_override.json 后重跑生成。",
        },
        "line": {
            "lineCode": line.get("lineCode", "CC-DIECAST"),
            "lineName": line.get("lineName", "长城汽车压铸车间"),
            "workshop": line.get("workshop", "压铸车间"),
            "timezone": line.get("timezone", "Asia/Shanghai"),
            "shifts": device_conf.get("shifts") or {},
        },
        "summary": {
            "deviceCount": len(devices),
            "pointCount": len(entries),
            "rowCount": stats["valid"],
            "invalidRows": stats["invalid"],
            "timeRange": {
                "minTsMs": stats["minTsMs"],
                "maxTsMs": stats["maxTsMs"],
                "minLocal": ms_to_local_text(stats["minTsMs"]) if stats["minTsMs"] else None,
                "maxLocal": ms_to_local_text(stats["maxTsMs"]) if stats["maxTsMs"] else None,
            },
            "devicesWithUnknownKind": unknown,
        },
        "devices": devices,
    }


# ---------------------------------------------------------------------------
# 时序库映射登记
# ---------------------------------------------------------------------------
def build_ts_mapping(*, entries: List[Dict[str, Any]], device_dict: Dict[str, Any],
                     sink_conf: Dict[str, Any]) -> Dict[str, Any]:
    """生成 ``dict/ts_mapping.json`` —— 「点位/设备 与 时序库表、topic 的对应关系」。"""
    influx = sink_conf.get("influxdb") or {}
    mqtt = sink_conf.get("mqtt") or {}
    schema = describe_schema()

    tag_cardinality = {
        "deviceId": len({e["deviceId"] for e in entries}),
        "paramCode": len({e["paramCode"] for e in entries}),
        "dataType": len({e["dataType"] for e in entries}),
    }

    # 真实 series 数 = 实际出现过的 (deviceId, paramCode, dataType) 组合数。
    # 不能简单用 len(entries) —— 那是「测点数」，只有当 dataType 对每个测点
    # 唯一时才相等。这里按真实 tagset 去重，避免再出现「78 vs 156」这类估算误差。
    actual_series = {
        (e["deviceId"], e["paramCode"], e["dataType"]) for e in entries
    }

    example_event = entries[0] if entries else {}

    return {
        "_meta": {
            "generated_by": "mqtt_project/build_dictionary.py",
            "generated_at": now_utc8_text(),
            "dictVersion": DICT_VERSION,
            "description": "设备/点位 → 时序库 measurement+tagset / MQTT topic 的权威映射登记表",
            "note": "排查「这个点位到底落到哪张表、哪个 topic」时以本文件为准。",
        },
        "influxdb": {
            "url": influx.get("url"),
            "org": influx.get("org"),
            "bucket": influx.get("bucket"),
            "retentionDays": influx.get("retentionDays"),
            "shardGroupDurationHours": influx.get("shardGroupDurationHours"),
            "measurement": influx.get("measurement", "equipment_ts"),
            "rejectMeasurement": influx.get("rejectMeasurement", "equipment_ts_reject"),
            "writePrecision": influx.get("writePrecision", "ms"),
            "model": schema["model"],
            "measurementModel": MEASUREMENT_MODEL,
            "seriesIdentity": schema["seriesIdentity"],
            "seriesKeyNote": SERIES_KEY_NOTE,
            "tagImmutability": TAG_IMMUTABILITY_NOTE,
            "shiftAsField": SHIFT_AS_FIELD_NOTE,
            "fluxShiftExpr": FLUX_SHIFT_EXPR,
            "tagKeys": list(TAG_KEYS),
            "fieldKeys": list(FIELD_KEYS),
            "optionalFieldKeys": list(OPTIONAL_FIELD_KEYS),
            "tagCardinality": tag_cardinality,
            "estimatedSeriesCount": len(actual_series),
            "seriesCountNote": (
                "序列数 = 实际出现过的 (deviceId,paramCode,dataType) 组合数，"
                f"当前 {len(actual_series)} 条（测点 {len(entries)} 个）。"
                "旧设计把 shift 当 tag，会变成 156 条并在 20:00 换班处断流；"
                "现在 shift 是 field，不再参与序列键。"
            ),
            "joinDims": schema["joinDims"],
            "reservedMeasurements": schema["reservedMeasurements"],
            "timezone": TIMEZONE_NOTE,
            "schema": {
                "tags": schema["tags"],
                "fields": schema["fields"],
                "optionalFields": schema.get("optionalFields") or [],
            },
            "reject": schema["reject"],
            "exampleLineProtocol": (
                to_line_protocol_from_entry(example_event)
                if example_event else None
            ),
            "queryExamples": {
                "单点位最近一天": (
                    f'from(bucket: "{influx.get("bucket")}")\n'
                    f'  |> range(start: -1d)\n'
                    f'  |> filter(fn: (r) => r._measurement == "{influx.get("measurement")}" '
                    f'and r.deviceId == "<deviceId>" and r.paramCode == "<paramCode>" '
                    f'and r._field == "paramValue")'
                ),
                "全设备点位数与条数": (
                    f'from(bucket: "{influx.get("bucket")}")\n'
                    f'  |> range(start: -30d)\n'
                    f'  |> filter(fn: (r) => r._measurement == "{influx.get("measurement")}" '
                    f'and r._field == "paramValue")\n'
                    f'  |> group(columns: ["deviceId", "paramCode"])\n'
                    f'  |> count()'
                ),
                "北京时间按小时聚合": (
                    f'from(bucket: "{influx.get("bucket")}")\n'
                    f'  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)\n'
                    f'  |> filter(fn: (r) => r._measurement == "{influx.get("measurement")}")\n'
                    f'  |> aggregateWindow(every: 1h, fn: mean, createEmpty: false, '
                    f'location: {{zone: "Asia/Shanghai"}})'
                ),
                "按班次聚合（shift 是 field，查询期现算，不对序列键造成影响）": (
                    f'from(bucket: "{influx.get("bucket")}")\n'
                    f'  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)\n'
                    f'  |> filter(fn: (r) => r._measurement == "{influx.get("measurement")}" '
                    f'and r._field == "paramValue")\n'
                    f'  |> {FLUX_SHIFT_EXPR}\n'
                    f'  |> group(columns: ["deviceId", "paramCode", "shift"])\n'
                    f'  |> mean()'
                ),
                "宽表透视（一行=一个时刻，一列=一个点位）": (
                    f'from(bucket: "{influx.get("bucket")}")\n'
                    f'  |> range(start: -1h)\n'
                    f'  |> filter(fn: (r) => r._measurement == "{influx.get("measurement")}" '
                    f'and r.deviceId == "<deviceId>" and r._field == "paramValue")\n'
                    f'  |> pivot(rowKey: ["_time"], columnKey: ["paramCode"], valueColumn: "_value")'
                ),
            },
        },
        "mqtt": {
            "topic": mqtt.get("topic"),
            "qos": mqtt.get("qos", 1),
            "clientId": mqtt.get("clientId"),
            "requiredFields": [
                "equipmentId", "tsUtc8", "paramCode", "paramValue",
                "dataType", "alarmCode", "alarmStatus",
            ],
            "extFields": [
                "dId", "deviceName", "propertyName", "lineCode", "workshop",
                "shift", "batchId", "arriveLagMs", "rawPValue", "rawErrorValue",
                "valueSource", "quality", "unit", "lsl", "usl",
            ],
            "compatibility": "与江淮 M6 mqtt_mock/consumer/line_ts_consumer.py 契约一致",
            "storageNote": (
                "MQTT 只是**传输契约**，校验的是 payload 字段是否齐全、类型是否正确，"
                "**不是**「MQTT 落地后的表结构与直连 InfluxDB 一致」。"
                "JAC 侧 consumer 用自己的 build_point 落库，tag 名是 "
                "equipmentId/workstationCode/productionLineCode，并额外带 "
                "alarmStatus/alarmCode 字段；本项目的直连通道 tag 是 "
                "deviceId/paramCode/dataType。两条路的存储 schema 本就不同，"
                "不要拿它们做等价性断言。"
            ),
            "examplePayload": _example_payload(example_event),
        },
        "deviceToSeries": [
            {
                "deviceId": d["deviceId"],
                "deviceName": d["deviceName"],
                "dId": d["dId"],
                "pointCount": d["pointCount"],
                "rowCount": d["rowCount"],
                "seriesFilter": d["influxdb"]["seriesFilter"],
                "measurement": d["influxdb"]["measurement"],
                "mqttTopic": d["mqtt"]["topic"],
                "tsdbSeries": d["tsdbSeries"],
            }
            for d in device_dict["devices"]
        ],
        "pointToSeries": [
            {
                "deviceId": e["deviceId"],
                "deviceName": e["deviceName"],
                "paramCode": e["paramCode"],
                "propertyName": e["propertyName"],
                "physicalQuantity": e["physicalQuantity"],
                "dataType": e["dataType"],
                "bucket": e["tsdb"]["bucket"],
                "measurement": e["tsdb"]["measurement"],
                "fieldName": e["tsdb"]["fieldName"],
                "seriesKey": e["tsdb"]["seriesKeyText"],
                "joinDims": {
                    "deviceName": e["joinDims"]["deviceName"],
                    "lineCode": e["joinDims"]["lineCode"],
                    "workshop": e["joinDims"]["workshop"],
                },
                "valueMode": e["valueMode"],
                "semantics": e["semantics"],
                "aggregation": e["aggregation"],
                "mqttTopic": e["mqtt"]["topic"],
                "rejectMeasurement": e["tsdb"]["rejectMeasurement"],
            }
            for e in entries
        ],
        "alternativeModels": {
            "tdengine": {
                "applicable": True,
                "note": "如需改用 TDengine 3.x，推荐「一采集点一张子表」模型，本表可直接迁移。"
                        "注意 TDengine 的 TAG 同样不可 UPDATE，因此 tag 集合与 InfluxDB 保持一致："
                        "只放 device_id / param_code / data_type，shift 留在普通列里。",
                "database": influx.get("bucket"),
                "stable": influx.get("measurement"),
                "stableDdl": (
                    f"CREATE STABLE IF NOT EXISTS {influx.get('measurement')} (\n"
                    "    ts             TIMESTAMP,\n"
                    "    param_value    DOUBLE,\n"
                    "    batch_id       NCHAR(64),\n"
                    "    arrive_lag_ms  INT,\n"
                    "    shift          NCHAR(8)      -- 普通列，不是 TAG\n"
                    ") TAGS (\n"
                    "    device_id      NCHAR(32),\n"
                    "    param_code     NCHAR(64),\n"
                    "    data_type      NCHAR(16)\n"
                    ");"
                ),
                "subTableRule": "子表名 = {device_id}_{param_code}（经 safe_table_name 归一）",
                "subTableExample": "sp_yz_jq0443_at_p_nacc_a1 USING equipment_ts "
                                   "TAGS('SP-YZ-JQ0443','AT_P_NACC_A1','ANALOG')",
            },
        },
    }


def to_line_protocol_from_entry(entry: Dict[str, Any]) -> str:
    """用词典条目拼一条示例 line protocol（不依赖真实事件）。

    与 :func:`tsdb_schema.to_line_protocol` 保持一致的字段集合：tag 只有三个，
    ``shift`` 是 field，``tsUtc8`` 默认不写。
    """
    tags = ",".join([
        f"deviceId={entry['deviceId']}",
        f"paramCode={entry['paramCode']}",
        f"dataType={entry['dataType']}",
    ])
    sample = (entry["stats"]["sampleValues"] or [0.0])[0]
    ts_ms = entry["stats"]["firstTsMs"] or 0
    fields = (
        f'paramValue={float(sample)!r},'
        f'batchId="<batch>",arriveLagMs=10i,shift="B"'
    )
    return f"{entry['tsdb']['measurement']},{tags} {fields} {int(ts_ms) * 1_000_000}"


def _example_payload(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not entry:
        return None
    sample = (entry["stats"]["sampleValues"] or [0.0])[0]
    join = entry.get("joinDims") or {}
    return {
        "equipmentId": entry["deviceId"],
        "tsUtc8": f'{entry["stats"]["firstTsLocal"] or "2026-08-01T00:00:01.001Z"}'.replace(" ", "T") + "Z",
        "paramCode": entry["paramCode"],
        "paramValue": sample,
        "dataType": entry["dataType"],
        # 源 CSV 无报警列，这两个字段在当前实现里恒为占位值。
        # 真正的报警/OEE 分析需要 equipment_alarm / equipment_status
        # 两个预留 measurement（见 tsdb_schema.RESERVED_MEASUREMENTS）。
        "alarmCode": "",
        "alarmStatus": 0,
        "productionLineCode": join.get("lineCode"),
        "workstationCode": entry["deviceId"],
        "ext": {
            "dId": entry["dId"],
            "deviceName": entry["deviceName"],
            "propertyName": entry["propertyName"],
            "shift": "B",
            "batchId": "<batch>",
            "unit": entry["unit"],
            "setpoint": entry["setpointEvidence"]["isSetpoint"],
            "aggregation": entry["aggregation"],
        },
    }


# ---------------------------------------------------------------------------
# 待补全体检
# ---------------------------------------------------------------------------
def check_pending(entries: List[Dict[str, Any]], device_dict: Dict[str, Any]) -> int:
    """打印待人工补全清单，返回待办总数（0 = 全部齐备）。"""
    total_unit = sum(1 for e in entries if not e["unit"])
    total_limit = sum(1 for e in entries if e["lsl"] is None and e["usl"] is None)
    total_unconfirmed = sum(1 for e in entries if not e["meaningConfirmed"])
    total_unknown_qty = sum(1 for e in entries if e["physicalQuantity"] == "unknown")
    total_longer = sum(1 for e in entries if e["needsLongerWindow"])
    total_setpoint = sum(1 for e in entries
                         if e["setpointEvidence"]["isSetpoint"]
                         and e["setpointEvidence"]["confidence"] != "high")
    total_enum = sum(1 for e in entries if e["enumMapCandidate"])
    bad_points = [(e["deviceId"], e["paramCode"], e["invalidRows"], e["stats"]["count"])
                  for e in entries if e["dataQuality"] != "good"]
    unknown_devices = device_dict["summary"]["devicesWithUnknownKind"]
    no_vendor = [d["deviceId"] for d in device_dict["devices"] if not d["vendor"]]

    print("\n" + "=" * 74)
    print("待人工补全清单（由 --check 生成，生成物本身不含这些信息）")
    print("=" * 74)
    print(f"点位总数                        : {len(entries)}")
    print(f"  ① 单位 unit 未确认            : {total_unit}")
    print(f"  ② 工艺规格限 lsl/usl 未填      : {total_limit}")
    print(f"  ③ 物理含义未人工确认           : {total_unconfirmed}"
          f"（当前取源 CSV 的 property_name）")
    print(f"  ④ 物理量类别未能推断           : {total_unknown_qty}")
    print(f"  ⑤ 设备类型未知                 : {len(unknown_devices)} {unknown_devices}")
    print(f"  ⑥ 设备厂商未填                 : {len(no_vendor)} {no_vendor}")
    print(f"  ⑦ 数据质量异常点位             : {len(bad_points)}")
    for dev, code, bad, total in bad_points:
        print(f"       - {dev} / {code:24s} 无效 {bad:,}/{total:,} 行")
    print(f"  ⑧ 需更长观察窗复核（单日恒定） : {total_longer}")
    print(f"  ⑨ 疑似设定值但证据不足         : {total_setpoint}")
    print(f"  ⑩ 枚举映射候选待确认（SWITCH） : {total_enum}")
    print("-" * 74)
    print("补全方式：python3 mqtt_project/build_dictionary.py --emit-pending")
    print("          → 编辑 dict/point_override.json → 重跑 build_dictionary.py")
    print("=" * 74 + "\n")
    return total_unit + total_limit + total_unconfirmed


def emit_pending(entries: List[Dict[str, Any]], device_dict: Dict[str, Any],
                 target: Path) -> Path:
    """导出待填骨架（不会覆盖已存在的人工内容）。"""
    existing = load_json(target, default=None) or {}
    points = existing.get("points") or {}
    for e in entries:
        if e["paramCode"] in points and e["deviceId"] in (points[e["paramCode"]].get("_devices") or [e["deviceId"]]):
            continue
        points.setdefault(e["paramCode"], {
            "_devices": [],
            "unit": None,
            "meaning": None,
            "target": None,
            "lsl": None,
            "usl": None,
            "isCtk": None,
            "enumMap": {},
            # 人工确认「是不是工艺设定值」。true → static_config/setpoint/last；
            # false → constant_measurement/instant/mean。不填则用自动推断结果。
            "isSetpoint": None,
            "note": "",
            "_hint": {
                "propertyName": e["propertyName"],
                "physicalQuantity": e["physicalQuantity"],
                "unitCandidate": e["unitCandidate"],
                "unitCandidateBasis": e["unitCandidateBasis"],
                "observedMin": e["stats"]["min"],
                "observedMax": e["stats"]["max"],
            },
        })
        devs = points[e["paramCode"]]["_devices"]
        if e["deviceId"] not in devs:
            devs.append(e["deviceId"])

    payload = {
        "_meta": {
            "generated_by": "mqtt_project/build_dictionary.py --emit-pending",
            "generated_at": now_utc8_text(),
            "description": "人工补全层：填写 unit/meaning/lsl/usl/enumMap 后重跑 "
                           "build_dictionary.py 即会合并进 point_dictionary.json",
            "rule": "键 = paramCode（同名点位跨设备复用同一份物理含义）；"
                    "只填你能确认的值，不确定就保持 null",
        },
        "devices": {
            d["deviceId"]: {
                "deviceKind": d["deviceKind"] if d["deviceKind"] != "unknown" else None,
                "deviceKindName": d["deviceKindName"] if d["deviceKindName"] != "待确认" else None,
                "vendor": d["vendor"],
                "workstationCode": d["workstationCode"],
            }
            for d in device_dict["devices"]
        },
        "points": points,
    }
    save_json(target, payload)
    LOG.info("待填骨架已写入：%s", target)
    return target


# ---------------------------------------------------------------------------
# 文档渲染
# ---------------------------------------------------------------------------
def render_doc(*, device_dict: Dict[str, Any], entries: List[Dict[str, Any]],
               ts_mapping: Dict[str, Any]) -> str:
    """渲染人读版字段字典 Markdown。"""
    meta = device_dict["_meta"]
    summ = device_dict["summary"]
    influx = ts_mapping["influxdb"]
    mqtt = ts_mapping["mqtt"]
    L: List[str] = []

    L.append("# 长城汽车压铸设备时序数据 —— 字段字典与落库映射")
    L.append("")
    L.append(f"> 本文件由 `mqtt_project/build_dictionary.py` 自动生成于 **{meta['generated_at']}**，请勿手工编辑。")
    L.append(f"> 源文件：`{meta['sourceFile']}`")
    if meta.get("sourceSha256"):
        L.append(f"> SHA-256：`{meta['sourceSha256']}`")
    L.append("")
    L.append(f"## 1. 总览")
    L.append("")
    L.append("| 项目 | 值 |")
    L.append("| --- | --- |")
    L.append(f"| 设备数 | {summ['deviceCount']} |")
    L.append(f"| 点位（序列）数 | {summ['pointCount']} |")
    L.append(f"| 有效数据行 | {summ['rowCount']:,} |")
    L.append(f"| 拒绝行 | {summ['invalidRows']:,} |")
    L.append(f"| 时间范围 | {summ['timeRange']['minLocal']} ~ {summ['timeRange']['maxLocal']}（北京时间）|")
    L.append(f"| 目标库 | InfluxDB `{influx['org']}` / bucket `{influx['bucket']}` |")
    L.append(f"| measurement | `{influx['measurement']}`（拒绝行 → `{influx['rejectMeasurement']}`）|")
    L.append(f"| 序列标识 | `{' + '.join(influx['seriesIdentity'])}` |")
    L.append(f"| 估计序列数 | {influx['estimatedSeriesCount']} |")
    L.append(f"| MQTT topic | `{mqtt['topic']}` |")
    L.append("")
    L.append(f"**存储模型**：{influx['measurementModel']}")
    L.append("")
    L.append(f"**时区**：{influx['timezone']}")
    L.append("")

    L.append("## 2. 设备清单")
    L.append("")
    L.append("| deviceId | 设备名称 | 类型 | 工位 | 点位数 | 行数 | 占比 | dId |")
    L.append("| --- | --- | --- | --- | ---: | ---: | ---: | --- |")
    for d in device_dict["devices"]:
        L.append(
            f"| `{d['deviceId']}` | {d['deviceName']} | {d['deviceKindName']} | "
            f"{d['workstationCode'] or '-'} | {d['pointCount']} | {d['rowCount']:,} | "
            f"{d['rowShare']:.2%} | `{d['dId']}` |"
        )
    L.append("")

    L.append("## 3. tag / field 定义")
    L.append("")
    L.append("### 3.1 tag（低基数维度）")
    L.append("")
    L.append("| tag | 基数 | 含义 | 来源 |")
    L.append("| --- | ---: | --- | --- |")
    for t in influx["schema"]["tags"]:
        card = influx["tagCardinality"].get(t["name"], "-")
        L.append(f"| `{t['name']}` | {card} | {t['meaning']} | `{t['source']}` |")
    L.append("")
    L.append("### 3.2 field（可聚合度量）")
    L.append("")
    L.append("| field | 类型 | 含义 | 来源 |")
    L.append("| --- | --- | --- | --- |")
    for f in influx["schema"]["fields"]:
        L.append(f"| `{f['name']}` | {f['type']} | {f['meaning']} | `{f['source']}` |")
    L.append("")

    # 3.3 可选 field：默认不写。单独成节，避免被当成必填。
    L.append("### 3.3 可选 field（默认不写，开关控制）")
    L.append("")
    L.append("| field | 类型 | 默认 | 含义 | 开关 |")
    L.append("| --- | --- | --- | --- | --- |")
    for f in (influx.get("schema") or {}).get("optionalFields") or []:
        L.append(
            f"| `{f['name']}` | {f['type']} | {'写' if f.get('default') else '**不写**'} "
            f"| {f['meaning']} | `conf/ts_sink.json → influxdb.writeTsUtc8`（`CC_WRITE_TS_UTC8`）|"
        )
    L.append("")
    L.append("> `tsUtc8` 与 `_time` 恒定相差 +8 小时，属冗余信息；全量写入约 2.2 GB/年，"
             "且字符串不可聚合、进不了 `aggregateWindow`。需要北京时间请用 "
             "`time(v: r._time, location: {zone:\"Asia/Shanghai\"})` 现算。")
    L.append("")

    # 3.4 非 tag 维度：单值维度写明「不是 tag」，防止下游误 filter。
    L.append("### 3.4 非 tag 维度（不进 series key）")
    L.append("")
    L.append("| 维度 | 实际存储位置 | 查询期怎么拿 |")
    L.append("| --- | --- | --- |")
    for j in influx.get("joinDims") or []:
        L.append(f"| `{j['name']}` | **不是 tag** | 由 `{j.get('from')}` 按 deviceId 关联 |")
    L.append("| `shift` | **field**（已随行写入） | 直接用 field，或用 `"
             + FLUX_SHIFT_EXPR + "` 现算 |")
    L.append("| `quality` | **不是 field 也不是 tag** | 坏行进 `equipment_ts_reject`，主表恒定干净 |")
    L.append("")

    # 3.5 预留 measurement：结构定好了但还没数据。
    reserved = influx.get("reservedMeasurements") or {}
    if reserved:
        L.append("### 3.5 预留 measurement（结构已定，暂无数据）")
        L.append("")
        L.append("| measurement | 状态 | 用途 | tag | field | 阻塞原因 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for name, spec in reserved.items():
            L.append(
                f"| `{name}` | `{spec.get('status')}` | {spec.get('purpose')} "
                f"| {', '.join(spec.get('tags') or [])} "
                f"| {', '.join(spec.get('fields') or [])} "
                f"| {spec.get('blocker')} |"
            )
        L.append("")
        L.append("> 这两个表**当前没有任何数据**，`verify_ingest.py` 的结构校验会断言这一点。"
                 "查不到东西不是链路故障，而是源 CSV 缺报警/状态列。")
        L.append("")

    L.append("## 4. 源码列 → 时序库字段映射")
    L.append("")
    L.append("| CSV 列 | 是否入库 | 去向 | 说明 |")
    L.append("| --- | --- | --- | --- |")
    mapping_rows = [
        ("dId", "维度衍生", "`joinDims.dId`", "仅用于校验、词典关联与 MQTT ext，不单独建 tag"),
        ("device_id", "✅", "tag `deviceId`", "设备编号（永不变，可进 tag）"),
        ("device_name", "✅", "`joinDims.deviceName`（**不是 tag**）",
         "中文名可能改（如更换设备铭牌），进 tag 会把序列劈开；查询期按 deviceId 关联"),
        ("pId", "✅", "tag `paramCode`", "点位编码，统一大写"),
        ("property_name", "✅", "词典 `propertyName` / MQTT `ext.propertyName`",
         "归一化连续空白后作为物理中文含义初值"),
        ("collectTime", "✅", "time（epoch ms）", "标准 epoch 毫秒，直接写入不做时区换算"),
        ("createTime", "❌", "词典 `stats.firstTsLocal` 参考", "东八区壁钟串，与 collectTime 等价"),
        ("tId / mId", "❌", "丢弃", "恒为空串"),
        ("id", "✅", "field `batchId`", "**采集批次号，非唯一**，仅追溯"),
        ("pValue", "⚠️", "兜底取值", "四舍五入显示串，仅当 errorValue 不可解析时使用"),
        ("numberValue", "❌", "丢弃", "恒为 float32 最小值哨兵 −3.4028235e38"),
        ("errorFlag", "❌", "丢弃", "恒为 \"0\"，无区分度"),
        ("errorValue", "✅", "field `paramValue`", "**全精度真实值**，主取值"),
        ("geoValue", "❌", "丢弃", "恒为空"),
        ("timeValue", "❌", "丢弃", "恒为 Long.MIN"),
        ("arriveTime", "✅", "field `arriveLagMs`", "arriveTime − collectTime，链路时延"),
        ("processTime", "❌", "丢弃", "处理时间，无分析价值"),
    ]
    for col, keep, target, note in mapping_rows:
        L.append(f"| `{col}` | {keep} | {target} | {note} |")
    L.append("")

    L.append("## 5. 点位字典（全部点位）")
    L.append("")
    L.append("> `unit`、`lsl`/`usl`、`isCtk` 为**待人工补全**字段，生成物一律留空；")
    L.append("> `unitCandidate` 仅为推断提示，未经验证，**不可直接用于计算**。")
    L.append("")
    by_device: Dict[str, List[Dict[str, Any]]] = {}
    for e in entries:
        by_device.setdefault(e["deviceId"], []).append(e)

    for device in device_dict["devices"]:
        dev_id = device["deviceId"]
        items = sorted(by_device.get(dev_id, []), key=lambda x: x["paramCode"])
        L.append(f"### 5.{device_dict['devices'].index(device) + 1} {device['deviceName']}"
                 f"（`{dev_id}`，{len(items)} 个点位）")
        L.append("")
        L.append("| 点位编码 | 物理中文含义 | 分类 | 物理量 | 数据类型 | 值模式 | 质量 | 条数 | distinct | 实测范围 | 单位 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- | --- |")
        for e in items:
            rng = "-"
            if e["stats"]["min"] is not None:
                rng = f"{e['stats']['min']:.4g} ~ {e['stats']['max']:.4g}"
            unit = e["unit"] or (f"待确认（候选 `{e['unitCandidate']}`）"
                                 if e["unitCandidate"] else "待确认")
            quality = "✅ 好" if e["dataQuality"] == "good" else (
                "❌ **全无效**" if e["dataQuality"] == "all_invalid" else "⚠️ 部分无效"
            )
            L.append(
                f"| `{e['paramCode']}` | {e['propertyName'] or '-'} | {e['category']} | "
                f"{e['physicalQuantity']} | {e['dataType']} | {e['valueMode']} | "
                f"{quality} | {e['stats']['count']:,} | {e['stats']['distinct']} | "
                f"{rng} | {unit} |"
            )
        L.append("")

    L.append("## 6. 点位 → 时序库 / MQTT 关系表")
    L.append("")
    L.append("InfluxDB 的 series key = `measurement` + **全部 tag 键值对**，当前 tag 只有 "
             "`deviceId` / `paramCode` / `dataType` 三个，因此**序列数 = 测点数**。")
    L.append("")
    L.append("> ⚠️ **tag 不可变**：`deviceName` / `lineCode` / `workshop` 会改名、"
             "`shift` 会因班次表调整而变，它们**不是 tag**。"
             "`deviceName` 等从 `dict/device_dictionary.json` 关联，`shift` 是 field。")
    L.append("")
    L.append("| 设备 | 点位编码 | 中文含义 | bucket | measurement | field | 序列键（tagset） | MQTT topic |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for e in entries:
        L.append(
            f"| `{e['deviceId']}` | `{e['paramCode']}` | {e['propertyName'] or '-'} | "
            f"`{e['tsdb']['bucket']}` | `{e['tsdb']['measurement']}` | "
            f"`{e['tsdb']['fieldName']}` | `{e['tsdb']['seriesKeyText']}` | "
            f"`{e['mqtt']['topic']}` |"
        )
    L.append("")

    L.append("## 7. 值模式说明")
    L.append("")
    L.append("| 值模式 | 含义 | 建议用法 |")
    L.append("| --- | --- | --- |")
    L.append("| `all_invalid` | **全天取值均为无效哨兵**（默认 `-1e7`），无可信数据 | 禁止参与任何统计；需现场排查该测点是否断线/未配置 |")
    L.append("| `static_config` | 全天恒定 **且** 名称/编码含设定语义（设定/目标/上限/选择…），属工艺设定值 | 只做配置核对，不参与 SPC；聚合取 `last` |")
    L.append("| `constant_measurement` | 全天恒定但**无任何设定语义**（如炉温恒为某一读数），属恒定测量值 | 需更长观察窗复核；聚合仍取 `mean`，**不可**当作设定值 |")
    L.append("| `state` | 开关/选择量（0/1） | 统计切换次数与占空比 |")
    L.append("| `periodic_Ns` | 实测稳定 N 秒周期上报（如 `periodic_3s`、`periodic_60s`） | 常规趋势、SPC 取样 |")
    L.append("| `event_driven` | 事件/循环驱动，间隔抖动超过中位数的 2.5 倍 | 需先按循环号分组再做 SPC |")
    L.append("| `sparse` | 稀疏上报（<10 条/日） | 只做点检，不做统计过程控制 |")
    L.append("")
    L.append("> **判定顺序**：`all_invalid` → `static_config`/`constant_measurement` → `sparse` → "
             "`state` → `event_driven` → `periodic_Ns`。")
    L.append("> 先排除无效至关重要 —— 否则一条全天都是 `-1e7` 的点位会被误判成「恒定设定值」，")
    L.append("> 让 SPC 把无效数据当作稳定基准。")
    L.append("")
    L.append("> **为什么区分 `static_config` 与 `constant_measurement`**：旧实现只看"
             "「全天取值单一」就认定设定值，把 78 个点位中的 53 个（含「熔炉金属温度」）"
             "全打成了 setpoint，聚合方式随之错成 `last`。"
             "恒定的**测量值**必须仍然按 `mean` 聚合。判定依据见每条目的 "
             "`setpointEvidence.basis`。")
    L.append("")
    L.append("> **`needsLongerWindow`**：单日窗口内恒定 ≠ 真的恒定。"
             "设定值/配方类点位常在换模换型时才变化，标 `true` 的点位需 ≥7 天数据复核。")
    L.append("")

    L.append("## 8. 查询示例（Flux）")
    L.append("")
    for name, flux in influx["queryExamples"].items():
        L.append(f"**{name}**")
        L.append("")
        L.append("```flux")
        L.append(flux)
        L.append("```")
        L.append("")

    L.append("## 9. MQTT 回放契约")
    L.append("")
    L.append(f"- topic：`{mqtt['topic']}`，QoS `{mqtt['qos']}`")
    L.append(f"- 必填字段：{', '.join('`' + f + '`' for f in mqtt['requiredFields'])}")
    L.append(f"- 扩展字段：{', '.join('`' + f + '`' for f in mqtt['extFields'])}")
    L.append(f"- 兼容性：{mqtt['compatibility']}")
    L.append("")
    L.append("```json")
    import json as _json
    L.append(_json.dumps(mqtt["examplePayload"], ensure_ascii=False, indent=2))
    L.append("```")
    L.append("")

    L.append("## 10. 待人工补全")
    L.append("")
    L.append("以下信息**源数据中没有**，本文件不做任何编造：")
    L.append("")
    L.append("| 字段 | 状态 | 补全方式 |")
    L.append("| --- | --- | --- |")
    L.append("| `unit` 工程单位 | 全部待补 | `point_override.json` 的 `unit` |")
    L.append("| `lsl` / `usl` / `target` 工艺规格限 | 全部待补 | 同上，需工艺/MES 提供 |")
    L.append("| `isCtk` 是否关键特性 | 全部待补 | 同上 |")
    L.append("| `meaning` 物理含义确认 | 取源 CSV 名称，待确认 | 同上，确认后置 `meaningConfirmed: true` |")
    L.append("| `enumMap` 枚举值映射 | 候选待确认 | 同上 |")
    L.append("")
    L.append("```bash")
    L.append("python3 mqtt_project/build_dictionary.py --emit-pending   # 导出骨架")
    L.append("# 编辑 dict/point_override.json 后重新生成")
    L.append("python3 mqtt_project/build_dictionary.py --emit-doc")
    L.append("```")
    L.append("")

    return "\n".join(L) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = Paths()
    ap = argparse.ArgumentParser(
        description="生成长城压铸时序元信息词典（设备/点位/落库映射）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--input", default=str(p.default_csv), help="源 CSV 路径")
    ap.add_argument("--project-root", default=None, help="工程根目录")
    ap.add_argument("--sink-conf", default=str(p.sink_conf), help="落库配置")
    ap.add_argument("--device-conf", default=str(p.device_conf), help="设备主数据配置")
    ap.add_argument("--override", default=str(p.point_override), help="人工补全层路径")
    ap.add_argument("--value-source", default="errorValue",
                    choices=["errorValue", "pValue"])
    ap.add_argument("--round-ms", type=int, default=0)
    ap.add_argument("--invalid-values", default="-1e7")
    ap.add_argument("--limit", type=int, default=None, help="只扫描前 N 行（试跑）")
    ap.add_argument("--no-hash", action="store_true", help="跳过 SHA-256")
    ap.add_argument("--check", action="store_true", help="列出待人工补全项")
    ap.add_argument("--emit-doc", action="store_true", help="生成字段字典 Markdown")
    ap.add_argument("--emit-pending", action="store_true", help="导出待填骨架")
    ap.add_argument("--doc-out", default=None, help="文档输出路径")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--log-level", default="INFO")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    global LOG
    LOG = setup_logging("WARNING" if args.quiet else args.log_level)

    paths = Paths(args.project_root).ensure()
    csv_path = Path(args.input).expanduser().resolve()
    if not csv_path.exists():
        LOG.error("CSV 不存在：%s", csv_path)
        return 2

    sink_conf = load_json(Path(args.sink_conf), default={}) or {}
    device_conf = load_json(Path(args.device_conf), default={}) or {}
    override_conf = load_json(Path(args.override), default={}) or {}
    override_points: Dict[str, Dict[str, Any]] = override_conf.get("points") or {}

    influx_conf = sink_conf.get("influxdb") or {}
    mqtt_conf = sink_conf.get("mqtt") or {}
    bucket = influx_conf.get("bucket", "changcheng_line_ts")
    measurement = influx_conf.get("measurement", "equipment_ts")
    reject_measurement = influx_conf.get("rejectMeasurement", "equipment_ts_reject")
    mqtt_topic = mqtt_conf.get("topic", "/topic/cc/diecast/equipment/ts")
    line_code = (device_conf.get("line") or {}).get("lineCode", "CC-DIECAST")
    workshop = (device_conf.get("line") or {}).get("workshop", "压铸车间")

    invalid_values = tuple(
        float(x) for x in (args.invalid_values or "").split(",") if x.strip()
    ) or DEFAULT_INVALID_VALUES
    options = BuildOptions(
        value_source=args.value_source,
        round_ms=args.round_ms,
        invalid_values=invalid_values,
    )

    LOG.info("扫描源文件：%s", csv_path)
    accumulators, stats = scan(csv_path, options=options, limit=args.limit)
    LOG.info("发现 %d 个点位 / %d 台设备 / %d 行", len(accumulators), len(stats["deviceRows"]),
             stats["rows"])

    # 同名点位跨设备共用人工补全
    entries: List[Dict[str, Any]] = []
    for acc in accumulators.values():
        override = (override_points.get(acc.param_code) or {})
        entry = build_point_entry(
            acc,
            measurement=measurement,
            reject_measurement=reject_measurement,
            mqtt_topic=mqtt_topic,
            line_code=line_code,
            override=override,
        )
        entry["tsdb"]["bucket"] = bucket
        entry["joinDims"]["workshop"] = workshop
        entries.append(entry)
    entries.sort(key=lambda e: (e["deviceId"], e["paramCode"]))

    csv_sha = None if args.no_hash else sha256_file(csv_path)

    device_dict = build_device_dict(
        stats=stats, entries=entries, device_conf=device_conf, sink_conf=sink_conf,
        csv_path=csv_path, csv_sha=csv_sha,
    )
    ts_mapping = build_ts_mapping(
        entries=entries, device_dict=device_dict, sink_conf=sink_conf,
    )
    point_dict = {
        "_meta": {
            "generated_by": "mqtt_project/build_dictionary.py",
            "generated_at": now_utc8_text(),
            "dictVersion": DICT_VERSION,
            "sourceFile": str(csv_path),
            "sourceSha256": csv_sha,
            "description": "长城汽车压铸设备点位元信息词典：物理中文含义、物理量、值模式、"
                           "统计特征与落库映射",
            "fieldRule": {
                "meaning": "物理中文含义，初值取源 CSV property_name，"
                           "meaningConfirmed=true 表示人工确认过",
                "unit": "工程单位，null=待人工补全；unitCandidate 仅为推断提示，勿直接使用",
                "lsl/usl/target": "工艺规格限，null=待人工补全，需工艺/MES 提供",
                "valueMode": "static_config=恒定且有设定语义 / constant_measurement=恒定但无设定语义 / "
                             "state=开关量 / periodic_*=周期上报 / event_driven=事件驱动 / sparse=稀疏",
                "needsLongerWindow": "true=单日窗口恒定，需 ≥7 天数据复核（设定值/配方类常见）",
                "setpointEvidence": "isSetpoint/basis/confidence/nameHints —— 判定该点位是否工艺设定值的依据",
                "semantics": "instant=瞬时量 / setpoint=设定值 / state=状态 / cumulative=累计量",
                "aggregation": "建议聚合方式，last 仅用于确认过的设定值/状态，恒定测量值仍取 mean",
                "enumMapCandidate": "仅 SWITCH 点位给出；ANALOG 点位不因「只出现过 0/1」而被当成开关量",
                "joinDims": "deviceName/lineCode/workshop —— 不是 tag，查询期从 device_dictionary 关联",
            },
            "note": "生成物。人工补充写 dict/point_override.json，重跑不会丢失。",
        },
        "summary": {
            "pointCount": len(entries),
            "byDevice": {
                dev: sum(1 for e in entries if e["deviceId"] == dev)
                for dev in sorted({e["deviceId"] for e in entries})
            },
            "byCategory": {
                c: sum(1 for e in entries if e["category"] == c)
                for c in sorted({e["category"] for e in entries})
            },
            "byValueMode": {
                m: sum(1 for e in entries if e["valueMode"] == m)
                for m in sorted({e["valueMode"] for e in entries})
            },
            "byPhysicalQuantity": {
                q: sum(1 for e in entries if e["physicalQuantity"] == q)
                for q in sorted({e["physicalQuantity"] for e in entries})
            },
            "bySemantics": {
                s: sum(1 for e in entries if e["semantics"] == s)
                for s in sorted({e["semantics"] for e in entries})
            },
            "byAggregation": {
                a: sum(1 for e in entries if e["aggregation"] == a)
                for a in sorted({e["aggregation"] for e in entries})
            },
            "pending": {
                "unit": sum(1 for e in entries if not e["unit"]),
                "limits": sum(1 for e in entries if e["lsl"] is None and e["usl"] is None),
                "meaningUnconfirmed": sum(1 for e in entries if not e["meaningConfirmed"]),
                "needsLongerWindow": sum(1 for e in entries if e["needsLongerWindow"]),
                "setpointUnconfirmed": sum(
                    1 for e in entries
                    if e["setpointEvidence"]["isSetpoint"]
                    and e["setpointEvidence"]["confidence"] != "high"
                ),
                "enumUnconfirmed": sum(
                    1 for e in entries
                    if e["enumMapCandidate"] and e["enumSource"] != "manual"
                ),
            },
        },
        "points": {f'{e["deviceId"]}|{e["paramCode"]}': e for e in entries},
    }

    save_json(paths.device_dict, device_dict)
    save_json(paths.point_dict, point_dict)
    save_json(paths.ts_mapping, ts_mapping)
    LOG.info("已生成：%s", paths.device_dict)
    LOG.info("已生成：%s", paths.point_dict)
    LOG.info("已生成：%s", paths.ts_mapping)

    if not args.quiet:
        print(f"\n✅ 词典生成完成：{len(entries)} 个点位 / "
              f"{device_dict['summary']['deviceCount']} 台设备")
        print(f"   {paths.device_dict}")
        print(f"   {paths.point_dict}")
        print(f"   {paths.ts_mapping}")

    if args.emit_pending:
        emit_pending(entries, device_dict, Path(args.override))

    if args.emit_doc:
        doc_path = Path(args.doc_out) if args.doc_out else (
            paths.docs / "压铸设备时序数据_字段字典.md"
        )
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        doc_path.write_text(render_doc(device_dict=device_dict, entries=entries,
                                       ts_mapping=ts_mapping), encoding="utf-8")
        LOG.info("已生成文档：%s", doc_path)
        if not args.quiet:
            print(f"   {doc_path}")

    if args.check:
        pending = check_pending(entries, device_dict)
        if not args.quiet:
            print(f"待办合计：{pending} 项\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
