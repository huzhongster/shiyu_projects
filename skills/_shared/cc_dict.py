#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序数据技能集 —— 元信息词典访问层（**纯离线，不连库**）。

三个真相源：

* ``dict/device_dictionary.json`` —— 设备主数据 + 产线 + 班次 + 行数
* ``dict/point_dictionary.json``  —— 78 个点位的物理含义/值模式/统计/tsdb 映射
* ``dict/ts_mapping.json``        —— 存储模型 + Flux 查询样例
* ``dict/point_override.json``    —— **人工补全层**（unit/lsl/usl/meaning/enumMap）
  —— 该文件可能不存在，缺失时本模块返回空 dict，不报错

本模块的核心价值不是"读 JSON"，而是把**数据实况固化成守卫规则**：
53 个点位全天恒定、3 个点位全无效、`unit/lsl/usl` 78/78 为 null。
上层分析技能调用 :func:`guard` 决定"这个点位能不能出结论"，
避免把"没有变化"报告成"零异常"。

用法::

    from cc_dict import all_points, get_point, guard, effective_limits

    p = get_point("SP-YZ-JQ0443", "AT_P_NACC_A1")
    print(p["propertyName"], guard(p)["skip"])       # 蓄能器压力 False
    print(effective_limits(p)["has_spec"])           # False（无规范限）
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from cc_paths import paths

# ---------------------------------------------------------------------------
# 守卫码（上层技能按此分流处理，不要自己拼字符串）
# ---------------------------------------------------------------------------
GUARD_ALL_INVALID = "all_invalid"          # 全部是 -1e7 无效哨兵
GUARD_CONSTANT = "constant"                # 全天恒定，统计无意义
GUARD_NO_VARIATION = "no_variation"        # distinct <= 1
GUARD_INSUFFICIENT = "insufficient"        # 样本数不足
GUARD_BINARY = "binary_switch"             # 开关量：没有"偏离"概念，只有状态翻转
GUARD_OK = "ok"

_GUARD_TEXT = {
    GUARD_ALL_INVALID: "该点位全部取值为无效哨兵（-1e7），原始数据本身没有有效读数",
    GUARD_CONSTANT: "该点位全天恒定（valueMode=constant_measurement），波动分析无意义",
    GUARD_NO_VARIATION: "该点位实测 distinct<=1，没有可比较的变化",
    GUARD_INSUFFICIENT: "样本数不足，不足以做统计推断",
    GUARD_BINARY: "该点位是开关量（只有 0/1），应做状态翻转/时长分析而不是偏离检测",
    GUARD_OK: "",
}

#: 这些 valueMode 表示"读数不随时间变化"
NON_VARYING_MODES = frozenset({"constant_measurement", "static_config", "all_invalid"})


