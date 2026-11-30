#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸 —— InfluxDB 2.x 访问薄封装（无任何硬编码凭据）。

与 deepagent ``influxdb-skill/scripts/influx_client.py`` 的刻意差异
--------------------------------------------------------------
它的文件里写死了一个 fallback token（并在 docstring 里自认是安全隐患）。
本文件**不这么做**：token 只从 ``conf/ts_sink.json`` 或 ``CC_INFLUXDB_TOKEN``
读取，两者都没有就报错并给出设置方法。

硬性约束（踩过的坑，别重犯）
----------------------------
* Flux 的 ``range(start: 1785513600000)`` 在 InfluxDB 2.1.1 OSS 上返回 0 行
  —— **只传 RFC3339 字符串**，整数纳秒时间戳会被静默忽略。
* ``schema.measurementTagKeys`` / ``schema.measurementFieldKeys`` 在 2.1.1
  OSS 上是坏的 —— 一律用 ``keys() |> keep(columns:["_value"])`` 与
  ``distinct(column: "_field")``。
* ``min()/max()`` 不能聚合 ``_time`` —— 取首末点用 ``first()/last()``。
* 不允许把 ``FluxTable`` / ``FluxRecord`` 直接喂给 ``write_api.write()``。

作为模块使用::

    from cc_influx_client import open_client, query_records, time_bounds

    with open_client() as c:
        rows = query_records(c, 'from(bucket:"changcheng_line_ts") |> range(start:-24h)')

作为命令行::

    python3 cc_influx_client.py --check
    python3 cc_influx_client.py --range
    python3 cc_influx_client.py --series
    python3 cc_influx_client.py --flux 'from(bucket:"changcheng_line_ts") |> range(start:-1d) |> limit(n:5)'
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# --- _shared 引导 -----------------------------------------------------------
_SHARED = Path(__file__).resolve().parents[2] / "_shared"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

from cc_env import get_client, influx_settings, redact          # noqa: E402
from cc_paths import paths                                      # noqa: E402

TZ_UTC8 = timezone(timedelta(hours=8))

