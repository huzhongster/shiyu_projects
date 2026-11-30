#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序接入 —— 公共基础层（时间/取值/归一化/CSV 流式读取）。

本模块是 ``profile_csv.py`` / ``build_dictionary.py`` / ``ingest_csv_to_tsdb.py``
/ ``verify_ingest.py`` 共同依赖的唯一实现，所有关于「长城 CSV 长什么样、
哪个字段才是真实值、时间戳怎么解释」的知识都收敛在这里。

================== 源数据事实（已实测确认） ==================

源文件：``changcheng_project/data/changcheng_data.csv``
- 212,847 数据行 / 78 个 (设备, 点位) 组合 / 4 台设备 / 仅 2026-08-01 一天
- 长表（narrow）格式：一行 = 一个设备一个点位一个时刻的取值
- 逗号分隔，LF 换行；首文件为 UTF-8 with BOM，后续 ``data/_select_*.csv``
  为数据库导出的 GBK（无 BOM）——两者均由 :func:`detect_csv_encoding` 自动探测

18 列：
    dId, device_id, device_name, pId, property_name, collectTime, createTime,
    tId, mId, id, pValue, numberValue, errorFlag, errorValue, geoValue,
    timeValue, arriveTime, processTime

关键语义（**踩坑清单**）：
1. ``collectTime`` 是标准 epoch **毫秒**；按 ``Asia/Shanghai`` 渲染恰好等于
   ``createTime``（例：1785513601001 → 2026-08-01 00:00:01）。所以入库时
   直接用它当时间戳，**不要做任何时区加减**。
2. ``errorValue`` 才是**全精度真实值**（212,847 行全部可解析成 float）。
3. ``pValue`` 是四舍五入后的显示串，与 ``errorValue`` 有 74,816 行不一致，
   仅作兜底/审计，不作主值。
4. ``numberValue`` 恒为 float32 最小值哨兵 ``-3.4028235e38``，**永远不可用**。
5. ``errorFlag`` 恒 ``"0"``；``geoValue`` 恒空；``tId``/``mId`` 恒空；
   ``timeValue`` 恒 Long.MIN ``-9223372036854775808`` —— 全部无语义。
6. ``id`` 是**采集批次号，不是唯一键**（同一批不同点位共用一个值），
   只可记为 ``batchId``，**绝不能用于去重或主键**。
7. 数值文本混杂（``"100"`` / ``"0.0"`` / ``"-1.0E7"`` / ``"24.686981"``），
   必须按 float 解析并支持科学计数法。
8. ``property_name`` 含**双空格**（``真空值  V evac``、``真空1  起动位置``），
   不归一化会造出重复序列。
9. 采样非均匀：60s 相位锁定（:06）、30s 周期、事件驱动都有；同一名义
   tick 存在 ``…000`` / ``…001`` 毫秒抖动。
10. 一部分点位整天取值为常量（工艺设定值），不是测量值。
11. 部分点位出现 ``-10000000``（``-1.0E7``）作为「无效值」标记。
12. 主键 = ``(dId, pId, collectTime)``；实测 212,847 行中重复键 **0 条**。
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
#: 业务时区：东八区（长城项目全部按北京时间表达）
TZ_UTC8 = timezone(timedelta(hours=8))

#: CSV 列顺序（用于校验表头）
CSV_COLUMNS: Tuple[str, ...] = (
    "dId", "device_id", "device_name", "pId", "property_name",
    "collectTime", "createTime", "tId", "mId", "id", "pValue",
    "numberValue", "errorFlag", "errorValue", "geoValue", "timeValue",
    "arriveTime", "processTime",
)

#: float32 最小值哨兵：``numberValue`` 列的恒定填充值，永远不可用
FLOAT32_MIN_SENTINEL_TEXT = "-340282350000000000000000000000000000000"

#: Long.MIN 哨兵：``timeValue`` 列的恒定填充值，表示「无时间值」
LONG_MIN_SENTINEL_TEXT = "-9223372036854775808"

#: 常见「无效值」标记：压铸机真空/容积类点位用它表示本次未采到
DEFAULT_INVALID_VALUES: Tuple[float, ...] = (-1.0e7,)

#: 取值来源优先级
VALUE_SOURCES: Tuple[str, ...] = ("errorValue", "pValue")

#: 江淮约定的数据类型枚举（与 ``line_ts_consumer.VALID_DATA_TYPES`` 对齐）
DATA_TYPE_ANALOG = "ANALOG"
DATA_TYPE_SWITCH = "SWITCH"

