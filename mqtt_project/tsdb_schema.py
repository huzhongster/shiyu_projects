#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序库 —— 存储模型定义（单一真相源）。

``build_dictionary.py`` / ``ingest_csv_to_tsdb.py`` / ``export_skill_schema.py``
三方共用本模块，保证「词典里写的」与「实际落库的」永远一致。

================== 存储模型：单 measurement 长表 ==================

    bucket      : changcheng_line_ts   (retention 365d)
    measurement : equipment_ts
    tags        : deviceId, paramCode, dataType              ← 仅 3 个，全部不可变
    fields      : paramValue(float), batchId(string),
                  arriveLagMs(int), shift(string)            ← shift 是 field 不是 tag
                  [tsUtc8(string) —— 可选，默认不写]
    time        : collectTime（epoch 毫秒，直接写入，**不做任何时区换算**）

================== 序列标识的**真相**（earlier 版本的文档此处有误） ==================

InfluxDB 的 series key = ``measurement`` + **全部 tag 键值对**，不是「业务上
关心的那两列」。所以：

* 只要有 **任何一个** tag 的取值发生变化，就产生 **另一条独立序列**；
* tag 取值 **不可修改**（InfluxDB 无 UPDATE），只能删除整条序列重写；
* 因此 tag 集合必须是「**永不变化**」的维度。

早前版本把 ``deviceName`` / ``lineCode`` / ``workshop`` / ``shift`` 都放进 tag，
后果分别是：

- ``deviceName`` 改名（「11#布勒压铸机」→「JQ0443 压铸机」）→ 新序列与旧序列
  并存，``pivot`` 出双列、``derivative`` 在切换点断裂、SPC 静默失真；
- ``lineCode`` / ``workshop`` 各自只有 1 个取值，零选择性，纯属归一化负债；
- ``shift`` 由代码里硬编码的 08:00/20:00 推导 → 78 个点位被拆成 156 条序列，
  ``difference()``/``derivative()`` 在 20:00 处断流；**改一次班次规则就要
  回刷全部历史**。

现在 tag 只剩 ``deviceId`` / ``paramCode`` / ``dataType``（78 条序列），
``shift`` 降级为 **field**（field 不参与序列键，改规则只需重算不需回刷），
``deviceName`` / ``lineCode`` / ``workshop`` 一律从
``dict/device_dictionary.json`` join，不再进时序库。

================== 为什么是长表而不是宽表 ==================

1. **源数据本身就是长表**：CSV 一行就是一个 (设备, 点位, 时刻) 的取值，
   直接落库零转换、零丢信息。
2. **点位数会变**：78 个点位只是当前快照，新增点位在长表里是新增 tag 值，
   不需要 DDL；宽表则要 ALTER 表结构，InfluxDB 上几乎不可维护。
3. **SPC/CPK 天生按 paramCode 过滤**：``filter(fn:(r) => r.paramCode == "X")``
   即可拿到单参数序列，宽表反而要先 pivot。
4. **序列基数可控**：78 点位 × 2 数据类型 ≤ 78 条实际序列，远低于
   InfluxDB 的经验风险线。
5. 需要宽表视图时用 Flux ``pivot()`` 现场转，不牺牲存储。

================== 设计取舍（相对江淮 M6 的改进） ==================

- **不把 ``lsl``/``usl`` 写进时序库**：规格上下限是主数据而非时序数据，
  每行重复写一遍既膨胀存储又制造「改规格要回刷历史」的伪需求。
  它们保存在 ``dict/point_dictionary.json``（后续可同步到 MySQL
  ``process_param_std``）。需要时在查询层 join。
- **不把 ``quality`` 作为 tag**：质量标记若进 tag，会把同一点位序列拆成
  「good / bad」两条，破坏 SPC 连续性。坏行改写入独立的
  ``equipment_ts_reject`` measurement，主序列始终干净。
- **``tsUtc8`` 降为可选 field**（默认不写）：它只与 ``_time`` 相差固定 +8 小时，
  208k 行/天 × ≈30 B ≈ 6 MB/天 ≈ 2.2 GB/年，且字符串不可聚合、不能进
  ``aggregateWindow``。原始时序库以 ``_time`` 为唯一时间真相；人可读的
  北京时间由查询层 ``time(v: r._time, location: {zone:"Asia/Shanghai"})``
  现算，或直接读 MQTT payload 里的 ``tsUtc8``。
  **注意**：InfluxDB 按 (series, time) 合并字段，已写入的 ``tsUtc8`` 不会因
  改开关而消失；要彻底去掉必须重建 bucket（见 ``--recreate-bucket``）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

