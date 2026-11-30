# -*- coding: utf-8 -*-
"""生成 ``conf/device_point_map.json`` —— 华翔版的「设备 / 点位」目录。

## 为什么要生成而不是手写

长城的 ``dict/point_dictionary.json`` 是从 InfluxDB 的 measurement 里导出来的，
点位天然带 device/param 两级。华翔的 MES 库里**没有设备维度**：数值列散在
``Pack_*`` 业务表里，唯一能做维度的列是 ``StationCode``。所以这份目录只能
**从数据字典 + 库内实测分布反推**：哪些表有哪一列、那一列真实落在哪个工位。

反推必须靠**库内实测**（``SELECT StationCode FROM t GROUP BY StationCode``），
不能靠表名猜 —— 猜错的后果是「设备管理」页把 A 工位的曲线画到 B 工位名下，
而页面上看不出任何异常。

## 三条生成规则

1. **工位自证**：只保留「表里真实出现过的工位」，一张表可以同时属于多个工位。
2. **剔除限值列**：``*Min`` / ``*Max`` / ``*_Min`` / ``*_Max`` 是工艺卡抄进来的
   上下限，不是测量值，混进能力分析会得到 σ=0 的假点位。
3. **时间锚点**：表内有 ``*Time`` 列就直接用；没有就用
   ``Pack_RouteProcessLifeCycle`` 按 ``(BatteryPackCode, StationCode)`` 聚出
   ``MAX(EndTime)`` 作为「该包离开该工位的时刻」。两者都没有的表直接跳过 ——
   噪声数据宁可不要，也不要一条画不出时间轴的线。

用法::

    /root/anaconda3/envs/shiyu/bin/python tools/gen_device_point_map.py
    /root/anaconda3/envs/shiyu/bin/python tools/gen_device_point_map.py --check
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services import data_service  # noqa: E402

CONF_DIR = ROOT / "conf"
LINE_CONFIG = CONF_DIR / "mock_line_config.json"
SPEC_LIMITS = CONF_DIR / "spec_limits.json"
OUTPUT = CONF_DIR / "device_point_map.json"

#: 少于这么多行的表不进目录 —— 几条记录算不出 σ，只会污染「点位」清单。
MIN_ROWS = 200

#: 「测得的上下限」列名尾缀；这些是判据不是读数。
_LIMIT_SUFFIX = ("Min", "Max", "_Min", "_Max")

#: 明显是台账/配置列，不进点位清单（即使类型是 decimal）。
_SKIP_COLUMNS = {
    "LotCount",
    "DownQuantity",
    "IsDown",
    "IsRunout",
    "ModuleAge",
    "ProcessId",
    "PoleCount",
    "WeldNum",
}

#: 单位：优先取规格限账本里的 ``unit``，这里只补账本里没有的。
UNIT_HINTS: dict[str, str] = {
    "WeldSpeed": "mm/s",
    "WeldOuterPower": "W",
    "WeldInnerPower": "W",
    "WeldDefocus": "mm",
    "WeldDefocusComp": "mm",
    "WeldShieldGasFlow": "L/min",
    "WeldFreq": "Hz",
    "WeldAmp": "A",
    "WeldPressure": "N",
    "WeldType": "",
    "GlueWidth": "mm",
    "GlueRatio": "",
    "GlueVolume": "mm³",
    "GlueSpeed": "mm/s",
    "GlueSpeedA": "mm/s",
    "GlueSpeedB": "mm/s",
    "GlueSpeedU": "mm/s",
    "GlueSpeedL": "mm/s",
    "GluePressureA": "bar",
    "GluePressureB": "bar",
    "GlueAmountA": "mg/s",
    "GlueAmountB": "mg/s",
    "GlueSpacing": "mm",
    "LeftMargin": "mm",
    "RightMargin": "mm",
    "GelPortTemperature": "℃",
    "TemperatureControl": "℃",
    "Torque": "N·m",
    "Angle": "°",
    "Electric": "N·m",
    "Weight": "kg",
    "TermZDev": "mm",
    "CleanPower": "W",
    "CleanSpeed": "mm/s",
    "CleanFreq": "kHz",
    "CleanDist": "mm",
    "CleanDistance": "mm",
    "CleanPosition": "mm",
    "OCVResultA": "V",
    "OCVResultB": "V",
    "Width": "mm",
    "Length": "mm",
    "CycleSeconds": "s",
    "MaterialNum": "PCS",
    "ConsumeNum": "PCS",
    "Quantity": "PCS",
}

#: 点位中文名。显示名只影响「点位清单」和抽屉标题，缺了就用列名兜底。
NAME_HINTS: dict[str, str] = {
    "WeldSpeed": "焊接速度",
    "WeldOuterPower": "外环激光功率",
    "WeldInnerPower": "内环激光功率",
    "WeldDefocus": "离焦量（熔深换算）",
    "WeldDefocusComp": "离焦补偿量",
    "WeldShieldGasFlow": "保护气流量",
    "WeldFreq": "激光频率",
    "WeldAmp": "激光电流",
    "WeldPressure": "焊接压紧力",
    "WeldType": "焊缝类型编码",
    "GlueWidth": "涂胶宽度",
    "GlueRatio": "胶型比（高/宽）",
    "GlueVolume": "出胶量",
    "GlueSpeed": "涂胶线速",
    "GlueSpeedA": "A 胶线速",
    "GlueSpeedB": "B 胶线速",
    "GlueSpeedU": "上胶道线速",
    "GlueSpeedL": "下胶道线速",
    "GluePressureA": "A 胶压力",
    "GluePressureB": "B 胶压力",
    "GlueAmountA": "A 胶出胶率",
    "GlueAmountB": "B 胶出胶率",
    "GlueSpacing": "胶道间距",
    "LeftMargin": "左边界余量",
    "RightMargin": "右边界余量",
    "GelPortTemperature": "胶口温度",
    "TemperatureControl": "控胶温度",
    "Torque": "拧紧扭矩",
    "Angle": "拧紧角度",
    "Electric": "拧紧电动力矩",
    "Weight": "整包称重",
    "TermZDev": "极柱 Z 向偏差",
    "CleanPower": "等离子清洗功率",
    "CleanSpeed": "清洗线速",
    "CleanFreq": "超声波频率",
    "CleanDist": "清洗距离",
    "CleanDistance": "水洗距离",
    "CleanPosition": "水洗位置",
    "OCVResultA": "模组 OCV（A）",
    "OCVResultB": "模组 OCV（B）",
    "Width": "外观宽度",
    "Length": "外观长度",
    "CycleSeconds": "工位循环时长",
    "MaterialNum": "物料投入数",
    "ConsumeNum": "物料消耗数",
    "Quantity": "物料数量",
}

#: 实际产线工位编码：P0010A / P0225A / C0200A 这类。库里的 ``OP120``、``ST-026``、
#: 空串是调试/手工记录，不应被当成设备卡片。
STATION_CODE_RE = re.compile(r"^[PC]\d{4}[A-Z]?$")

#: 工位注册表：工位名、上游设备编码都以它为准；``Pack_RouteProcess`` 补工序。
EQUIPMENT_TABLE = "Pack_EquipmentStatus"
ROUTE_PROCESS_TABLE = "Pack_RouteProcess"

#: 设备类型（长城侧 deviceKind 是自由字符串）。按工位名关键词匹配，未命中归为 station。
KIND_LABELS = {
    "loading": "上料",
    "assembly": "装配",
    "glue": "涂胶",
    "glue_welding": "涂胶焊接",
    "welding": "焊接",
    "tightening": "拧紧",
    "cleaning": "清洗",
    "inspection": "检测",
    "test": "测试",
    "leak_test": "气密/测漏",
    "eol_test": "EOL/下线",
    "station": "工位",
}
KIND_RULES = (
    ("eol_test", ("EOL", "下线", "终检", "称重")),
    ("leak_test", ("气密", "测漏", "检漏")),
    ("inspection", ("检测", "检查", "外观", "视觉")),
    ("glue", ("涂胶", "点胶", "胶条")),
    ("welding", ("焊接",)),
    ("tightening", ("拧紧", "压条", "螺栓")),
    ("cleaning", ("清洗", "清洁")),
    ("test", ("测试", "绝缘", "OCV")),
    ("assembly", ("安装", "上线", "入箱", "合拼", "寻址", "堆垛", "装配", "接插件")),
    ("loading", ("上料",)),
)

#: 时间锚点表（表格自己没有时间列时按包 + 工位回填）。
LIFECYCLE_TABLE = "Pack_RouteProcessLifeCycle"
LIFECYCLE_TIME_COLUMN = "EndTime"
LIFECYCLE_KEYS = ("BatteryPackCode", "StationCode")


def _kit() -> Any:
    return data_service.kernel()


def _num(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _spec_units() -> dict[str, str]:
    """``Table.Column`` → 单位（规格限账本是单位的唯一权威来源）。"""
    try:
        raw = json.loads(SPEC_LIMITS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    out: dict[str, str] = {}
    for key, item in (raw.get("items") or {}).items():
        unit = str(item.get("unit") or "").strip()
        if unit:
            out[str(key)] = unit
    return out


def _line_block() -> dict[str, Any]:
    cfg = json.loads(LINE_CONFIG.read_text(encoding="utf-8"))
    meta = cfg.get("meta") or {}
    shifts = [
        {
            "code": item["code"],
            "name": item["name"],
            "startMinute": item["start_minute"],
            "endMinute": item["end_minute"],
        }
        for item in cfg.get("shifts") or []
    ]
    cycle = (cfg.get("line") or {}).get("takt_seconds") or 720
    return {
        "code": meta.get("line_code", "LINE-PACK-01"),
        "name": meta.get("line_name", "电池包装配线"),
        "workshop": meta.get("factory_name", "上海工厂"),
        "timezone": meta.get("timezone", "Asia/Shanghai"),
        "dayAnchorHour": 8,
        "taktSeconds": int(cycle),
        "shifts": shifts,
    }


def _station_rows(kit: Any, table: str) -> dict[str, int]:
    """表里真实出现过的工位码 → 行数。表没有 StationCode 时返回空。"""
    names = set(kit.column_names(table, with_audit=False))
    if "StationCode" not in names:
        return {}
    res = kit.query(
        f"SELECT StationCode, COUNT(*) AS n FROM [{table}] WHERE StationCode IS NOT NULL "
        "GROUP BY StationCode",
        max_rows=200,
    )
    if not res.ok:
        return {}
    out: dict[str, int] = {}
    for code, count in res.rows:
        key = str(code or "").strip()
        if key:
            out[key] = int(count or 0)
    return out


def _station_registry(kit: Any) -> dict[str, dict[str, Any]]:
    """从库内的工位注册表/工艺路线补工位名、设备编码和工序。

    真实数据里 ``Pack_EquipmentStatus`` 是工位主数据（``WorkStationName`` +
    ``EquipmentCode``），``Pack_RouteProcess`` 是工位下的工序清单。两者都不在
    ``mock_line_config.json`` 里，所以不能再拿那份 mock 配置当设备白名单。
    """
    out: dict[str, dict[str, Any]] = {}
    known = set(kit.known_tables())

    def entry_for(code: str) -> dict[str, Any]:
        return out.setdefault(
            code,
            {"name": "", "equipment": [], "processes": [], "lineSide": ""},
        )

    if EQUIPMENT_TABLE in known:
        res = kit.query(
            "SELECT StationCode, WorkStationName, EquipmentCode "
            f"FROM [{EQUIPMENT_TABLE}] "
            "WHERE StationCode IS NOT NULL AND ISNULL(IsDeleted, 0) = 0",
            max_rows=1000,
        )
        if res.ok:
            for code, name, equipment_code in res.rows:
                code = str(code or "").strip()
                if not code:
                    continue
                item = entry_for(code)
                name = str(name or "").strip()
                if name and not item["name"]:
                    item["name"] = name
                equipment_code = str(equipment_code or "").strip()
                if equipment_code and equipment_code not in {
                    entry["code"] for entry in item["equipment"]
                }:
                    item["equipment"].append(
                        {"code": equipment_code, "name": f"{name or code}设备"}
                    )

    if ROUTE_PROCESS_TABLE in known:
        res = kit.query(
            "SELECT WorkstationCode, ProcessName, ProcessCode, EquipmentCode "
            f"FROM [{ROUTE_PROCESS_TABLE}] "
            "WHERE WorkstationCode IS NOT NULL AND ISNULL(IsDeleted, 0) = 0 "
            "ORDER BY WorkstationCode, ProcessSort, ID",
            max_rows=10000,
        )
        if res.ok:
            for code, process_name, process_code, equipment_code in res.rows:
                code = str(code or "").strip()
                if not code:
                    continue
                item = entry_for(code)
                process_name = str(process_name or "").strip()
                if process_name and process_name not in {
                    process["name"] for process in item["processes"]
                }:
                    item["processes"].append(
                        {
                            "code": str(process_code or "").strip(),
                            "name": process_name,
                        }
                    )
                equipment_code = str(equipment_code or "").strip()
                if equipment_code and equipment_code not in {
                    entry["code"] for entry in item["equipment"]
                }:
                    item["equipment"].append(
                        {"code": equipment_code, "name": f"{item['name'] or code}设备"}
                    )

    return out


def _kind_of(name: str) -> tuple[str, str]:
    text = str(name or "")
    for kind, keywords in KIND_RULES:
        if any(keyword in text for keyword in keywords):
            return kind, KIND_LABELS[kind]
    return "station", KIND_LABELS["station"]


def _usable_stats(
    kit: Any,
    *,
    table: str,
    column: str,
    code: str,
    time_column: str,
    time_join: dict[str, Any] | None,
) -> tuple[int, float | None, float | None]:
    """该工位这一列真正能画出曲线的行数（值和时间都非空）。

    真实库里存在「行数很多但整列 NULL」的工位（例如 P0070A 的
    ``Pack_BatteryMaterial`` 物料字段全空）。只按表行数生成点位会让数据底座
    出现一批永远 0 读数的方块，所以生成阶段就按值 + 时间锚点实测一次。
    同时返回 min/max：整列同值的点位只能看趋势，不能做 Cpk，`analyzable`
    必须为 false，否则页面会显示「可统计 109」但一半是常量列。
    """
    if time_column:
        sql = (
            f"SELECT COUNT_BIG(*), MIN(TRY_CONVERT(float, [{column}])), "
            f"MAX(TRY_CONVERT(float, [{column}])) FROM [{table}] "
            f"WHERE StationCode = '{code}' AND [{column}] IS NOT NULL "
            f"AND [{time_column}] IS NOT NULL"
        )
    else:
        join = time_join or {}
        join_table = str(join.get("table") or "")
        join_column = str(join.get("column") or "")
        keys: list[str] = list(join.get("on") or [])
        if not join_table or not join_column or not keys:
            return 0
        key_list = ", ".join(f"[{key}]" for key in keys)
        on_clause = " AND ".join(f"j.[{key}] = t.[{key}]" for key in keys)
        derived = (
            f"SELECT {key_list}, MAX([{join_column}]) AS ts FROM [{join_table}] "
            f"WHERE StationCode = '{code}' AND [{join_column}] IS NOT NULL "
            f"GROUP BY {key_list}"
        )
        sql = (
            f"SELECT COUNT_BIG(*), MIN(TRY_CONVERT(float, t.[{column}])), "
            f"MAX(TRY_CONVERT(float, t.[{column}])) "
            f"FROM [{table}] t JOIN ({derived}) j ON {on_clause} "
            f"WHERE t.StationCode = '{code}' AND t.[{column}] IS NOT NULL AND j.ts IS NOT NULL"
        )
    res = kit.query(sql, max_rows=1)
    if not res.ok or not res.rows:
        return 0, None, None
    row = res.rows[0]
    count = int(row[0] or 0)
    low = float(row[1]) if row[1] is not None else None
    high = float(row[2]) if row[2] is not None else None
    return count, low, high


def _time_anchor(
    names: set[str], all_names: set[str],
) -> tuple[str, dict[str, Any] | None, str]:
    """返回 ``(timeColumn, timeJoin, skip_reason)``。

    ``names`` 不含审计列，``all_names`` 含 ``CreateTime``。业务时间列优先；
    没有业务时间但能按包 + 工位回填时先返回 timeJoin；最后才用 ``CreateTime``
    兜底 —— 否则像 ``Pack_PoleAddressing`` 这种不在生命周期表里的工位会整条
    点位都画不出来。
    """
    for candidate in ("EndTime", "StartTime", "FinishTime", "GlueEndTime", "GlueStartTime", "OperateTime"):
        if candidate in names:
            return candidate, None, ""
    if all(key in names for key in LIFECYCLE_KEYS):
        return "", {
            "table": LIFECYCLE_TABLE,
            "column": LIFECYCLE_TIME_COLUMN,
            "agg": "MAX",
            "on": list(LIFECYCLE_KEYS),
            "filter": "",
        }, ""
    if "CreateTime" in all_names:
        return "CreateTime", None, ""
    return "", None, "既没有自己的时间列、也没有 BatteryPackCode 可回填、且无 CreateTime"


def build() -> dict[str, Any]:
    kit = _kit()
    units = _spec_units()
    line = _line_block()
    registry = _station_registry(kit)

    per_station: dict[str, list[dict[str, Any]]] = {}
    skipped: list[dict[str, Any]] = []
    lifecycle_counts: dict[str, int] = {}
    table_entries: list[dict[str, Any]] = []

    # 先扫一遍表：真实出现过的工位码是设备清单的唯一依据。
    for table in sorted(kit.known_tables()):
        try:
            numbers = kit.numeric_columns(table)
            names = set(kit.column_names(table, with_audit=False))
            all_names = set(kit.column_names(table, with_audit=True))
        except SystemExit:
            continue
        if not numbers:
            continue
        stations = _station_rows(kit, table)
        if not stations:
            continue
        if table == LIFECYCLE_TABLE:
            lifecycle_counts = dict(stations)
        total_rows = sum(stations.values())
        if total_rows < MIN_ROWS:
            skipped.append({"table": table, "reason": f"行数 {total_rows} < {MIN_ROWS}"})
            continue
        time_column, time_join, anchor_reason = _time_anchor(names, all_names)
        if not time_column and not time_join:
            skipped.append({"table": table, "reason": anchor_reason})
            continue
        table_entries.append(
            {
                "table": table,
                "numbers": numbers,
                "names": names,
                "all_names": all_names,
                "stations": stations,
                "time_column": time_column,
                "time_join": time_join,
            }
        )
        for code in stations:
            if STATION_CODE_RE.match(code):
                per_station.setdefault(code, [])

    # 再逐表生成点位。每个工位单独判断时间锚点：生命周期表里没有这个工位时
    # 退到 CreateTime，避免生成一条永远查不到数的点。
    for item in table_entries:
        table = item["table"]
        time_column = item["time_column"]
        time_join = item["time_join"]
        all_names = item["all_names"]
        for column in item["numbers"]:
            if column in _SKIP_COLUMNS or column.endswith(_LIMIT_SUFFIX):
                continue
            key = f"{table}.{column}"
            unit = units.get(key) or UNIT_HINTS.get(column, "")
            for code in item["stations"]:
                if code not in per_station:
                    continue
                station_filter = f"StationCode = '{code}'"
                point_time_column = time_column
                point_time_join: dict[str, Any] | None = None
                if not point_time_column and time_join:
                    if lifecycle_counts.get(code, 0) > 0:
                        point_time_join = {**time_join, "filter": station_filter}
                    elif "CreateTime" in all_names:
                        point_time_column = "CreateTime"
                    else:
                        continue
                usable_rows, low, high = _usable_stats(
                    kit,
                    table=table,
                    column=column,
                    code=code,
                    time_column=point_time_column,
                    time_join=point_time_join,
                )
                if usable_rows <= 0:
                    continue
                analyzable = low is not None and high is not None and high > low
                per_station[code].append(
                    {
                        "param": column,
                        "propertyName": NAME_HINTS.get(column, column),
                        "table": table,
                        "column": column,
                        "filter": station_filter,
                        "timeColumn": point_time_column,
                        "timeJoin": point_time_join,
                        "unit": unit,
                        "rowCount": usable_rows,
                        "valueMin": round(low, 6) if low is not None else None,
                        "valueMax": round(high, 6) if high is not None else None,
                        "analyzable": analyzable,
                        "reason": "" if analyzable else "整列同值，只能看趋势，不能做能力分析",
                    }
                )

    devices: list[dict[str, Any]] = []
    for code in sorted(per_station):
        points = _dedupe(per_station.get(code) or [])
        if not points:
            continue
        meta = registry.get(code) or {}
        name = str(meta.get("name") or code)
        kind, kind_name = _kind_of(name)
        devices.append(
            {
                "deviceId": code,
                "deviceName": name,
                "deviceKind": kind,
                "deviceKindName": kind_name,
                "workstationCode": code,
                "lineCode": line["code"],
                "workshop": line["workshop"],
                "vendor": "峰梅",
                "lineSide": meta.get("lineSide", ""),
                "equipment": list(meta.get("equipment") or []),
                "processes": list(meta.get("processes") or []),
                "pointCount": len(points),
                "rowCount": sum(int(p.get("rowCount") or 0) for p in points),
                "points": points,
            }
        )

    return {
        "_doc": [
            "华翔电池包产线「设备 / 点位」目录（由 tools/gen_device_point_map.py 生成，勿手改）。",
            "device = 库内真实工位（StationCode）；param = 业务表里的数值列名。",
            "工位名/设备编码来自 Pack_EquipmentStatus，工序来自 Pack_RouteProcess。",
            "timeColumn 为空时用 timeJoin 指定的表按电池包 + 工位回填测量时刻。",
        ],
        "version": 1,
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "generatedBy": "tools/gen_device_point_map.py",
        "deviceGranularity": "station",
        "line": line,
        "devices": devices,
        "skippedTables": skipped,
    }


def _dedupe(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同工位内 param 必须唯一；重名时加表名前缀而不是丢弃。"""
    seen: dict[str, int] = {}
    for point in points:
        seen[point["param"]] = seen.get(point["param"], 0) + 1
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    for point in points:
        param = point["param"]
        if seen[param] > 1:
            prefix = point["table"].replace("Pack_", "").replace("Data", "")
            param = f"{prefix}_{param}"
        unique = param
        index = 2
        while unique in used:
            unique = f"{param}_{index}"
            index += 1
        used.add(unique)
        out.append({**point, "param": unique})
    out.sort(key=lambda item: (item["table"], item["column"]))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只校验现有文件是否与库内一致")
    parser.add_argument("--stdout", action="store_true", help="打印到标准输出，不写文件")
    args = parser.parse_args()

    payload = build()
    text = json.dumps(payload, ensure_ascii=False, indent=2)

    if args.stdout:
        print(text)
        return 0

    if args.check:
        try:
            current = json.loads(OUTPUT.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            print(f"[check] {OUTPUT} 不存在或无法解析")
            return 1
        same = _fingerprint(current) == _fingerprint(payload)
        print(f"[check] {'一致' if same else '不一致，请重新生成'}")
        return 0 if same else 2

    OUTPUT.write_text(text + "\n", encoding="utf-8")
    devices = payload["devices"]
    points = sum(len(item["points"]) for item in devices)
    print(f"[ok] 写出 {OUTPUT}")
    print(f"[ok] 设备 {len(devices)} 个 / 点位 {points} 个 / 跳过表 {len(payload['skippedTables'])} 张")
    for item in devices:
        tables = sorted({p["table"] for p in item["points"]})
        print(f"  {item['deviceId']} {item['deviceName']}: {len(item['points'])} 点位, {len(tables)} 表")
    return 0


def _fingerprint(payload: dict[str, Any]) -> str:
    slim = {
        "line": payload.get("line"),
        "devices": [
            {
                "deviceId": item.get("deviceId"),
                "points": [
                    {key: point.get(key) for key in ("param", "table", "column", "timeColumn", "timeJoin", "unit")}
                    for point in item.get("points") or []
                ],
            }
            for item in payload.get("devices") or []
        ],
    }
    return json.dumps(slim, ensure_ascii=False, sort_keys=True)


if __name__ == "__main__":
    raise SystemExit(main())