#: 数据质量标记
QUALITY_GOOD = "good"
QUALITY_INVALID_MARKER = "invalid_marker"

LOG_FORMAT = "%(asctime)s %(levelname)-5s %(message)s"


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------
def setup_logging(level: str = "INFO") -> logging.Logger:
    """统一日志格式；返回本工程根 logger。"""
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format=LOG_FORMAT,
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    return logging.getLogger("changcheng")


# ---------------------------------------------------------------------------
# 时间辅助
# ---------------------------------------------------------------------------
def ms_to_local(ts_ms: int) -> datetime:
    """epoch 毫秒 → 东八区 ``datetime``。"""
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=TZ_UTC8)


def ms_to_local_text(ts_ms: int, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """epoch 毫秒 → 北京时间文本（不含毫秒），便于人工核对。"""
    return ms_to_local(ts_ms).strftime(fmt)


def ms_to_local_text_ms(ts_ms: int) -> str:
    """epoch 毫秒 → 北京时间文本（含毫秒）。"""
    return ms_to_local(ts_ms).strftime("%Y-%m-%d %H:%M:%S.") + f"{ts_ms % 1000:03d}"


def format_ts_utc8(ts_ms: int) -> str:
    """epoch 毫秒 → 江淮约定报文时间串 ``yyyy-MM-ddTHH:mm:ss.fffZ``。

    ⚠️ 尾部的 ``Z`` 在江淮方案里是**书写约定**，语义为 **UTC+8 壁钟**，
    不是 UTC。``line_ts_consumer.parse_ts_utc8()`` 正是按此解析的，
    因此这里也必须输出东八区壁钟，否则消费端会整体偏移 8 小时。
    """
    sec, milli = divmod(int(ts_ms), 1000)
    dt = datetime.fromtimestamp(sec, tz=TZ_UTC8)
    return f"{dt.strftime('%Y-%m-%dT%H:%M:%S')}.{milli:03d}Z"


def parse_ts_utc8(text: str) -> Optional[datetime]:
    """解析 ``yyyy-MM-ddTHH:mm:ssZ`` —— 与江淮 consumer 完全一致的语义。

    尾 ``Z`` 按 **UTC+8** 解析（方案 8.1 第 3 条的书写约定）。
    """
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=TZ_UTC8)
        except ValueError:
            continue
    try:  # 兼容带显式偏移的串
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ_UTC8)
    except ValueError:
        return None


def ts_utc8_to_ms(text: str) -> Optional[int]:
    """``format_ts_utc8`` 的逆运算，用于往返一致性断言。"""
    dt = parse_ts_utc8(text)
    if dt is None:
        return None
    return int(round(dt.timestamp() * 1000))