from ts_common import TsEvent

# ---------------------------------------------------------------------------
# 主 measurement
# ---------------------------------------------------------------------------
#: tag 键（低基数、**永不变更**的维度）。顺序即文档/导出顺序。
#:
#: 只保留三个真正不变的维度。**新增 tag 会让历史数据变成另一条序列**，
#: 所以任何带「可能改名 / 可能改规则」性质的维度都不得进这里。
TAG_KEYS: Tuple[str, ...] = (
    "deviceId",      # 设备编号 SP-YZ-JQ0443（4 个，出厂编码永不改）
    "paramCode",     # 点位编码 AT_P_NACC_A1（78 个，PLC 变量名）
    "dataType",      # ANALOG / SWITCH（2 个，由点位定义决定）
)

#: field 键（可聚合的度量/上下文）。每个点位写入完整集合，不留稀疏 field。
FIELD_KEYS: Tuple[str, ...] = (
    "paramValue",    # float —— 唯一的主测点值（取值来自 errorValue/pValue）
    "batchId",       # str   —— 源 CSV 的采集批次号（**非唯一**，仅供追溯）
    "arriveLagMs",   # int   —— arriveTime - collectTime，链路时延体检
    "shift",         # str   —— 班次 A/B/C，**field 而非 tag**（见下）
)

#: 可选 field（写入开关控制，默认关闭）。不进 :data:`FIELD_KEYS` 以免被
#: 「必须写入完整字段集」的逻辑误当成必需字段。
OPTIONAL_FIELD_KEYS: Tuple[str, ...] = (
    "tsUtc8",        # str —— 原始东八区壁钟串，便于人工核对；与 _time 冗余
)

#: 拒绝行 measurement 的 tag/field
REJECT_TAG_KEYS: Tuple[str, ...] = ("deviceId", "paramCode", "reason")
REJECT_FIELD_KEYS: Tuple[str, ...] = ("rawValue", "detail", "shift", "batchId")
REJECT_OPTIONAL_FIELD_KEYS: Tuple[str, ...] = ("deviceName", "tsUtc8")

#: 业务上「哪两个 tag 唯一确定一个测点」—— 仅用于把
#: ``deviceId|paramCode`` 映射到一条业务序列（词典/报表分组）。
#:
#: **不要把它当成 InfluxDB 的 series key。** InfluxDB 的 series key 是
#: ``measurement + 全部 tag 键值``，见 :data:`SERIES_KEY_NOTE`。
SERIES_IDENTITY: Tuple[str, ...] = ("deviceId", "paramCode")

#: 关于 series key 的权威说明（写入词典与 skill schema，防止再被误读）
SERIES_KEY_NOTE = (
    "InfluxDB 的 series key = measurement + 全部 tag 键值对（而非业务上的 "
    "deviceId+paramCode 两列）。任何一个 tag 取值变化都会产生新的独立序列，"
    "且 tag 不可 UPDATE（改 tag = 删序列重写）。因此 TAG_KEYS 只保留 "
    "deviceId/paramCode/dataType 三个永不变的维度；deviceName、lineCode、"
    "workshop 从 dict/device_dictionary.json join；shift 用 field 承载。"
)

#: 测量模型的一句话描述（写进词典与 skill schema）
MEASUREMENT_MODEL = (
    "单 measurement 长表：measurement=equipment_ts，"
    "序列 = measurement + tag(deviceId,paramCode,dataType)，"
    "字段 paramValue 承载取值，shift 为 field"
)

#: tag 不可变约束（给使用者的硬规则）
TAG_IMMUTABILITY_NOTE = (
    "tag 取值不可修改：修改 tag 不会「更新」历史数据，只会产生一条并存的新序列，"
    "导致同一测点出现两套数据（pivot 双列、差分为空、SPC 错乱）。"
    "需要改 tag 语义时，唯一正确做法是新建 bucket 重新导入。"
)