#: 允许的时间表达式
_REL_RE = re.compile(r"^-(\d+)([smhdw])$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DEVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,63}$")
_PARAM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_]{0,63}$")

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------
def to_rfc3339(value: Any) -> str:
    """把用户时间表达转成 Flux 能正确识别的 RFC3339 字符串。

    支持：``-24h`` / ``-7d`` / ``2026-08-01`` / ``2026-08-01 08:00:00`` /
    ``2026-08-01T00:00:00+08:00`` / ``now()`` / ``datetime``。

    为什么必须转换：2.1.1 OSS 上 ``range(start: 1785513600000)`` 返回 0 行，
    整数纳秒被静默丢弃。这里统一出口，杜绝各脚本各写一套。
    """
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=TZ_UTC8)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    s = str(value).strip()
    if not s:
        raise ValueError("时间参数为空")
    if s in ("now()", "now"):
        return "now()"
    if _REL_RE.match(s):
        return s
    if _DATE_RE.match(s):
        return f"{s}T00:00:00+08:00"
    if re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$", s):
        s2 = s.replace(" ", "T")
        if s2.count(":") == 1:
            s2 += ":00"
        return f"{s2}+08:00"
    if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})$", s):
        return s
    if re.match(r"^\d{10}$", s):              # 秒级 epoch
        return datetime.fromtimestamp(int(s), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if re.match(r"^\d{13}$", s):              # 毫秒级 epoch
        return datetime.fromtimestamp(int(s) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    raise ValueError(
        f"无法识别的时间：{s!r}。支持 -24h / -7d / 2026-08-01 / "
        f"2026-08-01T08:00:00+08:00 / now() / 10~13 位时间戳"
    )


def day_bounds(day: str) -> Tuple[str, str]:
    """``2026-08-01`` → ``(start, stop)`` 的 RFC3339（UTC+8 自然日）。"""
    d = str(day).strip()
    if not _DATE_RE.match(d):
        raise ValueError(f"日期格式应为 YYYY-MM-DD：{day!r}")
    start = datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=TZ_UTC8)
    return to_rfc3339(start), to_rfc3339(start + timedelta(days=1))


def ms_to_text(ms: Any) -> str:
    if ms is None:
        return "—"
    try:
        return datetime.fromtimestamp(int(ms) / 1000, TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"


# ---------------------------------------------------------------------------
# 校验（防 Flux 注入）
# ---------------------------------------------------------------------------
def check_device(device: Optional[str]) -> Optional[str]:
    if device in (None, ""):
        return None
    if not _DEVICE_RE.match(str(device)):
        raise ValueError(f"deviceId 非法（只允许字母数字下划线连字符）：{device!r}")
    return str(device)


def check_param(param: Optional[str]) -> Optional[str]:
    if param in (None, ""):
        return None
    if not _PARAM_RE.match(str(param)):
        raise ValueError(f"paramCode 非法（只允许字母数字下划线）：{param!r}")
    return str(param).upper()


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------
@contextmanager
def open_client(*, verify: bool = True):
    """上下文管理器包装，保证 ``close()``。"""
    client = get_client(verify=verify)
    try:
        yield client
    finally:
        try:
            client.close()
        except Exception:  # noqa: BLE001
            pass


def query_records(client, flux: str, *, label: str = "query") -> List[Any]:
    """执行 Flux，返回扁平化的记录列表（``[{_time, _value, _field, ...tags}]``）。"""
    from influxdb_client.client.flux_table import FluxRecord  # noqa: F401

    tables = client.query_api().query(flux, org=influx_settings().org)
    rows: List[Dict[str, Any]] = []
    for table in tables:
        for rec in table.records:
            d = dict(rec.values)
            t = d.get("_time")
            if isinstance(t, datetime):
                d["_time"] = t.astimezone(TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
                d["_ts_ms"] = int(t.timestamp() * 1000)
            rows.append(d)
    return rows


def query_pair(client, flux: str) -> Tuple[List[str], List[List[Any]]]:
    """执行 Flux，返回 ``(columns, rows)`` —— 适合直接写 CSV。"""
    tables = client.query_api().query(flux, org=influx_settings().org)
    columns: List[str] = []
    rows: List[List[Any]] = []
    for table in tables:
        for rec in table.records:
            for k in rec.values:
                if k not in columns:
                    columns.append(k)
            rows.append([_cell(v) for v in rec.values.values()])
    return columns, rows


def _cell(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.astimezone(TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
    return v


def scalar(client, flux: str) -> Any:
    """取单个标量值（第一个表的第一个记录的 ``_value``）。"""
    row = one_record(client, flux)
    return None if row is None else row.get("_value")


def one_record(client, flux: str) -> Optional[Dict[str, Any]]:
    """返回第一条记录的 ``values`` 字典（不做列裁剪，避免 ``get_value()`` 缺列报错）。"""
    tables = client.query_api().query(flux, org=influx_settings().org)
    for table in tables:
        for rec in table.records:
            return dict(rec.values)
    return None


# ---------------------------------------------------------------------------
# 常用查询
# ---------------------------------------------------------------------------
def time_bounds(client, bucket: Optional[str] = None,
                measurement: Optional[str] = None,
                field: Optional[str] = None) -> Dict[str, Any]:
    """探测 bucket 内数据的真实时间范围（毫秒）。

    实现要点：
    * ``min()/max()`` **不能聚合 ``_time``**，且 ``first()/last()`` 是按 group
      逐系列各出一条。这里 ``group()`` 打散成单组再 ``sort`` + ``limit(n:1)``。
    * 跨 series 合并**必须锁定单一 field**：paramValue(float)、arriveLagMs(int)、
      batchId(string) 类型不同，group() 直接报
      ``schema collision: cannot group integer and string types together``。
    * 降采样表没有 ``paramValue``（只有 paramMean/sampleCount），所以 field 需要
      自动探测，不能写死。
    """
    st = influx_settings()
    b = bucket or st.bucket
    m = measurement or st.measurement
    base = (
        f'from(bucket: "{b}") |> range(start: 0) '
        f'|> filter(fn: (r) => r._measurement == "{m}") '
    )
    fld = field or _primary_field(client, b, m, base)
    pv = base + (f'|> filter(fn: (r) => r._field == "{fld}") ' if fld else "")
    row_first = one_record(
        client, pv + '|> group() |> sort(columns: ["_time"]) |> limit(n: 1)')
    row_last = one_record(
        client, pv + '|> group() |> sort(columns: ["_time"], desc: true) |> limit(n: 1)')
    first = row_first.get("_time") if row_first else None
    last = row_last.get("_time") if row_last else None
    cnt = scalar(
        client, pv + '|> count() |> keep(columns: ["_value"]) |> group() |> sum() '
                     '|> keep(columns: ["_value"])')
    out = {
        "bucket": b,
        "measurement": m,
        "field": fld,
        "first": ms_to_text(_ms(first)),
        "last": ms_to_text(_ms(last)),
        "firstMs": _ms(first),
        "lastMs": _ms(last),
        "rows": int(cnt) if cnt is not None else None,
    }
    if out["firstMs"] and out["lastMs"]:
        out["spanHours"] = round((out["lastMs"] - out["firstMs"]) / 3_600_000, 2)
    return out


def _primary_field(client, bucket: str, measurement: str, base: str) -> Optional[str]:
    """选一个能代表「一个数据点」的数值 field：优先 paramValue，否则取第一个。"""
    rows = query_records(client, base + '|> keep(columns: ["_field"]) '
                                       '|> group() |> distinct(column: "_field") '
                                       '|> keep(columns: ["_value"])')
    names = sorted(str(r.get("_value")) for r in rows if r.get("_value") is not None)
    if not names:
        return None
    if "paramValue" in names:
        return "paramValue"
    if "rawValue" in names:
        return "rawValue"
    return names[0]


def _ms(v: Any) -> Optional[int]:
    if isinstance(v, datetime):
        return int(v.timestamp() * 1000)
    return None


def list_series(client, bucket: Optional[str] = None,
                measurement: Optional[str] = None,
                field: Optional[str] = None) -> List[Dict[str, Any]]:
    """列出 ``(deviceId, paramCode, dataType)`` 组合及各自行数。

    field 自动探测（原始表是 ``paramValue``，降采样表是 ``paramMean``），
    否则降采样表会一律返回空列表。
    """
    st = influx_settings()
    b = bucket or st.bucket
    m = measurement or st.measurement
    base = (
        f'from(bucket: "{b}") |> range(start: 0) '
        f'|> filter(fn: (r) => r._measurement == "{m}") '
    )
    fld = field or _primary_field(client, b, m, base)
    flux = (
        base
        + (f'|> filter(fn: (r) => r._field == "{fld}") ' if fld else "")
        + '|> group(columns: ["deviceId", "paramCode", "dataType"]) '
          '|> count() |> keep(columns: ["deviceId", "paramCode", "dataType", "_value"])'
    )
    rows = query_records(client, flux)
    out = [{"deviceId": r.get("deviceId"), "paramCode": r.get("paramCode"),
            "dataType": r.get("dataType"), "rows": r.get("_value")} for r in rows]
    out.sort(key=lambda x: (str(x["deviceId"]), str(x["paramCode"])))
    return out


def point_bounds(client, devices: Optional[Sequence[str]] = None, *,
                 bucket: Optional[str] = None,
                 measurement: Optional[str] = None,
                 field: Optional[str] = None,
                 value_bounds: bool = True) -> List[Dict[str, Any]]:
    """每个 ``(deviceId, paramCode)`` 的**实测**读数条数 / 首末时间 / 取值界。

    为什么需要它：点位字典 ``dict/point_dictionary.json`` 里的 ``stats`` 是
    **灌库当时那份 CSV 的剖面**（本项目就是 2026-08-01 一天）。后来再倒灌历史
    数据，字典不会自己变，于是页面拿字典的 ``lastTsMs`` 当时间轴末端，就永远只能
    拉到那一天。这个函数永远问库要答案。

    返回::

        [{deviceId, paramCode, rows, firstMs, lastMs, first, last, min, max}, ...]

    实现要点（都是踩过的坑）：
    * ``range`` 只吃 RFC3339，整数纳秒时间戳会被静默忽略 → 一律用字面量。
    * 首末时间不能直接对 ``_time`` 聚合：``min()/max()`` 只聚合 ``_value``。
      先把 ``_time`` 复制成 ``_value``（``duplicate`` 保留 time 类型）再 ``min()/max()``。
    * ``duplicate`` 前必须 ``keep(columns: ["_time", ...])``，否则原 ``_value``
      还在，类型冲突会报 schema collision。
    * 必须锁单一 ``_field``（默认自动探测）：同一 measurement 里 float/int/string
      混存，``group()`` 会把它们凑到一起直接报错。
    * 这些查询都是 Flux 侧聚合，每个设备 5 条查询合计约 0.15 s，**不拉原始行**。
    """
    st = influx_settings()
    b = bucket or st.bucket
    m = measurement or st.measurement
    probe = (f'from(bucket: "{b}") |> range(start: 1970-01-01T00:00:00Z) '
             f'|> filter(fn: (r) => r._measurement == "{m}") ')
    fld = field or _primary_field(client, b, m, probe)

    devs = [str(d).strip() for d in (devices or []) if str(d).strip()]
    for d in devs:
        if not _DEVICE_RE.match(d):
            raise ValueError(f"非法 deviceId：{d!r}")
    cond = "".join(f' and r.deviceId == "{d}"' for d in devs)

    base = probe
    if fld:
        base += f'|> filter(fn: (r) => r._field == "{fld}"{cond}) '
    else:
        base += f'|> filter(fn: (r) => true{cond}) '

    keys = '["deviceId", "paramCode"]'
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _put(rows: List[Dict[str, Any]], name: str) -> None:
        for r in rows:
            k = (str(r.get("deviceId")), str(r.get("paramCode")))
            out.setdefault(k, {"deviceId": k[0], "paramCode": k[1]})[name] = r.get("_value")

    _put(query_records(client, base +
                       f'|> group(columns: {keys}) |> count() '
                       '|> keep(columns: ["deviceId", "paramCode", "_value"])',
                       label="point_bounds.count"), "rows")

    times = (base + '|> keep(columns: ["_time", "deviceId", "paramCode"]) '
                   '|> duplicate(column: "_time", as: "_value") '
                   f'|> group(columns: {keys}) ')
    _put(query_records(client, times + '|> min()', label="point_bounds.first"), "first")
    _put(query_records(client, times + '|> max()', label="point_bounds.last"), "last")

    if value_bounds and fld:
        agg = base + f'|> group(columns: {keys}) '
        _put(query_records(client, agg + '|> min()',
                           label="point_bounds.vmin"), "min")
        _put(query_records(client, agg + '|> max()',
                           label="point_bounds.vmax"), "max")

    rows = []
    for node in out.values():
        first_ms, last_ms = _ms(node.get("first")), _ms(node.get("last"))
        rows.append({
            "deviceId": node["deviceId"],
            "paramCode": node["paramCode"],
            "rows": int(node.get("rows") or 0),
            "firstMs": first_ms,
            "lastMs": last_ms,
            "first": ms_to_text(first_ms),
            "last": ms_to_text(last_ms),
            "min": node.get("min"),
            "max": node.get("max"),
        })
    rows.sort(key=lambda x: (x["deviceId"], x["paramCode"]))
    return rows


def measurement_tags_and_fields(client, bucket: Optional[str] = None,
                                measurement: Optional[str] = None) -> Dict[str, Any]:
    """返回 ``{measurement, tags[], fields[]}``。

    用 ``keys()`` 而不是 ``schema.measurementTagKeys`` —— 后者在 2.1.1 OSS 坏掉。
    ``distinct`` 必须先把 ``group()`` 打散成单组，否则每个 series group 各出一行。
    """
    st = influx_settings()
    b = bucket or st.bucket
    m = measurement or st.measurement
    base = f'from(bucket: "{b}") |> range(start: 0) |> filter(fn: (r) => r._measurement == "{m}") '
    keys = query_records(client, base + '|> keys() |> keep(columns: ["_value"])')
    fields = query_records(client, base + '|> keep(columns: ["_field"]) '
                                         '|> group() |> distinct(column: "_field") '
                                         '|> keep(columns: ["_value"])')
    tag_names = {str(r.get("_value")) for r in keys if r.get("_value") is not None}
    field_names = {str(r.get("_value")) for r in fields if r.get("_value") is not None}
    standard = {"_value", "_field", "_measurement", "_time", "_start", "_stop"}
    return {
        "bucket": b,
        "measurement": m,
        "tags": sorted(tag_names - standard - field_names),
        "fields": sorted(field_names),
        "allKeys": sorted(tag_names),
    }


def list_measurements(client, bucket: Optional[str] = None) -> List[str]:
    st = influx_settings()
    b = bucket or st.bucket
    rows = query_records(client, f'from(bucket: "{b}") |> range(start: 0) '
                                 '|> keep(columns: ["_measurement"]) '
                                 '|> group() |> distinct(column: "_measurement") '
                                 '|> keep(columns: ["_value"])')
    return sorted(str(r.get("_value")) for r in rows if r.get("_value"))


# ---------------------------------------------------------------------------
# Flux 构造器
# ---------------------------------------------------------------------------
def build_flux(*, bucket: str, measurement: str,
               start: str, stop: Optional[str] = None,
               devices: Optional[Sequence[str]] = None,
               params: Optional[Sequence[str]] = None,
               field: str = "paramValue",
               agg: Optional[str] = None,
               window: Optional[str] = None,
               limit: Optional[int] = None,
               offset: Optional[int] = None,
               create_empty: bool = False) -> str:
    """拼 Flux。**所有数值/字符串都过白名单**，不存在拼接注入。"""
    st_start = to_rfc3339(start)
    st_stop = to_rfc3339(stop) if stop else None
    rng = f'|> range(start: {st_start}' + (f", stop: {st_stop}" if st_stop else "") + ')'

    conds = [f'r._measurement == "{measurement}"']
    if field:
        conds.append(f'r._field == "{field}"')
    devs = [check_device(d) for d in (devices or []) if d]
    pars = [check_param(p) for p in (params or []) if p]
    if devs:
        conds.append("(" + " or ".join(f'r.deviceId == "{d}"' for d in devs) + ")")
    if pars:
        conds.append("(" + " or ".join(f'r.paramCode == "{p}"' for p in pars) + ")")

    parts = [
        f'from(bucket: "{bucket}")',
        rng,
        "|> filter(fn: (r) => " + " and ".join(conds) + ")",
    ]
    if window:
        fn = agg or "mean"
        if fn not in ("mean", "min", "max", "last", "first", "sum", "count", "median", "stddev"):
            raise ValueError(f"不支持的聚合函数：{fn}")
        parts.append(
            f'|> aggregateWindow(every: {window}, fn: {fn}, createEmpty: '
            f'{"true" if create_empty else "false"}, timeSrc: "_start")'
        )
    elif agg:
        if agg not in ("mean", "min", "max", "last", "first", "sum", "count", "median",
                       "stddev", "spread"):
            raise ValueError(f"不支持的聚合函数：{agg}")
        parts.append("|> group(columns: [\"deviceId\", \"paramCode\"]) " if agg in
                     ("mean", "min", "max", "sum", "count", "median", "stddev", "spread") else "")
        parts.append(f"|> {agg}()")
    else:
        parts.append('|> sort(columns: ["_time"])')
        if offset:
            parts.append(f"|> limit(n: {int(limit or 1000)}, offset: {int(offset)})")
        elif limit:
            parts.append(f"|> limit(n: {int(limit)})")
    return "\n  ".join(p for p in parts if p)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_table(columns: Sequence[str], rows: Sequence[Sequence[Any]], limit: int = 50) -> None:
    if not columns:
        print("（无数据）")
        return
    widths = [len(str(c)) for c in columns]
    shown = list(rows)[:limit]
    for r in shown:
        for i, v in enumerate(r[:len(columns)]):
            widths[i] = max(widths[i], len(str(v)))
    line = "  ".join(str(c).ljust(widths[i]) for i, c in enumerate(columns))
    print(line)
    print("  ".join("-" * widths[i] for i in range(len(columns))))
    for r in shown:
        print("  ".join(str(v).ljust(widths[i]) for i, v in enumerate(r[:len(columns)])))
    if len(rows) > limit:
        print(f"… 共 {len(rows)} 行，仅显示前 {limit} 行")


def main(argv: Optional[List[str]] = None) -> int:
    st = influx_settings()
    ap = argparse.ArgumentParser(
        prog="cc_influx_client.py",
        description="长城压铸 InfluxDB 访问薄封装（连通性/结构/通用查询）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="连通性 + 健康检查")
    g.add_argument("--range", action="store_true", help="探测 bucket 内数据时间范围")
    g.add_argument("--series", action="store_true", help="列出所有 series（deviceId/paramCode/dataType）")
    g.add_argument("--schema", action="store_true", help="列出 measurement 的 tag/field 实际键")
    g.add_argument("--measurements", action="store_true", help="列出 bucket 内所有 measurement")
    g.add_argument("--flux", default=None, help="执行任意 Flux（只读，自行保证不写库）")
    ap.add_argument("--bucket", default=None, help=f"默认 {st.bucket}")
    ap.add_argument("--measurement", default=None, help=f"默认 {st.measurement}")
    ap.add_argument("--limit", type=int, default=50, help="表格显示行数")
    ap.add_argument("--json", action="store_true", help="输出 JSON（便于程序处理）")
    args = ap.parse_args(argv)

    try:
        with open_client() as c:
            if args.check:
                h = c.health()
                out = {
                    "url": st.url, "org": st.org, "bucket": st.bucket,
                    "measurement": st.measurement, "token": redact(st.token),
                    "status": str(getattr(h, "status", "unknown")),
                    "version": getattr(h, "version", None),
                }
                print(json.dumps(out, ensure_ascii=False, indent=2))
                return 0 if str(out["status"]).lower() == "pass" else 1

            if args.range:
                out = time_bounds(c, args.bucket, args.measurement)
            elif args.series:
                out = list_series(c, args.bucket, args.measurement)
            elif args.schema:
                out = measurement_tags_and_fields(c, args.bucket, args.measurement)
            elif args.measurements:
                out = list_measurements(c, args.bucket)
            else:
                cols, rows = query_pair(c, args.flux)
                if args.json:
                    print(json.dumps({"columns": cols, "rows": rows},
                                     ensure_ascii=False, indent=2, default=str))
                else:
                    _print_table(cols, rows, args.limit)
                return 0

        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        elif isinstance(out, list):
            if out and isinstance(out[0], dict):
                cols = list(out[0])
                _print_table(cols, [[r.get(k) for k in cols] for r in out], args.limit)
            else:
                for x in out:
                    print(x)
        elif isinstance(out, dict):
            for k, v in out.items():
                print(f"{k:14} {v}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