def day_bounds_utc8(day: str) -> Tuple[int, int]:
    """``"2026-08-01"`` → 当日 ``[00:00:00.000, 23:59:59.999]`` 的 epoch 毫秒。"""
    d = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ_UTC8)
    start = d
    end = d + timedelta(days=1) - timedelta(milliseconds=1)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def now_utc8_text() -> str:
    """当前北京时间 ``yyyy-MM-dd HH:mm:ss``。"""
    return datetime.now(TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")


def now_ms() -> int:
    return int(datetime.now(tz=TZ_UTC8).timestamp() * 1000)


# ---------------------------------------------------------------------------
# 数值与字符串归一化
# ---------------------------------------------------------------------------
def to_float_guarded(value: Any) -> Optional[float]:
    """安全转 float；空串 / None / 非数值返回 ``None``。

    与 ``float()`` 不同，这里显式拒绝 ``nan`` / ``inf``，避免污染统计。
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            f = float(text)
        except (TypeError, ValueError):
            return None
    if f != f or f in (float("inf"), float("-inf")):  # NaN / inf
        return None
    return f


def normalize_label(text: Any) -> str:
    """归一化中文标签：合并连续空白（含全角空格、制表符）为单个半角空格。

    ``"真空值  V evac"`` → ``"真空值 V evac"``；
    ``"真空1  起动位置"`` → ``"真空1 起动位置"``。
    """
    if text is None:
        return ""
    s = str(text).replace("\u3000", " ").replace("\t", " ")
    return re.sub(r"\s+", " ", s).strip()


def normalize_point_code(code: Any) -> str:
    """归一化点位编码：去空白、统一大写（保留原有的下划线/字母数字）。"""
    return normalize_label(code).upper()


def point_key(device_id: str, param_code: str) -> str:
    """点位字典键：``{device_id}|{param_code}``。"""
    return f"{device_id}|{normalize_point_code(param_code)}"


def is_sentinel_number(text: Any) -> bool:
    """判断是否为 ``numberValue`` 的 float32 最小哨兵填充值。"""
    return str(text or "").strip() == FLOAT32_MIN_SENTINEL_TEXT


def safe_table_name(text: str) -> str:
    """转成时序库/文件名安全标识（小写字母数字下划线，首字符非数字）。"""
    s = re.sub(r"[^0-9a-zA-Z_]+", "_", str(text)).strip("_").lower()
    if not s:
        return "unknown"
    if s[0].isdigit():
        s = f"t_{s}"
    return s


# ---------------------------------------------------------------------------
# 点位分类（类目 / 物理量 / 数据类型 / 单位候选）
# ---------------------------------------------------------------------------
#: 关键词 → 物理量。**顺序敏感**：真空要在压力之前判定（"真空1压力"属真空类）。
_QUANTITY_RULES: Tuple[Tuple[str, str], ...] = (
    ("真空", "vacuum"),
    ("抽出容积", "volume"),
    ("容积", "volume"),
    ("锁模力", "force"),
    ("压力", "pressure"),
    ("速度", "velocity"),
    ("转数", "rotational_speed"),
    ("转速", "rotational_speed"),
    ("起动位置", "position"),
    ("停止位置", "position"),
    ("位置", "position"),
    ("行程", "stroke"),
    ("位移", "displacement"),
    ("循环时间", "duration"),
    ("建压时间", "duration"),
    ("吹气时间", "duration"),
    ("时间", "duration"),
    ("温度", "temperature"),
    ("厚度", "thickness"),
    ("数量", "count"),
    ("负载", "load_percent"),
    ("倍率", "percent"),
    ("进给", "feed"),
    ("冷却", "switch"),
    ("力", "force"),
)

#: 物理量 → 单位**候选**（仅提示，需人工确认后写入 ``point_override.json``）
#:
#: 注意：``vacuum`` **故意不给候选**。压铸真空度的常见工程单位有 mbar 与 bar
#: 两种，二者相差 **1000 倍**（例如 50 mbar = 0.05 bar，真空度 99% 也可能被
#: 编码成 990 mbar）。原始值没有任何单位线索时，给出 ``bar`` 会让下游把
#: 50 mbar 当成 50 bar，是 1000 倍量级的静默错误 —— 宁可留空等现场确认。
_QUANTITY_UNIT_CANDIDATE: Dict[str, str] = {
    "pressure": "bar",
    "velocity": "m/s",
    "position": "mm",
    "stroke": "mm",
    "displacement": "mm",
    "duration": "s",
    "temperature": "°C",
    "thickness": "mm",
    "volume": "L",
    "count": "件",
    "load_percent": "%",
    "percent": "%",
    "feed": "mm/min",
    "rotational_speed": "rpm",
    "force": "kN",
    "switch": "",
}

#: 物理量 → 语义分类（供 skill schema 的 ``semantics`` 字段使用）
_QUANTITY_SEMANTICS: Dict[str, str] = {
    "duration": "instant",
    "count": "cumulative",
    "switch": "state",
}

#: 单位量级存在歧义、**禁止**自动给候选的物理量 → 风险说明
RISKY_UNIT_QUANTITIES: Dict[str, str] = {
    "vacuum": (
        "压铸真空度的工程单位可能是 mbar 或 bar，二者相差 1000 倍；"
        "也可能是真空度百分比（0~100）。源码无单位线索，必须现场确认后再补"
    ),
}

#: 值模式常量 —— 与 ``build_dictionary.derive_value_mode`` 的输出保持一致
VALUE_MODE_STATIC_CONFIG = "static_config"        # 恒定 + 有设定语义 → 工艺设定值
VALUE_MODE_CONSTANT = "constant_measurement"      # 恒定但无设定语义 → 恒定测量值

#: 值模式里属于「单日窗口内取值恒定」的一类（常用于判断是否需要更长观察窗）
CONSTANT_VALUE_MODES: Tuple[str, ...] = (VALUE_MODE_STATIC_CONFIG, VALUE_MODE_CONSTANT)

#: 中文名 / 编码中出现这些词，说明该点位是「给人设定/选择用的配置量」，
#: 而不是测量值。**顺序敏感**，先匹配到的作为主要依据。
_SETPOINT_NAME_HINTS: Tuple[Tuple[str, str], ...] = (
    ("设定", "名称含「设定」"),
    ("设置", "名称含「设置」"),
    ("目标", "名称含「目标」"),
    ("上限", "名称含「上限」"),
    ("下限", "名称含「下限」"),
    ("阈值", "名称含「阈值」"),
    ("阀值", "名称含「阀值」"),
    ("选择", "名称含「选择」"),
    ("模式", "名称含「模式」"),
    ("参数", "名称含「参数」"),
    ("补偿", "名称含「补偿」"),
    ("系数", "名称含「系数」"),
    ("倍率", "名称含「倍率」"),
    ("override", "编码含 override"),
    ("target", "编码含 target"),
    ("limit", "编码含 limit"),
    ("setpoint", "编码含 setpoint"),
    ("offset", "编码含 offset"),
    ("gain", "编码含 gain"),
)


def classify_category(param_code: str, property_name: str = "") -> str:
    """点位族分类，便于批量维护与文档分组。

    例：``AT_P_NACC_A1`` → ``AT``（蓄能器 accumulator）；``RE_S_I1`` → ``RE``
    （压射工艺 Recipe）；``A_Axis_Load`` → ``AXIS_LOAD``。
    """
    code = normalize_point_code(param_code)
    name = normalize_label(property_name)

    if code.endswith("_AXIS_LOAD"):
        return "AXIS_LOAD"
    if code.endswith("_OVERRIDE"):
        return "OVERRIDE"
    if code.startswith("FEED_"):
        return "FEED"
    if code.startswith("SPINDLE_"):
        return "SPINDLE"
    if re.fullmatch(r"D\d{6,}", code):
        return "MES_D"
    if re.fullmatch(r"V[A-Z]\d{3,}", code):
        return "CLEANER_V"
    if "_" in code:
        return code.split("_", 1)[0]
    if name:
        return "OTHER"
    return "OTHER"


def classify_quantity(param_code: str, property_name: str = "") -> str:
    """按中文名推断物理量类别；推断不出来返回 ``"unknown"``。"""
    name = normalize_label(property_name)
    for keyword, quantity in _QUANTITY_RULES:
        if keyword in name:
            return quantity
    # 中文名缺失时退化为按编码猜
    code = normalize_point_code(param_code)
    if code.startswith("PW_"):
        return "process"
    if code.startswith("RE_"):
        return "process"
    if code.startswith("AT_"):
        return "pressure"
    return "unknown"


def classify_data_type(param_code: str, property_name: str = "") -> str:
    """``ANALOG`` / ``SWITCH``。判断依据显式可解释，不做值域猜测。"""
    code = normalize_point_code(param_code)
    name = normalize_label(property_name)
    if "_SW_" in code or "选择" in name or "开关" in name:
        return DATA_TYPE_SWITCH
    return DATA_TYPE_ANALOG


def unit_candidate_for(quantity: str) -> Tuple[Optional[str], str]:
    """返回 ``(单位候选, 依据)``。``unit`` 主字段始终留空，等人工确认。"""
    risk = RISKY_UNIT_QUANTITIES.get(quantity)
    if risk:
        # 量级歧义（如真空 mbar/bar 差 1000 倍）→ 宁可不给候选
        return None, f"量级歧义，不给候选：{risk}"
    candidate = _QUANTITY_UNIT_CANDIDATE.get(quantity)
    if not candidate:
        return None, "无候选（需人工确认）"
    return candidate, f"由中文物理量「{quantity}」推断，需现场确认"


def setpoint_evidence(*, param_code: str, property_name: str, value_mode: str,
                      data_type: str) -> Dict[str, Any]:
    """判定「全天恒定」的点位究竟是**工艺设定值**还是**恒定的测量值**。

    原实现只看 ``distinct == 1`` 就认定 ``setpoint``，结果 78 个点位里 53 个
    （68%）被打成设定值，连「熔炉金属温度」这种纯测量量都被标成 setpoint，
    ``aggregation`` 随之错成 ``last``（SPC 只想取最后一个瞬时值，丢掉全天均值）。

    修正后的判据是「**恒定 + 名称有设定语义**」双条件：

    * 名称/编码命中 :data:`_SETPOINT_NAME_HINTS` → 设定值（置信 high）
    * 全天恒定但名称无设定语义 → 恒定测量值 ``constant_measurement``（置信 low，
      留给人工确认）
    * 开关/选择量 → ``state``，不参与设定值判定
    * 非恒定值 → 不涉及，返回 ``isSetpoint=False`` 且 basis 明确说明

    Returns:
        ``{"isSetpoint": bool, "basis": str, "confidence": "high"|"medium"|"low",
        "nameHints": [...]}``
    """
    name = normalize_label(property_name)
    code = normalize_point_code(param_code)

    if data_type == DATA_TYPE_SWITCH:
        return {
            "isSetpoint": False,
            "basis": "开关/选择量按状态处理，不判定为设定值",
            "confidence": "high",
            "nameHints": [],
        }

    hints: List[str] = []
    for keyword, why in _SETPOINT_NAME_HINTS:
        if keyword in name or (keyword.isascii() and keyword in code.lower()):
            hints.append(why)
    if hints:
        return {
            "isSetpoint": True,
            "basis": "；".join(hints[:3]),
            "confidence": "high",
            "nameHints": hints[:5],
        }

    if value_mode in CONSTANT_VALUE_MODES:
        return {
            "isSetpoint": False,
            "basis": "单日窗口内取值恒定，但中文名与编码均无设定/目标/选择语义，"
                     "按恒定测量值处理（需人工确认是否确为设定值）",
            "confidence": "low",
            "nameHints": [],
        }

    return {
        "isSetpoint": False,
        "basis": "取值非恒定，不涉及设定值判定",
        "confidence": "high",
        "nameHints": [],
    }


def semantics_for(quantity: str, data_type: str, value_mode: str,
                  *, is_setpoint: Optional[bool] = None) -> str:
    """语义分类：``setpoint`` / ``state`` / ``cumulative`` / ``instant``。

    ``is_setpoint`` 必须由 :func:`setpoint_evidence` 给出。**不允许**仅凭
    ``value_mode == "static_config"`` 就判成 setpoint —— 那会把恒定的测量值
    （如熔炉金属温度）打成设定值。未传时按 ``False`` 处理（保守：当测量值）。
    """
    if data_type == DATA_TYPE_SWITCH:
        return "state"
    if is_setpoint:
        return "setpoint"
    return _QUANTITY_SEMANTICS.get(quantity, "instant")


def aggregation_for(semantics: str) -> str:
    """聚合方式：设定值/状态取 ``last``，测量值取 ``mean``。"""
    return "last" if semantics in ("setpoint", "state") else "mean"


def decimals_for(values: Sequence[float]) -> int:
    """根据样本推断合理小数位（0~6）。"""
    best = 0
    for v in values[:2000]:
        text = f"{v!r}"
        if "." in text and "e" not in text and "E" not in text:
            best = max(best, len(text.split(".", 1)[1].rstrip("0")) or 0)
    return min(best, 6)


# ---------------------------------------------------------------------------
# 规范化事件
# ---------------------------------------------------------------------------
@dataclass
class TsEvent:
    """一条规范化后的时序事件 —— 所有 sink（InfluxDB / MQTT / dry-run）共用。"""

    ts_ms: int
    device_id: str
    device_name: str
    src_device_id: str
    param_code: str
    property_name: str
    value: float
    #: ``errorValue``（全精度真实值）或 ``pValue``（兜底）
    value_source: str
    quality: str
    #: CSV ``id`` 列 —— 采集批次号，**不是唯一键**
    batch_id: str
    raw_pvalue: str
    raw_errorvalue: str
    arrive_lag_ms: int
    ts_utc8: str
    ts_local_text: str
    data_type: str
    line_code: str
    workshop: str
    shift: str
    key: str

    def to_mqtt_payload(self, *, unit: Optional[str] = None,
                        lsl: Optional[float] = None,
                        usl: Optional[float] = None) -> Dict[str, Any]:
        """转成江淮 M6 标准的设备时序报文（7 个必填 + ext）。

        7 必填：``equipmentId, tsUtc8, paramCode, paramValue, dataType,
        alarmCode, alarmStatus`` —— 长城源数据无报警列，故固定
        ``alarmStatus=0`` / ``alarmCode=""``（满足 consumer 的语义校验）。
        """
        ext: Dict[str, Any] = {
            "dId": self.src_device_id,
            "deviceName": self.device_name,
            "propertyName": self.property_name,
            "lineCode": self.line_code,
            "workshop": self.workshop,
            "shift": self.shift,
            "batchId": self.batch_id,
            "arriveLagMs": self.arrive_lag_ms,
            "rawPValue": self.raw_pvalue,
            "rawErrorValue": self.raw_errorvalue,
            "valueSource": self.value_source,
            "quality": self.quality,
        }
        if unit is not None:
            ext["unit"] = unit
        if lsl is not None:
            ext["lsl"] = lsl
        if usl is not None:
            ext["usl"] = usl
        return {
            "equipmentId": self.device_id,
            "tsUtc8": self.ts_utc8,
            "paramCode": self.param_code,
            "paramValue": round(self.value, 6),
            "dataType": self.data_type,
            "alarmCode": "",
            "alarmStatus": 0,
            "productionLineCode": self.line_code,
            "workstationCode": self.device_id,
            "ext": ext,
        }

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# CSV 读取
# ---------------------------------------------------------------------------
class BadRow(Exception):
    """单行无法规范化；``reason`` 供 reject measurement 使用。"""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


#: CSV 编码候选：优先 UTF-8（含 BOM），失败后退到 GB18030（兼容 GBK/GB2312）
CSV_ENCODINGS: Tuple[str, ...] = ("utf-8-sig", "gb18030")


def detect_csv_encoding(path: Path, sample_bytes: int = 256 * 1024) -> str:
    """探测 CSV 编码，返回可直接传给 ``open(encoding=...)`` 的名字。

    长城源数据有两种来源：

    * ``changcheng_data.csv`` —— UTF-8 with BOM；
    * ``data/_select_*.csv`` —— 数据库直接导出的 GBK（无 BOM）。

    表头是纯 ASCII，无法据此区分；只有中文列（``device_name`` /
    ``property_name``）会解码失败。因此采样前 256 KB 并裁到最后一个完整行
    再试解码，避免截断在多字节字符中间造成误判。
    """
    with open(path, "rb") as f:
        sample = f.read(sample_bytes)
    if sample.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    cut = sample.rfind(b"\n")
    if cut > 0:
        sample = sample[: cut + 1]
    for enc in CSV_ENCODINGS:
        try:
            sample.decode(enc)
        except UnicodeDecodeError:
            continue
        return enc
    # 两种都解不开：沿用历史行为，让 open() 抛出可定位的 UnicodeDecodeError
    return "utf-8-sig"


def verify_header(path: Path, encoding: Optional[str] = None) -> Tuple[str, ...]:
    """校验 CSV 表头是否为预期的 18 列；返回实际表头。"""
    enc = encoding or detect_csv_encoding(path)
    with open(path, newline="", encoding=enc) as f:
        reader = csv.reader(f)
        try:
            header = tuple(next(reader))
        except StopIteration:
            raise BadRow("empty_file", str(path))
    if header != CSV_COLUMNS:
        missing = [c for c in CSV_COLUMNS if c not in header]
        extra = [c for c in header if c not in CSV_COLUMNS]
        if missing or extra:
            raise BadRow(
                "bad_header",
                f"缺失列={missing} 多余列={extra} 实际={list(header)}",
            )
    return header


def iter_csv_rows(path: Path, limit: Optional[int] = None,
                  encoding: Optional[str] = None) -> Iterator[Tuple[int, Dict[str, str]]]:
    """流式读取 CSV，逐行产出 ``(行号, 行字典)``；行号从 2 开始（1 是表头）。

    ``encoding`` 为空时自动探测（UTF-8-BOM 优先，其次 GB18030）。
    """
    enc = encoding or detect_csv_encoding(path)
    with open(path, newline="", encoding=enc) as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=2):
            yield idx, row
            if limit is not None and (idx - 1) >= limit:
                return


def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    """大文件流式 SHA-256（65 MB CSV 只需不到 1 秒）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 事件构建
# ---------------------------------------------------------------------------
@dataclass
class BuildOptions:
    """``build_event`` 的行为开关。"""

    #: ``errorValue``（默认，全精度）或 ``pValue``（四舍五入显示值）
    value_source: str = "errorValue"
    #: 时间对齐粒度（毫秒）；0 = 保留原始毫秒，1000 = 向下对齐到秒
    round_ms: int = 0
    #: 视为「无效值」的数值集合
    invalid_values: Tuple[float, ...] = DEFAULT_INVALID_VALUES
    #: 是否把命中 invalid_values 的行标为 ``invalid_marker``（否则直接丢弃）
    keep_invalid_marker: bool = True


def build_event(
    row: Dict[str, str],
    *,
    options: BuildOptions,
    devices: Optional[Dict[str, Dict[str, Any]]] = None,
    points: Optional[Dict[str, Dict[str, Any]]] = None,
) -> TsEvent:
    """单行 CSV → :class:`TsEvent`；不合法时抛 :class:`BadRow`。"""
    device_id = normalize_label(row.get("device_id"))
    param_code = normalize_point_code(row.get("pId"))
    if not device_id:
        raise BadRow("missing_device", "device_id 为空")
    if not param_code:
        raise BadRow("missing_point", "pId 为空")

    src_device_id = normalize_label(row.get("dId"))
    device_name = normalize_label(row.get("device_name"))
    property_name_raw = row.get("property_name") or ""
    property_name = normalize_label(property_name_raw)

    ts_text = (row.get("collectTime") or "").strip()
    try:
        ts_ms = int(float(ts_text))
    except (TypeError, ValueError):
        raise BadRow("bad_timestamp", f"collectTime={ts_text!r}")
    if ts_ms <= 0:
        raise BadRow("bad_timestamp", f"collectTime={ts_text!r}")

    # ---- 取值：errorValue 优先，pValue 兜底 ----
    raw_error = (row.get("errorValue") or "").strip()
    raw_pvalue = (row.get("pValue") or "").strip()
    #: numberValue 恒为哨兵，直接跳过（此处显式记录，防止有人改回来）
    _ = row.get("numberValue")

    if options.value_source not in VALUE_SOURCES:
        raise BadRow("bad_option", f"value_source={options.value_source}")

    primary, fallback = (
        (raw_error, raw_pvalue) if options.value_source == "errorValue" else (raw_pvalue, raw_error)
    )
    value = to_float_guarded(primary)
    used_source = options.value_source
    if value is None:
        value = to_float_guarded(fallback)
        used_source = "pValue" if options.value_source == "errorValue" else "errorValue"
    if value is None:
        raise BadRow("null_value", f"errorValue={raw_error!r} pValue={raw_pvalue!r}")

    quality = QUALITY_GOOD
    if options.invalid_values and any(abs(value - v) < 1e-9 for v in options.invalid_values):
        if not options.keep_invalid_marker:
            raise BadRow("invalid_marker", f"value={value!r}")
        quality = QUALITY_INVALID_MARKER

    # ---- 时间对齐 ----
    if options.round_ms and options.round_ms > 1:
        ts_ms = (ts_ms // options.round_ms) * options.round_ms

    # ---- 主数据补全（CSV 缺 line/workshop 等维度）----
    dev_meta = (devices or {}).get(device_id) or {}
    pt_meta = (points or {}).get(point_key(device_id, param_code)) or {}

    data_type = pt_meta.get("dataType") or classify_data_type(param_code, property_name)
    line_code = dev_meta.get("lineCode") or "CC-DIECAST"
    workshop = dev_meta.get("workshop") or "压铸车间"
    shift = pt_meta.get("shift") or ""
    if not shift:
        shift = resolve_shift(ts_ms)

    arrive_text = (row.get("arriveTime") or "").strip()
    arrive_lag = 0
    try:
        if arrive_text:
            arrive_lag = int(float(arrive_text)) - int(float(ts_text))
    except (TypeError, ValueError):
        arrive_lag = 0

    return TsEvent(
        ts_ms=ts_ms,
        device_id=device_id,
        device_name=device_name or dev_meta.get("deviceName", "") or device_id,
        src_device_id=src_device_id,
        param_code=param_code,
        property_name=property_name,
        value=float(value),
        value_source=used_source,
        quality=quality,
        batch_id=normalize_label(row.get("id")),
        raw_pvalue=raw_pvalue,
        raw_errorvalue=raw_error,
        arrive_lag_ms=arrive_lag,
        ts_utc8=format_ts_utc8(ts_ms),
        ts_local_text=(row.get("createTime") or "").strip(),
        data_type=data_type,
        line_code=line_code,
        workshop=workshop,
        shift=shift,
        key=point_key(device_id, param_code),
    )


#: 长城项目班次定义（北京时间）。A 班 08:00~20:00，B 班 20:00~次日 08:00。
SHIFTS: Dict[str, Tuple[str, str]] = {"A": ("08:00", "20:00"), "B": ("20:00", "08:00")}


def resolve_shift(ts_ms: int) -> str:
    """按北京时间判定班次（A/B），未落在任何班次则返回 ``""``。"""
    local = ms_to_local(ts_ms).strftime("%H:%M")
    a_start, a_end = SHIFTS["A"]
    if a_start <= local < a_end:
        return "A"
    return "B"


def iter_events(
    path: Path,
    *,
    options: Optional[BuildOptions] = None,
    devices: Optional[Dict[str, Dict[str, Any]]] = None,
    points: Optional[Dict[str, Dict[str, Any]]] = None,
    limit: Optional[int] = None,
    since_ms: Optional[int] = None,
    until_ms: Optional[int] = None,
    device_filter: Optional[Iterable[str]] = None,
    point_filter: Optional[Iterable[str]] = None,
    on_bad_row: Optional[Callable[[int, Dict[str, str], BadRow], None]] = None,
    encoding: Optional[str] = None,
) -> Iterator[Tuple[int, TsEvent]]:
    """流式产出 ``(行号, 事件)``；坏行回调 ``on_bad_row`` 后继续。

    内存占用与文件大小无关（逐行 yield），65 MB / 21 万行可直接跑。
    ``encoding`` 为空时自动探测（UTF-8-BOM 优先，其次 GB18030）。
    """
    opts = options or BuildOptions()
    dev_set = set(device_filter) if device_filter else None
    pt_set = {normalize_point_code(p) for p in point_filter} if point_filter else None

    emitted = 0
    for idx, row in iter_csv_rows(path, limit=None, encoding=encoding):
        if dev_set is not None and normalize_label(row.get("device_id")) not in dev_set:
            continue
        if pt_set is not None and normalize_point_code(row.get("pId")) not in pt_set:
            continue
        try:
            event = build_event(row, options=opts, devices=devices, points=points)
        except BadRow as exc:
            if on_bad_row is not None:
                on_bad_row(idx, row, exc)
            continue

        if since_ms is not None and event.ts_ms < since_ms:
            continue
        if until_ms is not None and event.ts_ms > until_ms:
            continue

        yield idx, event
        emitted += 1
        if limit is not None and emitted >= limit:
            return


# ---------------------------------------------------------------------------
# JSON 读写
# ---------------------------------------------------------------------------
def load_json(path: Path, default: Any = None) -> Any:
    """读 JSON；文件不存在返回 ``default``。"""
    p = Path(path)
    if not p.exists():
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, payload: Any, *, indent: int = 2) -> Path:
    """写 JSON（UTF-8、保留中文、自动建父目录、原子替换）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=indent)
        f.write("\n")
    os.replace(tmp, p)
    return p


# ---------------------------------------------------------------------------
# 简易统计器
# ---------------------------------------------------------------------------
class Counter(dict):
    """带 ``add`` / ``top`` 的计数器（避免 import collections 到处写）。"""

    def add(self, key: Any, n: int = 1) -> None:
        self[key] = self.get(key, 0) + n

    def top(self, n: int = 5) -> List[Tuple[Any, int]]:
        return sorted(self.items(), key=lambda kv: kv[1], reverse=True)[:n]

    def total(self) -> int:
        return sum(self.values())


def percentile(sorted_values: Sequence[float], pct: float) -> Optional[float]:
    """线性插值分位数；空序列返回 ``None``。入参必须已排序。"""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    k = (len(sorted_values) - 1) * (pct / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(sorted_values) - 1)
    return float(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (k - lo))


__all__ = [
    "TZ_UTC8", "CSV_COLUMNS", "FLOAT32_MIN_SENTINEL_TEXT", "LONG_MIN_SENTINEL_TEXT",
    "DEFAULT_INVALID_VALUES", "VALUE_SOURCES", "DATA_TYPE_ANALOG", "DATA_TYPE_SWITCH",
    "QUALITY_GOOD", "QUALITY_INVALID_MARKER", "SHIFTS",
    "setup_logging", "ms_to_local", "ms_to_local_text", "ms_to_local_text_ms",
    "format_ts_utc8", "parse_ts_utc8", "ts_utc8_to_ms", "day_bounds_utc8",
    "now_utc8_text", "now_ms",
    "to_float_guarded", "normalize_label", "normalize_point_code", "point_key",
    "is_sentinel_number", "safe_table_name",
    "classify_category", "classify_quantity", "classify_data_type",
    "unit_candidate_for", "semantics_for", "aggregation_for", "decimals_for",
    "setpoint_evidence", "RISKY_UNIT_QUANTITIES",
    "VALUE_MODE_STATIC_CONFIG", "VALUE_MODE_CONSTANT", "CONSTANT_VALUE_MODES",
    "TsEvent", "BadRow", "BuildOptions", "build_event", "iter_events",
    "iter_csv_rows", "verify_header", "detect_csv_encoding", "CSV_ENCODINGS",
    "sha256_file", "load_json", "save_json", "Counter", "percentile",
]