#: 班次作为 field 的说明（替代「shift 当 tag」的旧设计）
SHIFT_AS_FIELD_NOTE = (
    "shift 是 field 不是 tag：作为 tag 会把 78 条序列拆成 156 条，"
    "使 derivative()/difference() 在 20:00 换班处断流，且改班次规则需回刷全部历史。"
    "作为 field 时查询期现算即可，代价仅是与「按班次过滤」相关查询要多一次 map()。"
)

#: Flux 片段：从 _time 现算 shift（替代把 shift 写进 tag）
FLUX_SHIFT_EXPR = (
    'map(fn: (r) => ({r with shift: '
    'if (hour(t: r._time, location: {zone: "Asia/Shanghai"}) >= 20 or '
    'hour(t: r._time, location: {zone: "Asia/Shanghai"}) < 8) then "B" else "A"}))'
)

#: 时区说明：InfluxDB 内部一律 UTC 存储，查询时用 ``-8h`` 或 ``location`` 转北京时间
TIMEZONE_NOTE = (
    "写入时间为 collectTime 原始 epoch 毫秒（对应北京时间），"
    "InfluxDB 内部按 UTC 存储；Flux 查询北京时间需 range(start:-8h) 或 aggregateWindow(every:1d, offset:-8h)"
)


# ---------------------------------------------------------------------------
# Point 构建
# ---------------------------------------------------------------------------
#: 单位换算：InfluxDB 时间精度为毫秒，line protocol 用纳秒书写
def ms_to_ns(ts_ms: int) -> int:
    return int(ts_ms) * 1_000_000


def event_tags(event: TsEvent) -> Dict[str, str]:
    """事件 → tag 字典（与 :data:`TAG_KEYS` 严格同序）。

    只有三个键。``deviceName`` / ``lineCode`` / ``workshop`` / ``shift``
    **不再进 tag**，原因见模块 docstring 与 :data:`SERIES_KEY_NOTE`。
    """
    return {
        "deviceId": event.device_id,
        "paramCode": event.param_code,
        "dataType": event.data_type,
    }


def event_fields(event: TsEvent, *, write_ts_utc8: bool = False) -> Dict[str, Any]:
    """事件 → field 字典（:data:`FIELD_KEYS` 顺序 + 可选的 ``tsUtc8``）。"""
    fields: Dict[str, Any] = {
        "paramValue": float(event.value),
        "batchId": event.batch_id,
        "arriveLagMs": int(event.arrive_lag_ms),
        "shift": event.shift,
    }
    if write_ts_utc8:
        fields["tsUtc8"] = event.ts_utc8
    return fields


def event_reject_tags(event: TsEvent, reason: str) -> Dict[str, str]:
    """拒绝行 → tag 字典（:data:`REJECT_TAG_KEYS`）。"""
    return {
        "deviceId": event.device_id,
        "paramCode": event.param_code,
        "reason": reason,
    }


def event_reject_fields(event: TsEvent, reason: str, detail: str,
                        *, write_ts_utc8: bool = False) -> Dict[str, Any]:
    """拒绝行 → field 字典。

    ``deviceName`` 放在 **field** 里：拒绝表同样不该为「设备改名」付重建
    整表历史的代价，但排障时又要看得见中文名。
    """
    fields: Dict[str, Any] = {
        "rawValue": event.raw_errorvalue or event.raw_pvalue,
        "detail": detail,
        "deviceName": event.device_name,
        "shift": event.shift,
        "batchId": event.batch_id,
    }
    if write_ts_utc8:
        fields["tsUtc8"] = event.ts_utc8
    return fields


def build_point(event: TsEvent, measurement: str = "equipment_ts",
                *, write_ts_utc8: bool = False):
    """事件 → ``influxdb_client.Point``（需安装 influxdb-client）。"""
    from influxdb_client import Point, WritePrecision

    p = Point(measurement)
    for k, v in event_tags(event).items():
        p = p.tag(k, v)
    for k, v in event_fields(event, write_ts_utc8=write_ts_utc8).items():
        p = p.field(k, v)
    return p.time(int(event.ts_ms), WritePrecision.MS)


