#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把长城压铸点位词典导出成 deepagent_plc 的 ``influxdb-skill/schema`` 契约。

为什么要导出
------------
``dict/*.json`` 是长城项目自己的真相源（自包含、可离线、不依赖别的仓库）。
但排障时我们希望 deepagent 的 Agent 也能直接答「这个 bucket 有哪些点位、
单位是什么、该怎么写 Flux」。deepagent 侧已有的约定是
``skills/influxdb-skill/schema/<line>.json`` + ``db_schema/loader.py``，
所以这里做一层**只读投影**：真相源还是 ``dict/``，导出物是派生产物。

存储模型差异（重要，不要硬套）
------------------------------
deepagent 现有 3 条线（``seat_line`` / ``seat_rail`` / ``foam_line``）是
**一个工位 = 一个 measurement**，字段固定。长城压铸用的是
**单 measurement 长表**：``measurement=equipment_ts``，点位身份是
tag 组合 ``(deviceId, paramCode)``，取值统一落在 ``paramValue``。

因此本导出：

* ``measurements.equipment_ts`` 描述长表的通用 tag/field 集合（loader 可用）
* ``measurements.equipment_ts.series_catalog`` 承载 78 个点位的完整目录
* ``_meta.measurement_note`` 明确写清「这是长表，不是一工位一 measurement」，
  防止下游 Agent 按工位名去 ``from(bucket)|> filter(_measurement=="FS01")``

诚实性约定
----------
``unit`` / ``lsl`` / ``usl`` / ``target`` 在真相源里是 ``null``（源 CSV 不含），
导出时**保持 null**，另给 ``unit_candidate`` 与 ``*_source: "pending"``，
绝不为了「看起来完整」编造工程量纲。

用法::

    # 只生成 dict/exports/changcheng_diecast.schema.json
    python3 export_skill_schema.py

    # 顺手校验导出物能否被 loader 正确读出
    python3 export_skill_schema.py --validate-with /root/projects/shiyu_project/deepagent_plc

    # 安装到本工程的技能目录（推荐）
    python3 export_skill_schema.py --install-to /root/projects/changcheng_project
    #   → <工程根>/skills/cc-influxdb-skill/schema/changcheng_diecast.json

    # 安装到 deepagent 仓库（保持旧用法可用）
    python3 export_skill_schema.py --install-to /root/projects/shiyu_project/deepagent_plc \
        --skill-name influxdb-skill
"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ts_common import load_json, now_utc8_text, save_json, setup_logging  # noqa: E402
from tsdb_schema import (                                              # noqa: E402
    FIELD_KEYS, FLUX_SHIFT_EXPR, MEASUREMENT_MODEL, OPTIONAL_FIELD_KEYS,
    REJECT_FIELD_KEYS, REJECT_OPTIONAL_FIELD_KEYS, REJECT_TAG_KEYS,
    RESERVED_MEASUREMENTS, SERIES_IDENTITY, SERIES_KEY_NOTE,
    SHIFT_AS_FIELD_NOTE, TAG_IMMUTABILITY_NOTE, TAG_KEYS, TIMEZONE_NOTE,
    describe_schema,
)

LOG = logging.getLogger("changcheng.export")

SCHEMA_NAME = "changcheng_diecast"

# tag 的静态语义（长表里 tag 都是「标识」，没有业务累加含义）
#
# 只有 TAG_KEYS 里的三个键会真的写进 tag。其余维度见 _JOIN_DIM_META：
# 它们**不是 tag**，查询时从 dict/device_dictionary.json join，或由 _time 现算。
_TAG_META: Dict[str, Dict[str, Any]] = {
    "deviceId": {
        "type": "string", "unit": "string", "meaning": "设备唯一编号（源 CSV 的 device_id）",
        "example": "`SP-YZ-JQ0443`",
    },
    "paramCode": {
        "type": "string", "unit": "code", "meaning": "点位编码（源 CSV 的 pId，统一大写）",
        "example": "`AT_P_NACC_A1`",
    },
    "dataType": {
        "type": "string", "unit": "enum", "meaning": "点位数据类型（由点位定义决定，永不变）",
        "example": "`ANALOG` / `SWITCH`",
    },
}

# 非 tag 维度：不进 series key，查询期 join / 现算
_JOIN_DIM_META: Dict[str, Dict[str, Any]] = {
    "deviceName": {
        "type": "string", "meaning": "设备名称（源 CSV 的 device_name）",
        "source": "dict/device_dictionary.json 由 deviceId join",
        "example": "`11#布勒压铸机`",
    },
    "lineCode": {
        "type": "string", "meaning": "产线编号",
        "source": "dict/device_dictionary.json 由 deviceId join",
        "example": "`CC-DIECAST`",
    },
    "workshop": {
        "type": "string", "meaning": "车间",
        "source": "dict/device_dictionary.json 由 deviceId join",
        "example": "`压铸车间`",
    },
    "shift": {
        "type": "string", "meaning": "班次（08:00-20:00 为 A 白班，其余 B 夜班）",
        "source": "field（已随行写入）+ 查询期可由 _time 现算",
        "example": "`A` / `B`",
    },
}

_FIELD_META: Dict[str, Dict[str, Any]] = {
    "paramValue": {
        "type": "float", "unit": "见 point_dictionary.unit", "semantics": "instant",
        "aggregation": "last", "meaning": "点位取值（源 errorValue 全精度，缺失时回退 pValue）",
        "example": "`149.70131`",
    },
    "tsUtc8": {
        "type": "string", "unit": "datetime", "semantics": "instant",
        "aggregation": "last", "optional": True,
        "meaning": "采集时刻文本，格式 yyyy-MM-ddTHH:mm:ss.fffZ；"
                   "**末尾 Z 表示北京时间（UTC+8），不是 UTC**。"
                   "**可选 field，默认不写**：它与 _time 只差固定 +8h，"
                   "写全量约 2.2 GB/年，且字符串不可聚合",
        "example": "`2026-08-01T00:00:01.001Z`",
    },
    "batchId": {
        "type": "string", "unit": "string", "semantics": "instant",
        "aggregation": "last", "meaning": "源 CSV 的采集批次号（id 列，非唯一，仅供追溯）",
        "example": "`1ab2912be96a4102bdcadfee6a55a416`",
    },
    "arriveLagMs": {
        "type": "integer", "unit": "ms", "semantics": "instant",
        "aggregation": "mean", "meaning": "采集到到达的延迟（arriveTime - collectTime），用于链路健康度",
        "example": "`3`",
    },
    "shift": {
        "type": "string", "unit": "enum", "semantics": "instant",
        "aggregation": "last",
        "meaning": "班次 A/B。**是 field 不是 tag**：进 tag 会把 78 条序列拆成 156 条，"
                   "使 derivative()/difference() 在换班点断流",
        "example": "`A`",
    },
}


def build_tags() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for name in TAG_KEYS:
        meta = _TAG_META.get(name, {})
        out.append({
            "name": name,
            "storage_class": "tag",
            "type": meta.get("type", "string"),
            "semantics": "instant",
            "aggregation": "last",
            "unit": meta.get("unit", "string"),
            "meaning": meta.get("meaning", ""),
            "example": meta.get("example", ""),
        })
    return out


def build_fields() -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for name in FIELD_KEYS:
        meta = _FIELD_META.get(name, {})
        out.append({
            "name": name,
            "storage_class": "field",
            "type": meta.get("type", "string"),
            "semantics": meta.get("semantics", "instant"),
            "aggregation": meta.get("aggregation", "last"),
            "unit": meta.get("unit", "string"),
            "meaning": meta.get("meaning", ""),
            "example": meta.get("example", ""),
        })
    return out


def build_optional_fields() -> List[Dict[str, Any]]:
    """可选 field（写入开关控制，默认关闭）。单列出来，避免被当成必需字段。"""
    out: List[Dict[str, Any]] = []
    for name in OPTIONAL_FIELD_KEYS:
        meta = _FIELD_META.get(name, {})
        out.append({
            "name": name,
            "storage_class": "field",
            "optional": True,
            "type": meta.get("type", "string"),
            "semantics": meta.get("semantics", "instant"),
            "aggregation": meta.get("aggregation", "last"),
            "unit": meta.get("unit", "string"),
            "meaning": meta.get("meaning", ""),
            "example": meta.get("example", ""),
            "switch": "conf/ts_sink.json → influxdb.writeTsUtc8（或环境变量 CC_WRITE_TS_UTC8）",
        })
    return out


def build_series_catalog(points: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """78 个点位的完整目录：``{deviceId: {paramCode: {...}}}``。"""
    catalog: Dict[str, Any] = {}
    for key, p in sorted(points.items()):
        device_id = p.get("deviceId") or key.split("|", 1)[0]
        param_code = p.get("paramCode") or key.split("|", 1)[1]
        dev = catalog.setdefault(device_id, {
            "device_name": p.get("deviceName"),
            "dId": p.get("dId"),
            "points": {},
        })
        stats = p.get("stats") or {}
        dev["points"][param_code] = {
            "property_name": p.get("propertyName"),
            "property_name_raw": p.get("propertyNameRaw"),
            "meaning": p.get("meaning"),
            "meaning_source": p.get("meaningSource"),
            "meaning_confirmed": p.get("meaningConfirmed"),
            # —— 以下刻意保持 null：源 CSV 不含工程信息，不做推测 ——
            "unit": p.get("unit"),
            "unit_candidate": p.get("unitCandidate"),
            "unit_source": p.get("unitSource"),
            "target": p.get("target"),
            "lsl": p.get("lsl"),
            "usl": p.get("usl"),
            "limit_source": p.get("limitSource"),
            # —— 可推断项 ——
            "data_type": p.get("dataType"),
            "physical_quantity": p.get("physicalQuantity"),
            "value_mode": p.get("valueMode"),
            "needs_longer_window": p.get("needsLongerWindow"),
            "semantics": p.get("semantics"),
            "aggregation": p.get("aggregation"),
            "setpoint_like": (p.get("setpointEvidence") or {}).get("isSetpoint"),
            "setpoint_evidence": p.get("setpointEvidence"),
            "decimals": p.get("decimals"),
            "category": p.get("category"),
            "data_quality": p.get("dataQuality"),
            "usable_for_statistics": p.get("usableForStatistics"),
            "invalid_values": p.get("invalidValues"),
            "invalid_rows": p.get("invalidRows"),
            "enum_candidate": p.get("enumMapCandidate"),
            "sample_count": stats.get("count"),
            "value_range": [stats.get("min"), stats.get("max")],
            "mean": stats.get("mean"),
            "distinct_values": stats.get("distinct"),
            "interval_p50_ms": stats.get("intervalP50Ms"),
            "interval_p95_ms": stats.get("intervalP95Ms"),
            "first_ts_local": stats.get("firstTsLocal"),
            "last_ts_local": stats.get("lastTsLocal"),
            "mqtt_topic": (p.get("mqtt") or {}).get("topic"),
        }
    return catalog


def build_schema(*, points: Dict[str, Dict[str, Any]],
                 device_dict: Dict[str, Any],
                 ts_mapping: Dict[str, Any],
                 sink_conf: Dict[str, Any]) -> Dict[str, Any]:
    influx = sink_conf.get("influxdb") or {}
    bucket = influx.get("bucket", "changcheng_line_ts")
    measurement = influx.get("measurement", "equipment_ts")
    reject = influx.get("rejectMeasurement", "equipment_ts_reject")
    line = (device_dict.get("line") or {})
    devices = device_dict.get("devices") or []

    by_quality: Dict[str, int] = {}
    for p in points.values():
        q = str(p.get("dataQuality") or "unknown")
        by_quality[q] = by_quality.get(q, 0) + 1

    schema = {
        "line": SCHEMA_NAME,
        "bucket": bucket,
        "aliases": ["changcheng", "长城", "长城汽车", "压铸", "diecast", "buhler",
                    "equipment_ts", bucket],
        "default": False,
        "retention_days": int(influx.get("retentionDays") or 365),
        "description": (
            "长城汽车压铸车间设备时序数据。单 measurement 长表："
            f"measurement={measurement}，点位身份 = tag(deviceId, paramCode)，"
            "取值统一落在 paramValue。覆盖压铸机 / 加工中心 / 清洗机 / 拧紧机四台设备，"
            "数据日期 2026-08-01（北京时间整日）。"
        ),
        "measurement_model": MEASUREMENT_MODEL,
        "measurement_prefix": "equipment",
        "takt_time_s": None,
        # 顶层 common_* 保持空：loader 的 get_measurement_fields 只读
        # measurement 内部的 common_tags/tags/common_fields/fields，
        # 把 tag 放顶层会导致 get_measurement_fields 返回 0 项。
        "common_tags": [],
        "common_fields": [],
        "field_semantics": {
            name: {
                "semantics": _FIELD_META[name]["semantics"],
                "storage_class": "field",
                "unit": _FIELD_META[name]["unit"],
                "aggregation": _FIELD_META[name]["aggregation"],
                "meaning": _FIELD_META[name]["meaning"],
            }
            for name in FIELD_KEYS if name in _FIELD_META
        },
        "measurements": {
            measurement: {
                "name": "设备时序长表（全部点位共用一张表）",
                "type": "long_table",
                "mqtt_topic": (sink_conf.get("mqtt") or {}).get("topic"),
                "upstream": [],
                "downstream": [],
                "common_tags": [],
                "common_fields": [],
                "tags": build_tags(),
                "fields": build_fields(),
                "optional_fields": build_optional_fields(),
                "join_dimensions": [
                    {"name": name, "storage_class": "join", **meta}
                    for name, meta in _JOIN_DIM_META.items()
                ],
                "series_dimensions": list(SERIES_IDENTITY),
                "series_key": list(TAG_KEYS),
                "series_key_note": SERIES_KEY_NOTE,
                "tag_immutability": TAG_IMMUTABILITY_NOTE,
                "shift_note": SHIFT_AS_FIELD_NOTE,
                "flux_shift_expr": FLUX_SHIFT_EXPR,
                "series_count": len(points),
                "device_count": len(devices),
                "device_ids": [d.get("deviceId") for d in devices],
                "point_ids": sorted(points.keys()),
                "series_catalog": build_series_catalog(points),
                "query_hint": (
                    f'from(bucket:"{bucket}") |> range(start: -1d) '
                    f'|> filter(fn:(r)=> r._measurement=="{measurement}" '
                    f'and r.deviceId=="SP-YZ-JQ0443" and r.paramCode=="AT_P_NACC_A1") '
                    f'|> keep(columns:["_time","_field","_value"])'
                ),
            },
            reject: {
                "name": "拒绝/异常行（无效哨兵、结构坏行）",
                "type": "audit",
                "mqtt_topic": None,
                "upstream": [measurement],
                "downstream": [],
                "tags": [
                    {"name": "deviceId", "storage_class": "tag", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "string"},
                    {"name": "paramCode", "storage_class": "tag", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "code"},
                    {"name": "reason", "storage_class": "tag", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "enum",
                     "meaning": "拒绝原因", "example": "`invalid_marker` / `bad_timestamp`"},
                ],
                "fields": [
                    {"name": "rawValue", "storage_class": "field", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "string",
                     "meaning": "被拒的原始取值文本"},
                    {"name": "detail", "storage_class": "field", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "string",
                     "meaning": "拒绝详情（含 csvLine 定位）"},
                    {"name": "shift", "storage_class": "field", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "enum"},
                    {"name": "batchId", "storage_class": "field", "type": "string",
                     "semantics": "instant", "aggregation": "last", "unit": "string"},
                ],
                "optional_fields": [
                    {"name": "deviceName", "storage_class": "field", "optional": True,
                     "type": "string", "semantics": "instant", "aggregation": "last",
                     "unit": "string", "meaning": "设备名称（方便人工排查，非必要）"},
                    {"name": "tsUtc8", "storage_class": "field", "optional": True,
                     "type": "string", "semantics": "instant", "aggregation": "last",
                     "unit": "datetime",
                     "meaning": "采集时刻文本（北京时间，末尾 Z）"},
                ],
                "reserved_note": "只看主表会漏掉这 4,320 行；无效率类核查必须同时查 reject 表",
            },
        },
        "_meta": {
            "generatedAt": now_utc8_text(),
            "generator": "changcheng_project/mqtt_project/export_skill_schema.py",
            "sourceOfTruth": "changcheng_project/dict/{device_dictionary,point_dictionary,ts_mapping}.json",
            "note": "本文件是派生投影，真相源在长城项目 dict/ 下；改配置请改 dict/ 后重新导出",
            "measurementNote": (
                "本 bucket 用**单 measurement 长表**，不是「一工位一 measurement」。"
                "所有点位共用 measurement=equipment_ts，靠 tag(deviceId,paramCode) 区分序列。"
                "按工位名 filter _measurement 一定查不到数据。"
            ),
            "timezoneNote": TIMEZONE_NOTE,
            "honesty": {
                "unit": "源 CSV 不含工程量纲，全部为 null，另给 unit_candidate 供人工确认",
                "limits": "lsl/usl/target 全部为 null，需接入工艺标准表后回填",
                "meaning": "meaning 暂等于源 property_name，meaning_confirmed=false",
            },
            "reservedMeasurements": {
                name: {
                    "status": spec.get("status"),
                    "purpose": spec.get("purpose"),
                    "blocker": spec.get("blocker"),
                }
                for name, spec in RESERVED_MEASUREMENTS.items()
            },
            "downsample": {
                "enabled": True,
                "task_name": "cc_diecast_rollup_1m_mean",
                "generator": "changcheng_project/mqtt_project/create_downsample_tasks.py",
                "source_measurement": measurement,
                "target_bucket": f"{bucket}_1m",
                "target_measurement": f"{measurement}_1m",
                "fields": ["paramMean", "sampleCount"],
                "window": "1m",
                "offset": "30s",
                "policy": "只聚合 intervalP50 < 30s 的点位；恒定/开关/无效率点位不降采样",
                "timeSrc": "_start",
                "timeNote": (
                    "aggregateWindow 默认 timeSrc=_stop，会把 _time 记成窗口结束时刻，"
                    "导致与原始表按分钟对齐时整体偏移一个窗口；本任务显式指定 "
                    "timeSrc: \"_start\"，rollup 的 _time == 窗口起点。"
                ),
                "alignNote": (
                    "任务用 date.truncate(t: now(), unit: 1m) 把 now() 向下取整到窗口边界，"
                    "range 两端因此严格落在窗口边界；不能写 range(start: -task.every)，"
                    "那会让 aggregateWindow 算出半个窗口并覆盖已算好的值。"
                ),
            },
            "counts": {
                "devices": len(devices),
                "points": len(points),
                "byDataQuality": by_quality,
            },
            "storageSchema": describe_schema(),
            "relation": {
                "deviceToSeries": (ts_mapping.get("deviceToSeries") or [])[:5],
                "pointToSeriesCount": len(ts_mapping.get("pointToSeries") or []),
                "mqtt": ts_mapping.get("mqtt"),
            },
            "line": line,
        },
    }

    # 预留 measurement：先把结构定下来，下游不要自行拼临时表。
    # type=reserved 是明确信号 —— 表还不存在数据，查不到东西不是故障。
    for res_name, spec in RESERVED_MEASUREMENTS.items():
        schema["measurements"][res_name] = {
            "name": spec.get("purpose"),
            "type": "reserved",
            "status": spec.get("status"),
            "blocker": spec.get("blocker"),
            "note": spec.get("note"),
            "mqtt_topic": None,
            "upstream": [],
            "downstream": [],
            "common_tags": [],
            "common_fields": [],
            "time_semantics": spec.get("time"),
            "tags": [
                {"name": t, "storage_class": "tag", "type": "string",
                 "semantics": "instant", "aggregation": "last", "unit": "code"}
                for t in spec.get("tags") or []
            ],
            "fields": [
                {"name": f, "storage_class": "field", "type": "string",
                 "semantics": "instant", "aggregation": "last", "unit": "string"}
                for f in spec.get("fields") or []
            ],
        }
    return schema


# ---------------------------------------------------------------------------
# 校验 / 安装
# ---------------------------------------------------------------------------
def validate_with_loader(schema_path: Path, deepagent_root: Path) -> int:
    """用 deepagent 自己的 ``db_schema.loader`` 读一遍导出物，证明契约对得上。"""
    root = deepagent_root.expanduser().resolve()
    ds = root / "db_schema"
    if not (ds / "loader.py").exists():
        LOG.error("找不到 %s/loader.py，跳过校验", ds)
        return 2
    sys.path.insert(0, str(ds))
    try:
        loader = importlib.import_module("loader")
    except Exception as exc:                                     # noqa: BLE001
        LOG.error("导入 loader 失败：%s", exc)
        return 2

    # 让 loader 指向临时目录，只保留我们的这一个 schema
    tmp_dir = schema_path.parent / "_loader_probe"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for old in tmp_dir.glob("*.json"):
        old.unlink()
    # 必须存成 <line>.json：loader 用 path.stem 作 key，
    # 直接拷 changcheng_diecast.schema.json 会得到 stem="changcheng_diecast.schema"
    shutil.copy2(schema_path, tmp_dir / f"{SCHEMA_NAME}.json")
    loader.INFLUX_SCHEMA_DIR = tmp_dir
    loader.clear_cache()

    errors = 0
    try:
        all_schemas = loader.load_all_influx_schemas()
        line = SCHEMA_NAME
        if line not in all_schemas:
            LOG.error("loader 未能加载 %s", line)
            return 1
        sc = all_schemas[line]
        LOG.info("loader 读到 line=%s bucket=%s measurements=%s",
                 sc.get("line"), sc.get("bucket"), list(sc.get("measurements", {})))
        for req in ("line", "bucket", "description", "measurements"):
            if not sc.get(req):
                LOG.error("缺必需键：%s", req)
                errors += 1
        bucket = loader.get_line_bucket(line)
        LOG.info("get_line_bucket      → %s", bucket)
        for meas in sc.get("measurements", {}):
            fields = loader.get_measurement_fields(line, meas)
            tags = loader.get_measurement_fields(line, meas, storage_class="tag")
            LOG.info("get_measurement_fields(%s) → %d 项（tag %d）", meas, len(fields), len(tags))
            if meas == sc.get("measurement_prefix") or meas == "equipment_ts":
                names = {f["name"] for f in fields}
                missing = set(TAG_KEYS) - names
                if missing:
                    LOG.error("%s 缺 tag：%s", meas, sorted(missing))
                    errors += 1
        sem = loader.get_field_semantics(line, "paramValue")
        if sem is None:
            LOG.error("get_field_semantics(paramValue) 返回 None")
            errors += 1
        else:
            LOG.info("get_field_semantics(paramValue) → %s", sem.get("meaning"))
        LOG.info("measurements 列表 → %s", loader.list_measurements(line))
    finally:
        for old in tmp_dir.glob("*.json"):
            old.unlink()
        try:
            tmp_dir.rmdir()
        except OSError:
            pass
        loader.clear_cache()

    if errors:
        LOG.error("loader 校验失败：%d 项", errors)
        return 1
    LOG.info("loader 校验通过 ✓")
    return 0


DEFAULT_SKILL_NAME = "cc-influxdb-skill"


def install_to(schema_path: Path, root: Path,
               skill_name: str = DEFAULT_SKILL_NAME) -> int:
    """把导出物安装到 ``<root>/skills/<skill_name>/schema/<SCHEMA_NAME>.json``。

    ``root`` 既可传工程根（``changcheng_project``）也可传 deepagent 仓库根 ——
    两者下面都是 ``skills/<name>/schema``；若直接传技能目录本身也认。

    与旧版差异：目标目录不存在时**自动创建**。本工程首次安装属于正常情况，
    以前需要先手工 mkdir 才能用 ``--install-to``，是个多余的踩坑点。
    """
    base = root.expanduser().resolve()
    skill_dir = base if base.name == skill_name else (base / "skills" / skill_name)
    target_dir = skill_dir / "schema"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / f"{SCHEMA_NAME}.json"
    shutil.copy2(schema_path, dest)
    LOG.info("已安装：%s", dest)
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    from paths import Paths

    p = Paths()
    ap = argparse.ArgumentParser(
        prog="export_skill_schema.py",
        description="导出长城压铸 schema 到 deepagent influxdb-skill 契约",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--project-root", default=None, help="工程根目录")
    ap.add_argument("--dict-dir", default=None, help="词典目录（默认 dict/）")
    ap.add_argument("--conf", default=None, help="落库配置（默认 conf/ts_sink.json）")
    ap.add_argument("--out", default=None,
                    help=f"导出路径（默认 {p.schema_export}）")
    ap.add_argument("--validate-with", default=None, metavar="DEEPAGENT_ROOT",
                    help="用该仓库的 db_schema/loader.py 校验导出物")
    ap.add_argument("--install-to", default=None, metavar="ROOT",
                    help="安装到 <ROOT>/skills/<skill-name>/schema/（ROOT 传工程根或 deepagent 仓库根）")
    ap.add_argument("--skill-name", default=DEFAULT_SKILL_NAME,
                    help=f"安装目标技能目录名（默认 {DEFAULT_SKILL_NAME}）")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--log-level", default="INFO")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    global LOG
    LOG = setup_logging(args.log_level)

    from paths import Paths
    paths = Paths(args.project_root).ensure()

    dict_dir = Path(args.dict_dir).expanduser().resolve() if args.dict_dir else paths.dict
    point_dict = load_json(dict_dir / "point_dictionary.json", default=None)
    device_dict = load_json(dict_dir / "device_dictionary.json", default=None)
    ts_mapping = load_json(dict_dir / "ts_mapping.json", default=None)
    sink_conf = load_json(Path(args.conf) if args.conf else paths.sink_conf, default=None)

    for name, obj in (("point_dictionary.json", point_dict),
                      ("device_dictionary.json", device_dict)):
        if obj is None:
            LOG.error("缺少 %s（先运行 build_dictionary.py）", dict_dir / name)
            return 2
    ts_mapping = ts_mapping or {}
    sink_conf = sink_conf or {}

    points: Dict[str, Dict[str, Any]] = (point_dict or {}).get("points") or {}
    if not points:
        LOG.error("点位词典为空")
        return 2

    schema = build_schema(points=points, device_dict=device_dict or {},
                          ts_mapping=ts_mapping, sink_conf=sink_conf)

    out_path = Path(args.out) if args.out else paths.schema_export
    save_json(out_path, schema)
    if not args.quiet:
        LOG.info("已导出 schema：%s（%d 点位 / %d 设备）",
                 out_path, len(points), len(schema["_meta"]["line"].get("devices") or [])
                 or schema["_meta"]["counts"]["devices"])
        LOG.info("文件大小：%.1f KB", out_path.stat().st_size / 1024)

    rc = 0
    if args.validate_with:
        rc = validate_with_loader(out_path, Path(args.validate_with))
        if rc != 0:
            return rc
    if args.install_to:
        rc = install_to(out_path, Path(args.install_to), skill_name=args.skill_name)
        if rc != 0:
            return rc
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
