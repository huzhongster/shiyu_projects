#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一数据库访问入口（供各 skill 脚本复用）。

设计要点
--------
1. **单一实现**：真正的 Flux 逻辑放在
   ``skills/cc-influxdb-skill/scripts/cc_influx_client.py``，本模块只做
   转出 + 面向分析场景的高层封装，避免 7 个技能各写一套查询。
2. **默认时间范围来自数据本身**：长城现场数据是 2026-08-01 单日，
   而机器「现在」是 2026-11，``range(-24h)`` 必然空。所以凡是不给时间时，
   自动用 ``time_bounds()`` 探测到的真实范围。
3. **按 series 分组拉取**：跨系列聚合前必须锁定单一 field（本模块已固定
   ``paramValue`` / ``paramMean``），否则 ``group()`` 会因类型冲突报错。
"""

from __future__ import annotations

import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

_SHARED = Path(__file__).resolve().parent
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

from cc_paths import paths  # noqa: E402

_CLIENT_DIR = paths().skills / "cc-influxdb-skill" / "scripts"
if not (_CLIENT_DIR / "cc_influx_client.py").exists():
    raise ImportError(
        f"找不到 Flux 客户端实现：{_CLIENT_DIR / 'cc_influx_client.py'}；"
        "本模块依赖 cc-influxdb-skill，请确认 skills/ 目录完整。"
    )
if str(_CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(_CLIENT_DIR))

from cc_influx_client import (                                    # noqa: E402,F401
    check_device,
    check_param,
    day_bounds,
    list_measurements,
    list_series,
    measurement_tags_and_fields,
    ms_to_text,
    one_record,
    open_client,
    point_bounds,
    query_pair,
    query_records,
    scalar,
    time_bounds,
    to_rfc3339,
)
from cc_env import influx_settings                             # noqa: E402

__all__ = [
    # 转出
    "check_device", "check_param", "day_bounds", "list_measurements", "list_series",
    "measurement_tags_and_fields", "ms_to_text", "one_record", "open_client",
    "query_pair", "query_records", "scalar", "time_bounds", "to_rfc3339",
    # 本模块
    "client", "data_range", "resolve_range", "fetch_many", "fetch_one",
    "fetch_fields", "count_rows", "count_rejects", "device_point_matrix",
    "point_stats",
]

Series = Tuple[str, str]  # (deviceId, paramCode)


# ---------------------------------------------------------------------------
# 连接管理
# ---------------------------------------------------------------------------
client = open_client


@contextmanager
def _conn(cl=None) -> Iterator[Any]:
    """统一「有连接就复用，没连接就自建并关闭」。

    注意：不能用 ``c = cl or open_client()`` —— ``open_client()`` 是上下文管理器，
    直接当连接用会报 ``_GeneratorContextManager has no attribute query_api``。
    """
    with ExitStack() as stack:
        yield cl if cl is not None else stack.enter_context(open_client())


# ---------------------------------------------------------------------------
# 时间范围
# ---------------------------------------------------------------------------
def data_range(cl=None) -> Dict[str, Any]:
    """返回原始表真实数据范围（毫秒 + 本地文本）。"""
    with _conn(cl) as c:
        return time_bounds(c)


def resolve_range(cl=None, start: Optional[str] = None,
                  stop: Optional[str] = None) -> Tuple[str, str]:
    """把「可选的时间参数」解析成确定的 ``(start, stop)`` RFC3339 字符串。

    两者都不给时用数据真实首末时间 —— 这是本项目的默认行为，
    因为库里只有 2026-08-01 一天，``range(-24h)`` 一定返回空。
    """
    if start and stop:
        return to_rfc3339(start), to_rfc3339(stop)
    b = data_range(cl)
    first, last = b.get("firstMs"), b.get("lastMs")
    if first is None or last is None:
        raise RuntimeError(
            f"bucket={b.get('bucket')} measurement={b.get('measurement')} 内没有数据，"
            "无法推导默认时间范围；请显式传 --start/--stop。"
        )
    # to_rfc3339 只认字符串/日期，13 位毫秒时间戳要转成 str 再进
    s = to_rfc3339(start) if start else to_rfc3339(str(int(first)))
    e = to_rfc3339(stop) if stop else to_rfc3339(str(int(last) + 1000))
    return s, e


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------
def _bucket_measurement(bucket: Optional[str], measurement: Optional[str],
                        field: str) -> Tuple[str, str, str]:
    st = influx_settings()
    b = bucket or st.bucket
    if measurement:
        m = measurement
    elif b != st.bucket and field == "paramMean":
        # 降采样桶里的 measurement 是 equipment_ts_1m
        m = f"{st.measurement}_1m"
    else:
        m = st.measurement
    return b, m, field


def _filter_clause(measurement: str, field: Optional[str],
                   devices: Optional[Sequence[str]] = None,
                   params: Optional[Sequence[str]] = None) -> str:
    """拼 filter 条件；设备/点位都过白名单，不存在注入。"""
    conds = [f'r._measurement == "{measurement}"']
    if field:
        conds.append(f'r._field == "{field}"')
    devs = [check_device(d) for d in (devices or []) if d]
    pars = [check_param(p) for p in (params or []) if p]
    if devs:
        conds.append("(" + " or ".join(f'r.deviceId == "{d}"' for d in devs) + ")")
    if pars:
        conds.append("(" + " or ".join(f'r.paramCode == "{p}"' for p in pars) + ")")
    return " and ".join(conds)


def fetch_many(start: Optional[str] = None, stop: Optional[str] = None, *,
               devices: Optional[Sequence[str]] = None,
               params: Optional[Sequence[str]] = None,
               field: str = "paramValue",
               bucket: Optional[str] = None,
               measurement: Optional[str] = None,
               cl=None) -> Dict[Series, List[Tuple[int, float]]]:
    """按 series 拉取 ``[(ts_ms, value), ...]``，按时间升序。

    * ``field`` 固定单一数值字段（跨系列 ``group()`` 才不会撞类型）；
    * 自动跳过非数值行；
    * 不给时间范围时用数据真实首末时间。
    """
    with _conn(cl) as c:
        s, e = resolve_range(c, start, stop)
        b, m, f = _bucket_measurement(bucket, measurement, field)
        flux = (
            f'from(bucket: "{b}") |> range(start: {s}, stop: {e}) '
            "|> filter(fn: (r) => " + _filter_clause(m, f, devices, params) + ") "
            '|> group(columns: ["deviceId", "paramCode"]) '
            '|> sort(columns: ["_time"])'
        )
        out: Dict[Series, List[Tuple[int, float]]] = {}
        for r in query_records(c, flux):
            dev, par = r.get("deviceId"), r.get("paramCode")
            ts, val = r.get("_ts_ms"), r.get("_value")
            if dev is None or par is None or ts is None:
                continue
            if not isinstance(val, (int, float)) or isinstance(val, bool):
                continue
            out.setdefault((str(dev), str(par)), []).append((int(ts), float(val)))
        return out


def fetch_one(device: str, param: str, start: Optional[str] = None,
              stop: Optional[str] = None, **kw) -> List[Tuple[int, float]]:
    """单 series 取数，返回 ``[(ts_ms, value)]``（不存在时返回空列表）。"""
    d = fetch_many(start, stop, devices=[device], params=[param], **kw)
    return d.get((check_device(device), check_param(param)), []) or []


def fetch_fields(device: str, param: str, fields: Sequence[str],
                 start: Optional[str] = None, stop: Optional[str] = None, *,
                 bucket: Optional[str] = None, cl=None) -> List[Dict[str, Any]]:
    """按 ``ts_ms`` 透视多个 field（如 ``shift``/``batchId``/``arriveLagMs``）。"""
    flds = [f for f in fields if f]
    if not flds:
        return []
    with _conn(cl) as c:
        st = influx_settings()
        s, e = resolve_range(c, start, stop)
        b = bucket or st.bucket
        conds = [f'r._measurement == "{st.measurement}"',
                 f'r.deviceId == "{check_device(device)}"',
                 f'r.paramCode == "{check_param(param)}"',
                 "(" + " or ".join(f'r._field == "{f}"' for f in flds) + ")"]
        flux = (f'from(bucket: "{b}") |> range(start: {s}, stop: {e}) '
                "|> filter(fn: (r) => " + " and ".join(conds) + ") "
                '|> keep(columns: ["_time", "_field", "_value"]) '
                '|> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value") '
                '|> sort(columns: ["_time"])')
        return query_records(c, flux)


def count_rows(start: Optional[str] = None, stop: Optional[str] = None, *,
               devices: Optional[Sequence[str]] = None,
               params: Optional[Sequence[str]] = None,
               field: str = "paramValue",
               bucket: Optional[str] = None,
               measurement: Optional[str] = None,
               cl=None) -> int:
    """统计行数（按 field 过滤，避免把 arriveLagMs 等也算进去）。"""
    with _conn(cl) as c:
        s, e = resolve_range(c, start, stop)
        b, m, f = _bucket_measurement(bucket, measurement, field)
        flux = (f'from(bucket: "{b}") |> range(start: {s}, stop: {e}) '
                "|> filter(fn: (r) => " + _filter_clause(m, f, devices, params) + ") "
                '|> count() |> keep(columns: ["_value"]) |> group() |> sum() '
                '|> keep(columns: ["_value"])')
        return int(scalar(c, flux) or 0)


def count_rejects(start: Optional[str] = None, stop: Optional[str] = None, *,
                  devices: Optional[Sequence[str]] = None,
                  cl=None) -> int:
    """统计拒收表行数（拒收表 field 是 ``rawValue``，没有 paramValue）。"""
    st = influx_settings()
    with _conn(cl) as c:
        s, e = resolve_range(c, start, stop)
        flux = (f'from(bucket: "{st.bucket}") |> range(start: {s}, stop: {e}) '
                "|> filter(fn: (r) => "
                + _filter_clause(st.reject_measurement, "rawValue", devices) + ") "
                '|> count() |> keep(columns: ["_value"]) |> group() |> sum() '
                '|> keep(columns: ["_value"])')
        return int(scalar(c, flux) or 0)


def device_point_matrix(cl=None) -> Dict[str, Dict[str, int]]:
    """``{deviceId: {paramCode: rows}}`` —— 库内实际存在的 series 与行数。"""
    with _conn(cl) as c:
        out: Dict[str, Dict[str, int]] = {}
        for r in list_series(c):
            out.setdefault(str(r["deviceId"]), {})[str(r["paramCode"])] = int(r["rows"] or 0)
        return out


def point_stats(cl=None, devices: Optional[Sequence[str]] = None
                ) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """``{deviceId: {paramCode: {rows, firstMs, lastMs, first, last, min, max}}}``。

    与 :func:`device_point_matrix` 的区别：这里还给**首末时间**和**取值界**，
    专门用来覆盖点位字典里那份「灌库当时那份 CSV」的过期剖面（``stats``）。
    """
    with _conn(cl) as c:
        out: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for r in point_bounds(c, devices):
            out.setdefault(str(r["deviceId"]), {})[str(r["paramCode"])] = r
        return out