def build_reject_point(event: TsEvent, reason: str, detail: str,
                       measurement: str = "equipment_ts_reject",
                       *, write_ts_utc8: bool = False):
    """拒绝行 → ``influxdb_client.Point``。"""
    from influxdb_client import Point, WritePrecision

    p = Point(measurement)
    for k, v in event_reject_tags(event, reason).items():
        p = p.tag(k, v)
    for k, v in event_reject_fields(event, reason, detail,
                                    write_ts_utc8=write_ts_utc8).items():
        p = p.field(k, v)
    return p.time(int(event.ts_ms), WritePrecision.MS)


def to_line_protocol(event: TsEvent, measurement: str = "equipment_ts",
                     *, write_ts_utc8: bool = False) -> str:
    """事件 → InfluxDB line protocol 文本（``--dry-run`` 与文档示例用）。

    时间戳按纳秒书写，与 InfluxDB 默认精度一致。
    """
    tags = ",".join(f"{k}={_esc_tag(v)}" for k, v in event_tags(event).items())
    fields = ",".join(_lp_field(k, v)
                      for k, v in event_fields(event,
                                               write_ts_utc8=write_ts_utc8).items())
    return f"{measurement},{tags} {fields} {ms_to_ns(event.ts_ms)}"


def _esc_tag(s: Any) -> str:
    return (
        str(s)
        .replace("\\", "\\\\")
        .replace(",", "\\,")
        .replace("=", "\\=")
        .replace(" ", "\\ ")
    )


def _esc_str(s: Any) -> str:
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def _lp_field(key: str, value: Any) -> str:
    """按 InfluxDB 类型规则渲染单个 field（int 必须带 ``i`` 后缀）。"""
    if isinstance(value, bool):
        return f"{key}={str(value).lower()}"
    if isinstance(value, int):
        return f"{key}={value}i"
    if isinstance(value, float):
        return f"{key}={value!r}"
    return f'{key}="{_esc_str(value)}"'


def _influx_type(field_key: str) -> str:
    return {
        "paramValue": "float",
        "tsUtc8": "string",
        "batchId": "string",
        "arriveLagMs": "integer",
        "shift": "string",
        "deviceName": "string",
        "detail": "string",
        "rawValue": "string",
        "reason": "string",
    }[field_key]


# ---------------------------------------------------------------------------
# 预留 measurement（尚未写入，但先把结构定下来，避免下游自由发挥）
# ---------------------------------------------------------------------------
#: 预留但 **当前未写入** 的 measurement。
#:
#: 源 CSV 的 ``errorFlag`` 恒为 ``"0"``、也没有报警码列，所以
#: ``TsEvent.to_mqtt_payload`` 里的 ``alarmStatus``/``alarmCode`` 只能是常量
#: 占位。OEE 可用率、停机时长、报警 Top-N 都依赖真实的报警/状态流 ——
#: 在数据源补上之前，把这些结构**先定义好**，下游不要自行拼临时表。
RESERVED_MEASUREMENTS: Dict[str, Dict[str, Any]] = {
    "equipment_status": {
        "status": "reserved_not_ingesting",
        "purpose": "设备运行状态流 → OEE 可用率 / 停机分析",
        "blocker": "源 CSV 无状态/报警列，errorFlag 恒 '0'",
        "tags": ["deviceId", "stateCode"],
        "fields": ["durationMs", "shift"],
        "time": "状态切换时刻 collectTime(ms)",
        "note": "stateCode 建议取值 RUN/IDLE/STOP/FAULT/MAINT，需 MES 或 PLC 侧提供",
    },
    "equipment_alarm": {
        "status": "reserved_not_ingesting",
        "purpose": "报警事件流 → 报警 Top-N / MTBF / 首件故障定位",
        "blocker": "源 CSV 无报警码/报警文本列",
        "tags": ["deviceId", "alarmCode"],
        "fields": ["alarmText", "severity", "clearedMs", "shift"],
        "time": "报警产生时刻 collectTime(ms)",
        "note": "alarmCode 需与 MES 报警字典对齐；severity 建议 INFO/WARN/FAULT",
    },
}