# ---------------------------------------------------------------------------
# 原始 JSON 缓存加载
# ---------------------------------------------------------------------------
def _load(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover
        raise ValueError(f"词典 JSON 解析失败：{path}：{exc}") from exc


_CACHE: Dict[str, Any] = {}


def _cached(key: str, path: Path, default: Any = None) -> Any:
    if key not in _CACHE:
        _CACHE[key] = _load(path, default)
    return _CACHE[key]


def clear_cache() -> None:
    _CACHE.clear()


def point_dictionary() -> Dict[str, Any]:
    return _cached("points", paths().point_dict, {}) or {}


def device_dictionary() -> Dict[str, Any]:
    return _cached("devices", paths().device_dict, {}) or {}


def ts_mapping() -> Dict[str, Any]:
    return _cached("ts", paths().ts_mapping, {}) or {}


def override_layer() -> Dict[str, Any]:
    """人工补全层。文件不存在时返回 ``{}``（这是合法状态，不是错误）。"""
    return _cached("override", paths().point_override, {}) or {}


def schema_export() -> Dict[str, Any]:
    return _cached("schema", paths().schema_export, {}) or {}


def thresholds() -> Dict[str, Any]:
    """分析阈值（``conf/cc_thresholds.json``）。文件缺失时返回 ``{}``。

    技能里请用 :func:`threshold` 取值而不是硬编码数字，这样现场调阈值
    不用改代码。
    """
    return _cached("thresholds", paths().thresholds, {}) or {}


def threshold(dotted: str, default: Any = None) -> Any:
    """按点分路径取阈值，例 ``threshold("anomaly.zscore.threshold", 3.0)``。"""
    cur: Any = thresholds()
    for part in str(dotted).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return default if cur is None else cur


# ---------------------------------------------------------------------------
# 点位
# ---------------------------------------------------------------------------
def all_points() -> Dict[str, Dict[str, Any]]:
    """``{"deviceId|PARAMCODE": point}``。"""
    return dict(point_dictionary().get("points") or {})


def iter_points() -> Iterable[Dict[str, Any]]:
    return all_points().values()


def point_key(device_id: str, param_code: str) -> str:
    return f"{device_id}|{str(param_code).strip().upper()}"


def get_point(device_id: str, param_code: str) -> Optional[Dict[str, Any]]:
    """按 ``(deviceId, paramCode)`` 取点位；paramCode 大小写不敏感。"""
    pts = all_points()
    key = point_key(device_id, param_code)
    if key in pts:
        return pts[key]
    # 容错：paramCode 在全库唯一时允许省略 deviceId 的精确匹配
    hits = [p for p in pts.values()
            if p.get("paramCode") == str(param_code).strip().upper()]
    if len(hits) == 1:
        return hits[0]
    return None


def require_point(device_id: str, param_code: str) -> Dict[str, Any]:
    p = get_point(device_id, param_code)
    if p is None:
        raise KeyError(
            f"点位不存在：deviceId={device_id} paramCode={param_code}\n"
            "用 cc-point-catalog 的 list_points.py --search <关键词> 查正确编码"
        )
    return p


def points_of_device(device_id: str) -> List[Dict[str, Any]]:
    return [p for p in iter_points() if p.get("deviceId") == device_id]


def find_points(*, keyword: Optional[str] = None,
                device_id: Optional[str] = None,
                param_code: Optional[str] = None,
                physical_quantity: Optional[str] = None,
                data_type: Optional[str] = None,
                value_mode: Optional[str] = None,
                semantics: Optional[str] = None,
                category: Optional[str] = None,
                min_rows: int = 0,
                usable_only: bool = False) -> List[Dict[str, Any]]:
    """多维筛选点位。``keyword`` 匹配 paramCode / propertyName / meaning / deviceName。"""
    kw = (keyword or "").strip().lower()
    out: List[Dict[str, Any]] = []
    for p in iter_points():
        if device_id and p.get("deviceId") != device_id:
            continue
        if param_code and p.get("paramCode") != str(param_code).upper():
            continue
        if physical_quantity and p.get("physicalQuantity") != physical_quantity:
            continue
        if data_type and str(p.get("dataType", "")).upper() != str(data_type).upper():
            continue
        if value_mode and p.get("valueMode") != value_mode:
            continue
        if semantics and p.get("semantics") != semantics:
            continue
        if category and p.get("category") != category:
            continue
        if min_rows and int((p.get("stats") or {}).get("count") or 0) < min_rows:
            continue
        if usable_only and guard(p)["skip"]:
            continue
        if kw:
            hay = " ".join(str(p.get(k) or "") for k in
                           ("paramCode", "propertyName", "meaning", "deviceName")).lower()
            if kw not in hay:
                continue
        out.append(p)
    return out


def search(kw: str) -> List[Dict[str, Any]]:
    return find_points(keyword=kw)


# ---------------------------------------------------------------------------
# 设备
# ---------------------------------------------------------------------------
def all_devices() -> List[Dict[str, Any]]:
    return list(device_dictionary().get("devices") or [])


def device_index() -> Dict[str, Dict[str, Any]]:
    idx: Dict[str, Dict[str, Any]] = {}
    for d in all_devices():
        if d.get("deviceId"):
            idx[d["deviceId"]] = d
    return idx


def resolve_device(token: str) -> Optional[Dict[str, Any]]:
    """接受 deviceId / 中文名 / workstationCode / tsdbSeries 任一写法。"""
    t = str(token or "").strip()
    if not t:
        return None
    tl = t.lower()
    for d in all_devices():
        cands = [
            d.get("deviceId"), d.get("deviceName"), d.get("workstationCode"),
            d.get("tsdbSeries"), d.get("dId"),
        ]
        if any(str(c or "").lower() == tl for c in cands):
            return d
    for d in all_devices():  # 再试子串
        if tl in str(d.get("deviceName") or "").lower():
            return d
    return None


def line_info() -> Dict[str, Any]:
    return dict(device_dictionary().get("line") or {})


def shift_windows() -> Dict[str, Any]:
    """返回班次定义 ``{"A": {"start","end","name"}, "B": ...}``。"""
    return dict(line_info().get("shifts") or {})


def devices_of_line(line_code: Optional[str] = None) -> List[Dict[str, Any]]:
    if not line_code:
        return all_devices()
    return [d for d in all_devices() if d.get("lineCode") == line_code]


# ---------------------------------------------------------------------------
# 单位 / 规范限 / 人工补全
# ---------------------------------------------------------------------------
def _override_for(param_code: str) -> Dict[str, Any]:
    ov = override_layer()
    return dict((ov.get("points") or {}).get(str(param_code).strip().upper()) or {})


def effective_unit(point: Dict[str, Any]) -> Dict[str, Any]:
    """返回 ``{value, candidate, basis, source, confirmed, display}``。

    ``value`` 只有在人工确认后才非空；``candidate`` 是推断提示，**不可当单位用**。
    技能输出中请用 ``display``：未确认时是 ``"unit-unconfirmed"``。
    """
    ov = _override_for(point.get("paramCode") or "")
    value = point.get("unit")
    source = point.get("unitSource") or ("manual" if value else "pending")
    if value is None and ov.get("unit"):
        value, source = ov["unit"], "manual"
    confirmed = bool(value) and source == "manual"
    return {
        "value": value,
        "candidate": point.get("unitCandidate"),
        "basis": point.get("unitCandidateBasis"),
        "source": source,
        "confirmed": confirmed,
        "display": value if confirmed else "unit-unconfirmed",
    }


def effective_limits(point: Dict[str, Any], *,
                     spec_override: Optional[Dict[str, Any]] = None
                     ) -> Dict[str, Any]:
    """返回 ``{lsl, usl, target, source, has_spec, has_both_limits, has_target}``。

    三层来源，优先级从低到高：

    1. ``dict/point_dictionary.json`` 自带的 ``lsl/usl/target``（只读产物）
    2. ``dict/point_override.json`` 的人工补全层（只读产物）
    3. **``spec_override``** —— 调用方传入的 ``cc_specs.resolve()`` 结果，即
       ``conf/cc_spec_limits.json``（唯一可写来源）

    为什么第 3 层要由调用方传进来：本模块刻意**不 import cc_specs**，
    否则 ``cc_specs`` → ``cc_dict`` → ``cc_specs`` 形成循环依赖。上层
    （``core/ts_source.py``）同时能拿到两者，由它做叠加最干净。

    历史坑：这里原本把 ``has_spec`` 定义成 ``lsl is not None and usl is not None``，
    而 ``cc_specs.resolve()`` 用的是 **or**。两套口径导致「单侧规格」在一个接口里
    有规范限、在另一个接口里没有。现在统一为 **or**：单侧规格也是规格，
    ``_spc.capability`` 本来就支持单侧（只出 ``cpu`` 或 ``cpl``）。
    需要「必须双侧齐全」的调用方请用 :data:`has_both_limits`。
    """
    ov = _override_for(point.get("paramCode") or "")
    lsl = point.get("lsl") if point.get("lsl") is not None else ov.get("lsl")
    usl = point.get("usl") if point.get("usl") is not None else ov.get("usl")
    target = point.get("target") if point.get("target") is not None else ov.get("target")
    source = point.get("limitSource") or "pending"
    if (lsl is not None or usl is not None) and source == "pending":
        source = "manual"

    if isinstance(spec_override, dict) and spec_override.get("has_spec"):
        if spec_override.get("lsl") is not None:
            lsl = spec_override["lsl"]
        if spec_override.get("usl") is not None:
            usl = spec_override["usl"]
        if spec_override.get("target") is not None:
            target = spec_override["target"]
        source = spec_override.get("source") or source

    return {
        "lsl": lsl,
        "usl": usl,
        "target": target,
        "source": source,
        "has_spec": lsl is not None or usl is not None,
        "has_both_limits": lsl is not None and usl is not None,
        "has_target": target is not None,
    }


def effective_meaning(point: Dict[str, Any]) -> Dict[str, Any]:
    ov = _override_for(point.get("paramCode") or "")
    meaning = point.get("meaning") or ov.get("meaning")
    confirmed = bool(point.get("meaningConfirmed")) or (ov.get("meaning") is not None)
    return {"value": meaning, "confirmed": confirmed,
            "source": point.get("meaningSource") or ("manual" if confirmed else "pending")}


# ---------------------------------------------------------------------------
# 守卫：能不能出结论
# ---------------------------------------------------------------------------
def guard(point: Dict[str, Any], *, min_samples: int = 30,
          allow_constant: bool = False) -> Dict[str, Any]:
    """判定该点位能否进入"波动类"分析。

    返回 ``{skip: bool, code: str, reason: str, hint: str}``。
    ``skip=True`` 时上层技能**必须**输出"跳过"而不是"0 异常"。
    """
    stats = point.get("stats") or {}
    mode = point.get("valueMode")
    n = int(stats.get("count") or 0)
    distinct = stats.get("distinct")

    if point.get("dataQuality") not in (None, "good") or mode == "all_invalid":
        return _g(GUARD_ALL_INVALID, n)

    if not allow_constant and mode in NON_VARYING_MODES:
        return _g(GUARD_CONSTANT, n)

    if distinct is not None and int(distinct) <= 1:
        return _g(GUARD_NO_VARIATION, n)

    if str(point.get("dataType", "")).upper() == "SWITCH" and distinct is not None \
            and int(distinct) <= 2:
        return _g(GUARD_BINARY, n)

    if n < min_samples:
        return _g(GUARD_INSUFFICIENT, n)

    return {"skip": False, "code": GUARD_OK, "reason": "", "hint": "", "samples": n}


def _g(code: str, n: int) -> Dict[str, Any]:
    hints = {
        GUARD_ALL_INVALID: "检查上游采集是否根本没接；不要用它做任何结论",
        GUARD_CONSTANT: "改看「是否需要更长窗口」清单，或直接读原始值确认设定值",
        GUARD_BINARY: "改用开关状态翻转次数/占空比分析",
        GUARD_INSUFFICIENT: "扩大时间窗口或降低最小样本要求",
        GUARD_NO_VARIATION: "无变化可分析",
    }
    return {"skip": True, "code": code, "reason": _GUARD_TEXT.get(code, code),
            "hint": hints.get(code, ""), "samples": n}


def guard_values(values: Sequence[float], point: Dict[str, Any],
                 *, min_samples: int = 30) -> Dict[str, Any]:
    """运行时守卫：词典说"有变化"但实际取数发现全一样时兜底。"""
    g = guard(point, min_samples=min_samples, allow_constant=True)
    if g["skip"]:
        return g
    vals = [v for v in values if v is not None]
    if len(vals) < min_samples:
        return _g(GUARD_INSUFFICIENT, len(vals))
    if len(set(vals)) <= 1:
        return _g(GUARD_NO_VARIATION, len(vals))
    return {"skip": False, "code": GUARD_OK, "reason": "", "hint": "", "samples": len(vals)}


# ---------------------------------------------------------------------------
# 存储模型 / Flux 片段
# ---------------------------------------------------------------------------
def storage_model() -> Dict[str, Any]:
    """返回 ``ts_mapping.json`` 的 ``influxdb`` 段（含 tag/field 定义）。"""
    return dict(ts_mapping().get("influxdb") or {})


def tag_keys() -> Tuple[str, ...]:
    got = storage_model().get("tagKeys")
    return tuple(got) if got else ("deviceId", "paramCode", "dataType")


def field_keys() -> Tuple[str, ...]:
    got = storage_model().get("fieldKeys")
    return tuple(got) if got else ("paramValue", "batchId", "arriveLagMs", "shift")


def measurement() -> str:
    return str(storage_model().get("measurement") or "equipment_ts")


def reject_measurement() -> str:
    return str(storage_model().get("rejectMeasurement") or "equipment_ts_reject")


def series_filter(point_or_device: Any, param_code: Optional[str] = None) -> str:
    """生成 Flux ``filter`` 里的断言片段。

    两种调用：``series_filter(point_dict)`` 或
    ``series_filter("SP-YZ-JQ0443", "AT_P_NACC_A1")``。
    """
    if isinstance(point_or_device, dict):
        dev = point_or_device.get("deviceId")
        par = point_or_device.get("paramCode")
    else:
        dev, par = point_or_device, param_code
    return f'r.deviceId == "{dev}" and r.paramCode == "{par}"'


def flux_query_examples() -> Dict[str, str]:
    return dict(storage_model().get("queryExamples") or {})


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def summary() -> Dict[str, Any]:
    pd = point_dictionary()
    dd = device_dictionary()
    return {
        "pointCount": len(all_points()),
        "deviceCount": len(all_devices()),
        "rowCount": (dd.get("summary") or {}).get("rowCount"),
        "timeRange": (dd.get("summary") or {}).get("timeRange"),
        "byValueMode": (pd.get("summary") or {}).get("byValueMode"),
        "pending": (pd.get("summary") or {}).get("pending"),
        "line": line_info(),
        "storage": {"measurement": measurement(), "tags": list(tag_keys()),
                    "fields": list(field_keys()),
                    "reject": reject_measurement()},
        "overrideLoaded": bool(override_layer()),
        "missingFiles": paths().missing(),
    }


if __name__ == "__main__":  # pragma: no cover - 自检
    import pprint

    pprint.pprint(summary())