# ---------------------------------------------------------------------------
# 自描述：把 schema 导出成可读字典（供词典 / skill schema / 文档共用）
# ---------------------------------------------------------------------------
def describe_schema() -> Dict[str, Any]:
    """返回存储模型的机器可读描述。"""
    return {
        "model": "single_measurement_long_table",
        "measurementModel": MEASUREMENT_MODEL,
        "seriesIdentity": list(SERIES_IDENTITY),
        "seriesKeyNote": SERIES_KEY_NOTE,
        "tagImmutability": TAG_IMMUTABILITY_NOTE,
        "shiftAsField": SHIFT_AS_FIELD_NOTE,
        "fluxShiftExpr": FLUX_SHIFT_EXPR,
        "tags": [
            {
                "name": k,
                "storage_class": "tag",
                "type": "string",
                "immutable": True,
                "meaning": {
                    "deviceId": "设备编号，源 CSV device_id",
                    "paramCode": "点位编码，源 CSV pId（统一大写）",
                    "dataType": "数据类型 ANALOG/SWITCH",
                }[k],
                "source": {
                    "deviceId": "csv.device_id",
                    "paramCode": "csv.pId",
                    "dataType": "dict.point_dictionary / csv.property_name 推断",
                }[k],
            }
            for k in TAG_KEYS
        ],
        "fields": [
            {
                "name": k,
                "storage_class": "field",
                "type": _influx_type(k),
                "immutable": False,
                "meaning": {
                    "paramValue": "点位取值（主测点值）",
                    "batchId": "源 CSV 采集批次号（非唯一，仅追溯）",
                    "arriveLagMs": "arriveTime - collectTime，链路时延（毫秒）",
                    "shift": "班次 A/B，按北京时间与班次表推导；field 而非 tag",
                }[k],
                "source": {
                    "paramValue": "csv.errorValue（优先）/ csv.pValue（兜底）",
                    "batchId": "csv.id",
                    "arriveLagMs": "csv.arriveTime - csv.collectTime",
                    "shift": "ts_common.resolve_shift(collectTime)",
                }[k],
            }
            for k in FIELD_KEYS
        ],
        "optionalFields": [
            {
                "name": "tsUtc8",
                "storage_class": "field",
                "type": "string",
                "default": False,
                "meaning": "原始东八区壁钟时间串 yyyy-MM-ddTHH:mm:ss.fffZ",
                "source": "format_ts_utc8(csv.collectTime)",
                "note": "与 _time 恒定相差 +8h，属冗余；默认不写。开关见 "
                        "conf/ts_sink.json → influxdb.writeTsUtc8 / CC_WRITE_TS_UTC8",
            }
        ],
        "joinDims": [
            {"name": "deviceName", "from": "dict/device_dictionary.json"},
            {"name": "lineCode", "from": "conf/device_line_config.json"},
            {"name": "workshop", "from": "conf/device_line_config.json"},
        ],
        "reservedMeasurements": RESERVED_MEASUREMENTS,
        "reject": {
            "measurement": "equipment_ts_reject",
            "tags": list(REJECT_TAG_KEYS),
            "fields": list(REJECT_FIELD_KEYS),
            "optionalFields": list(REJECT_OPTIONAL_FIELD_KEYS),
            "reasons": [
                "invalid_marker — 命中配置的无效值（默认 -1e7）",
                "null_value — errorValue 与 pValue 都无法解析为数值",
                "bad_timestamp — collectTime 缺失或非法",
                "missing_device — device_id 为空",
                "missing_point — pId 为空",
                "validate_failed — 未通过 MQTT 契约校验",
                "write_failed — 写入异常",
            ],
        },
        "timezone": TIMEZONE_NOTE,
    }


__all__ = [
    "TAG_KEYS", "FIELD_KEYS", "OPTIONAL_FIELD_KEYS",
    "REJECT_TAG_KEYS", "REJECT_FIELD_KEYS", "REJECT_OPTIONAL_FIELD_KEYS",
    "SERIES_IDENTITY", "SERIES_KEY_NOTE", "MEASUREMENT_MODEL",
    "TAG_IMMUTABILITY_NOTE", "SHIFT_AS_FIELD_NOTE", "FLUX_SHIFT_EXPR",
    "RESERVED_MEASUREMENTS", "TIMEZONE_NOTE",
    "ms_to_ns", "event_tags", "event_fields",
    "event_reject_tags", "event_reject_fields",
    "build_point", "build_reject_point", "to_line_protocol", "describe_schema",
]
