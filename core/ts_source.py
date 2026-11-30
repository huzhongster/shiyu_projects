# -*- coding: utf-8 -*-
"""时序取数 seam —— Web 层与 InfluxDB 之间**唯一**的桥。

分层约束
--------
* **本模块不拼 Flux**。所有 Flux 文本都出自
  ``skills/_shared/cc_db.py`` 与 ``skills/cc-influxdb-skill/scripts/cc_influx_client.py``。
  这里只做：参数解析 → 调用 → 结果整形。
* **本模块不做统计**。描述统计一律走 ``skills/_shared/cc_stats.py``；
  过程能力 / SPC 一律走 ``skills/cc-spc/scripts/_spc.py``。
* 元信息（设备、点位、单位、守卫）一律走 ``skills/_shared/cc_dict.py``，纯离线。

长寿数据模型（与 deepagent_plc 的差异）
---------------------------------------
源项目是 InfluxDB 1.x 的「一个 field 一个时间序列」模型，
``_field`` 才是点位轴。长城底座是 2.x 单 measurement 模型：

    measurement = equipment_ts（恒定）
    tag deviceId / paramCode / dataType
    field paramValue（恒定，另有 batchId / arriveLagMs / shift 等旁路 field）

因此**点位轴从 ``_field`` 换成了 ``paramCode``**。为了不破坏既有调用方，
输出的每条记录里 ``_field`` 与 ``paramCode`` 同时给出且取值相同，
``_value`` 与 ``paramValue`` 同理。

关于 ``limit``
--------------
Flux 的 ``limit(n)`` 是 **per-series** 的（每个 tag 组合各自截断），
所以 ``limit`` 在本模块中的语义是「**每个点位最多返回 n 条**」，不是全局上限。
返回值里用 ``capped`` / ``per_series`` 显式说明实际取了哪些、有没有被截。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.paths import ensure_skill_path

logger = logging.getLogger("changcheng_plc.ts")


# ---------------------------------------------------------------------------
# 业务异常（路由层据此映射 HTTP 状态码）
# ---------------------------------------------------------------------------
class TsError(RuntimeError):
    """时序层错误基类。"""

    code = "ts_error"
    status = 500


class TsUnavailable(TsError):
    """InfluxDB 不可达 / 依赖缺失 / token 未配置。"""

    code = "ts_unavailable"
    status = 503


class UnknownDevice(TsError):
    """设备号不存在。"""

    code = "unknown_device"
    status = 404


class UnknownParam(TsError):
    """点位编码不存在。"""

    code = "unknown_param"
    status = 404


class BadRange(TsError):
    """时间参数非法。"""

    code = "bad_time_range"
    status = 400


class BadArgument(TsError):
    """其它入参非法（window / fn / limit 等）。"""

    code = "bad_argument"
    status = 400


# ---------------------------------------------------------------------------
# 依赖懒加载
# ---------------------------------------------------------------------------
_MODS: Dict[str, Any] = {}


def _mods() -> Dict[str, Any]:
    """首次调用时把技能公共库拉进来。

    刻意**不在模块顶层 import**：``cc_db`` 会连带 import ``influxdb_client``，
    依赖缺失时不应该让整个 web 服务起不来 —— 只在真正查库时报 503。
    """
    if _MODS:
        return _MODS
    ensure_skill_path()
    try:
        import cc_db                                  # type: ignore
        import cc_dict                                # type: ignore
        import cc_env                                 # type: ignore
        import cc_stats                               # type: ignore
        import cc_prep                                # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(
            f"技能公共库不可用（{type(exc).__name__}: {exc}）；"
            "请确认 skills/_shared 与 influxdb-client 已就绪"
        ) from exc
    # cc_db 已把 cc-influxdb-skill/scripts 放进 sys.path
    try:
        from cc_influx_client import build_flux, query_records  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(
            f"Flux 客户端不可用（{type(exc).__name__}: {exc}）"
        ) from exc
    _MODS.update({
        "db": cc_db, "dict": cc_dict, "env": cc_env, "stats": cc_stats,
        "prep": cc_prep, "build_flux": build_flux, "query_records": query_records,
    })
    return _MODS


def _db():
    return _mods()["db"]


def _cd():
    return _mods()["dict"]


_SPEC_MOD: Dict[str, Any] = {}


def _spec():
    """规范限写层（``skills/_shared/cc_specs.py``）。

    与 :func:`_mods` 的关键差别：**这里失败不抛异常**。规范限只决定
    ``lsl/usl/target/has_spec`` 几个字段，读不出来时点位清单本身应当照常
    返回（表现为 ``has_spec=False``），不能因为一个配置文件把 503 扩散到
    整个 ``/api/ts/*`` 元信息接口。
    """
    if "mod" in _SPEC_MOD:
        return _SPEC_MOD["mod"]
    mod = None
    try:
        ensure_skill_path()
        import cc_specs                                # type: ignore

        mod = cc_specs
    except Exception as exc:  # noqa: BLE001
        logger.warning("规范限层不可用，点位清单将不含 conf 层限值 | %s", exc)
    _SPEC_MOD["mod"] = mod
    return mod


def _resolve_spec(device_id: str, param: Any) -> Optional[Dict[str, Any]]:
    """``cc_specs.resolve()`` 的安全包装（缺失/异常一律返回 ``None``）。"""
    mod = _spec()
    code = str(param or "").strip()
    if mod is None or not code:
        return None
    try:
        return mod.resolve(device_id, code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("规范限解析失败 | %s|%s | %s", device_id, code, exc)
        return None


def _limits_view(point: Dict[str, Any],
                 spec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把「只读字典层」与「conf 可写层」叠加成一份对外的限值视图。

    历史坑（务必保留这段注释）：改造前 ``list_points`` 只调
    ``cd.effective_limits(p)``，而字典里 78/78 点位的 ``lsl/usl/target``
    都是 ``null`` —— 于是**通过接口写好规范限，点位清单仍然显示「无规范限」**，
    覆盖率永远是 0%。叠加 ``spec_override`` 就是在补这个接缝。
    """
    cd = _cd()
    lim = cd.effective_limits(point, spec_override=spec)
    sp = spec or {}
    has_spec = bool(lim["has_spec"])
    if has_spec:
        lclass = sp.get("limit_class") or "engineering"
        lclass_label = sp.get("limit_class_label") or "工程规范限"
        spec_source = sp.get("source") or lim["source"]
        spec_source_label = sp.get("source_label")
    else:
        lclass, lclass_label = "none", "未配置"
        spec_source, spec_source_label = "missing", "未配置"
    return {
        "lsl": lim["lsl"],
        "usl": lim["usl"],
        "target": lim["target"],
        "limitSource": lim["source"],
        "has_spec": has_spec,
        "has_both_limits": bool(lim["has_both_limits"]),
        "has_target": bool(lim["has_target"]),
        "limit_class": lclass,
        "limit_class_label": lclass_label,
        "requires_review": bool(sp.get("requires_review")),
        "acceptance_allowed": bool(sp.get("acceptance_allowed")),
        "spec_source": spec_source,
        "spec_source_label": spec_source_label,
    }


def _point_limits(point: Dict[str, Any], device_id: str) -> Dict[str, Any]:
    return _limits_view(point, _resolve_spec(device_id, point.get("paramCode")))


def _st():
    return _mods()["stats"]


def _settings():
    return _mods()["env"].influx_settings()


def redact(text: Any) -> str:
    """异常/日志文本脱敏：把文本中出现的真实 InfluxDB token 替换为掩码。

    注意 ``cc_env.redact()`` 的语义是「**给一个 token 打码**」，不是「清洗一段
    文本」；直接拿它处理异常信息会把整条消息当成 token 打掉，因此这里取到当前
    配置里的 token 原文，只在命中时替换。
    """
    msg = str(text)
    try:
        token = (_settings().token or "").strip()
    except Exception:  # noqa: BLE001  —— 连配置都读不到时不必脱敏
        return msg
    if token and token in msg:
        msg = msg.replace(token, f"{'*' * 8}…{token[-4:]}")
    return msg


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
#: 单点位默认返回条数上限（per-series，见模块 docstring）
DEFAULT_LIMIT = 20_000
MAX_LIMIT = 200_000

#: 允许的聚合函数（与 cc_influx_client.build_flux 保持一致）
AGG_FNS = ("mean", "min", "max", "last", "first", "sum", "count", "median", "stddev", "spread")

#: 允许的窗口写法（Flux duration，拒绝 ``nope`` 这类会把整条查询跑成空结果的输入）
_WINDOW_RE = re.compile(r"^\d+(?:ns|us|µs|ms|s|m|h|d|w)$")

#: 允许的聚合窗口（便于前端下拉与文档）
AGG_WINDOWS = ("30s", "1m", "5m", "10m", "15m", "30m", "1h", "2h", "4h", "8h", "12h", "1d")

#: 设备清单对外暴露的字段
DEVICE_FIELDS = (
    "deviceId", "deviceName", "deviceKind", "deviceKindName", "vendor",
    "workstationCode", "lineCode", "workshop", "pointCount", "rowCount",
    "tsdbSeries", "note",
)

#: 点位清单对外暴露的字段
POINT_FIELDS = (
    "deviceId", "deviceName", "paramCode", "propertyName", "category",
    "physicalQuantity", "dataType", "valueMode", "semantics", "aggregation",
    "decimals", "unit", "unitCandidate", "unitSource",
    "lsl", "usl", "target", "limitSource",
    "meaning", "meaningSource", "meaningConfirmed",
    "dataQuality", "usableForStatistics", "needsLongerWindow", "stats",
)

_RUN_STATUS_LABEL = {
    "RUNNING": "运行中", "ALARM": "报警", "WAITING": "等待",
    "IDLE": "空闲", "UNKNOWN": "未知",
}

_RUN_STATUS_NOTE = (
    "equipment_status / equipment_alarm 两张 measurement 当前为 0 行，"
    "运行状态与告警码没有数据源，因此恒为 UNKNOWN；不根据 paramValue 猜测。"
)


# ---------------------------------------------------------------------------
# 元信息（纯离线，不连库）
# ---------------------------------------------------------------------------
def line_info() -> Dict[str, Any]:
    """产线主数据（``conf/device_line_config.json``）。"""
    try:
        info = _cd().line_info()
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"设备字典不可用：{redact(exc)}") from exc
    return info


def resolve_device(token: str) -> Dict[str, Any]:
    """设备号 / 中文名 / 工位号 / tsdbSeries 任一写法 → 设备主数据。

    抛 :class:`UnknownDevice` 而不是返回 ``None`` —— 路由层必须能区分
    「设备不存在」和「设备存在但没数据」。
    """
    raw = str(token or "").strip()
    if not raw:
        raise UnknownDevice("设备号不能为空")
    try:
        dev = _cd().resolve_device(raw)
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"设备字典不可用：{redact(exc)}") from exc
    if not dev:
        known = [d.get("deviceId") for d in _cd().all_devices()]
        raise UnknownDevice(f"未知设备：{raw}；可选：{known}")
    return dev


def list_devices(*, keyword: Optional[str] = None,
                 kind: Optional[str] = None,
                 fields: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """设备清单。来源是 ``dict/device_dictionary.json``（离线，含点位数/行数）。"""
    cd = _cd()
    try:
        devices = cd.all_devices()
        line = cd.line_info()
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"设备字典不可用：{redact(exc)}") from exc

    kw = (keyword or "").strip().lower()
    kinds = {k.strip().lower() for k in kind.split(",")} if kind else None

    picked: List[Dict[str, Any]] = []
    for d in devices:
        if kinds and str(d.get("deviceKind") or "").lower() not in kinds:
            continue
        if kw:
            hay = " ".join(str(d.get(k) or "") for k in
                           ("deviceId", "deviceName", "workstationCode",
                            "deviceKindName", "tsdbSeries")).lower()
            if kw not in hay:
                continue
        picked.append(d)

    cols = [f for f in (fields or DEVICE_FIELDS) if f in DEVICE_FIELDS]
    if not cols:
        raise BadArgument(f"fields 非法，可选：{list(DEVICE_FIELDS)}")

    rows = [{k: d.get(k) for k in cols} for d in picked]
    by_kind: Dict[str, int] = {}
    for d in picked:
        k = str(d.get("deviceKind") or "unknown")
        by_kind[k] = by_kind.get(k, 0) + 1
    return {
        "status": "ok",
        "count": len(rows),
        "devices": rows,
        "summary": {
            "by_kind": by_kind,
            "n_kinds": len(by_kind),
            "point_count": sum(int(d.get("pointCount") or 0) for d in picked),
            "row_count": sum(int(d.get("rowCount") or 0) for d in picked),
        },
        "line": line,
    }


def _live_point_stats(device_id: str) -> Dict[str, Dict[str, Any]]:
    """``{paramCode: {rows, firstMs, lastMs, first, last, min, max}}`` —— 现查库。

    Flux 由 ``cc_influx_client.point_bounds`` 拼（本模块不写 Flux），全部是
    Flux 侧聚合，不拉原始行，单设备约 0.15 s。
    """
    try:
        with _db().open_client() as cl:
            rows = _db().point_bounds(cl, [device_id])
    except TsError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"InfluxDB 查询失败（point_bounds）：{redact(exc)}") from exc
    return {str(r.get("paramCode")): r for r in rows}


def _live_stats_view(point: Dict[str, Any],
                     node: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """用库内实测覆盖字典剖面里**会过期**的字段。

    保留字典独有的东西（``mean`` / ``distinct`` / ``sampleValues`` /
    ``interval*`` 仍是那份 CSV 的剖面，前端也不拿它们画时间轴），只把
    条数、首末时间、取值界换成现查值，并打上 ``live=True`` 说明来源。
    """
    stats: Dict[str, Any] = dict(point.get("stats") or {})
    node = node or {}
    stats.update({
        "count": int(node.get("rows") or 0),
        "firstTsMs": node.get("firstMs"),
        "lastTsMs": node.get("lastMs"),
        "firstTsLocal": node.get("first"),
        "lastTsLocal": node.get("last"),
        "live": True,
    })
    if node.get("min") is not None:
        stats["min"] = node["min"]
    if node.get("max") is not None:
        stats["max"] = node["max"]
    return stats


def list_points(device: str, *, keyword: Optional[str] = None,
                usable_only: bool = False,
                with_guard: bool = True,
                live: bool = False) -> Dict[str, Any]:
    """设备下所有点位清单（含单位 / 规范限 / 守卫结论）。

    ``live=True`` 时用**库内实测**覆盖字典里的 ``stats``。

    为什么需要这个开关：字典的 ``stats`` 是 **灌库当时那份 CSV 的剖面**
    （本项目 = 2026-08-01 一天）。之后再倒灌历史数据，字典不会自己变，
    而前端把 ``stats.lastTsMs`` 当作时间轴末端、并把滑块的取值夹进
    ``[firstTsMs, lastTsMs]`` —— 于是库里明明有 10 天，页面却只能拉到
    第一天。本函数不去改写字典文件（那里还存着人工确认过的单位/含义），
    只在**响应里**把计数、首末时间、取值界换成现查的。
    """
    dev = resolve_device(device)
    cd = _cd()
    pts = cd.points_of_device(dev["deviceId"])
    if not pts:
        raise UnknownDevice(f"设备 {dev['deviceId']} 在点位字典中没有登记任何点位")

    live_map = _live_point_stats(dev["deviceId"]) if live else {}

    kw = (keyword or "").strip().lower()
    out: List[Dict[str, Any]] = []
    for p in pts:
        g = cd.guard(p) if with_guard else None
        if usable_only and g and g["skip"]:
            continue
        if kw:
            hay = " ".join(str(p.get(k) or "") for k in
                           ("paramCode", "propertyName", "meaning", "category",
                            "physicalQuantity")).lower()
            if kw not in hay:
                continue
        item = {k: p.get(k) for k in POINT_FIELDS}
        if live:
            item["stats"] = _live_stats_view(p, live_map.get(str(p.get("paramCode"))))
        un = cd.effective_unit(p)
        # 规范限必须走 conf 层叠加（见 :func:`_limits_view` 里的历史坑说明）
        item.update(_point_limits(p, dev["deviceId"]))
        item["unit_display"] = un["display"]
        if with_guard:
            item["guard"] = g
        out.append(item)

    by_code: Dict[str, int] = {}
    for p in out:
        c = p["guard"]["code"] if p.get("guard") else "unknown"
        by_code[c] = by_code.get(c, 0) + 1
    return {
        "status": "ok",
        "device_id": dev["deviceId"],
        "device_name": dev.get("deviceName"),
        "count": len(out),
        "points": out,
        "stats_source": "influx" if live else "dictionary",
        "summary": {
            "by_guard": by_code,
            "n_usable": sum(1 for p in out if not (p.get("guard") or {}).get("skip")),
            "n_with_spec": sum(1 for p in out if p.get("has_spec")),
            "rows": sum(int((p.get("stats") or {}).get("count") or 0) for p in out),
        },
    }


def point_meta(device: str, param: str) -> Dict[str, Any]:
    """单点位元信息；不存在抛 :class:`UnknownParam`。"""
    dev = resolve_device(device)
    code = str(param or "").strip().upper()
    cd = _cd()
    p = cd.get_point(dev["deviceId"], code)
    if p is None:
        codes = [x.get("paramCode") for x in cd.points_of_device(dev["deviceId"])]
        raise UnknownParam(
            f"设备 {dev['deviceId']} 下没有点位 {code}；可选：{codes}"
        )
    item = {k: p.get(k) for k in POINT_FIELDS}
    spec = _resolve_spec(dev["deviceId"], code)
    item.update(_limits_view(p, spec))
    item["guard"] = cd.guard(p)
    item["limits"] = cd.effective_limits(p, spec_override=spec)
    item["spec"] = spec
    item["unit"] = cd.effective_unit(p)
    item["meaning"] = cd.effective_meaning(p)
    return item


def device_point_codes(device: str, *, usable_only: bool = False
                       ) -> List[str]:
    """设备下的 paramCode 列表（默认全部，按编码排序）。"""
    cd = _cd()
    dev = resolve_device(device)
    codes: List[str] = []
    for p in cd.points_of_device(dev["deviceId"]):
        if usable_only and cd.guard(p)["skip"]:
            continue
        c = p.get("paramCode")
        if c:
            codes.append(str(c))
    return sorted(codes)


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------
def data_range() -> Dict[str, Any]:
    """库内真实数据首末时间（毫秒 + 本地文本 + 行数）。"""
    try:
        with _db().open_client() as cl:
            return _db().data_range(cl)
    except TsError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"InfluxDB 不可达：{redact(exc)}") from exc


def _end_of_day(text: Optional[str]) -> Optional[str]:
    """``YYYY-MM-DD`` 形式的 **stop** 补成当天 ``23:59:59``。

    纯日期传给底层会被解析成当天 ``00:00:00``，与同一天的 ``start`` 构成
    零宽区间，Flux 直接报 ``cannot query an empty range``（表现为 HTTP 500）。
    补成当日末秒既避开这个问题，也符合「查这一天」的直觉。
    只处理 stop：纯日期 start 解析成 00:00:00 本来就对。
    """
    if not text:
        return text
    txt = str(text).strip()
    if len(txt) == 10 and txt[4] == "-" and txt[7] == "-":
        return f"{txt} 23:59:59"
    return text


def resolve_range(start: Optional[str] = None,
                  stop: Optional[str] = None) -> Tuple[str, str]:
    """把可选时间参数解析成确定的 ``(start, stop)`` RFC3339。

    两者都不给时用**数据真实首末时间**（库里只有 2026-08-01 一天，
    ``-24h`` 之类的相对窗口一定返回空）。

    纯日期 ``stop`` 补到当日末秒；解析后 ``start >= stop`` 一律 ``BadRange``
    （客户端错误），**不允许**漏到 Flux 去变成 500。
    """
    try:
        with _db().open_client() as cl:
            s, e = _db().resolve_range(cl, start, _end_of_day(stop))
    except (ValueError, RuntimeError) as exc:
        raise BadRange(f"时间参数非法：{redact(exc)}") from exc
    except TsError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"InfluxDB 不可达：{redact(exc)}") from exc

    # 零宽/反向区间在 Flux 里会抛 ApiException（对外表现为 500），这里提前拦成 400
    sr, _ = _fmt_rfc(s)
    er, _ = _fmt_rfc(e)
    if sr and er and sr >= er:
        raise BadRange(
            f"时间窗非法：start={sr} 必须早于 stop={er}"
            "（纯日期形式的 stop 视为当天 23:59:59）"
        )
    return s, e


def _norm_range(start: Optional[str], stop: Optional[str]) -> Tuple[str, str]:
    s, e = resolve_range(start, stop)
    return s, e


_TZ8 = None


def _local(dt: "Any") -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _fmt_rfc(text: str) -> Tuple[str, str]:
    """把任意 RFC3339 写法统一成本地 ``+08:00`` 形式 + 可读文本。

    ``cc_db.resolve_range`` 在「省略时间参数」分支里回落到 13 位毫秒戳，
    ``to_rfc3339`` 会把它转成 **UTC ``Z``** 形式；而显式传参时又会保留
    ``+08:00``。两种写法等价但对外不一致，容易被调用方误读，这里统一。
    """
    global _TZ8
    from datetime import datetime as _dt
    from datetime import timedelta, timezone

    if _TZ8 is None:
        _TZ8 = timezone(timedelta(hours=8))
    txt = str(text or "").strip()
    if not txt or txt == "now()":
        return txt, txt
    try:
        iso = txt[:-1] + "+00:00" if txt.endswith("Z") else txt
        dt = _dt.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_TZ8)
        loc = dt.astimezone(_TZ8)
        return loc.strftime("%Y-%m-%dT%H:%M:%S+08:00"), loc.strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return txt, txt


def _range_fields(s: str, e: str) -> Dict[str, Any]:
    """统一的起止时间输出字段（RFC3339 + 可读文本）。"""
    sr, sl = _fmt_rfc(s)
    er, el = _fmt_rfc(e)
    return {"start": sr, "stop": er, "start_local": sl, "stop_local": el}


def _ms_text(ms: Optional[float]) -> Optional[str]:
    if ms is None:
        return None
    try:
        return _db().ms_to_text(int(ms))
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# 查询辅助
# ---------------------------------------------------------------------------
def _bucket_measurement(bucket: Optional[str], field: str) -> Tuple[str, str, str]:
    """取 ``(bucket, measurement, field)``；降采样桶自动换 measurement/field。"""
    st = _settings()
    b = bucket or st.bucket
    if b != st.bucket and field == "paramValue":
        return b, f"{st.measurement}_1m", "paramMean"
    return b, st.measurement, field


def _run(flux: str, label: str) -> List[Dict[str, Any]]:
    try:
        with _db().open_client() as cl:
            return _mods()["query_records"](cl, flux, label=label)
    except TsError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"InfluxDB 查询失败（{label}）：{redact(exc)}") from exc


def _records_from_pairs(pairs_by_series: Dict[Tuple[str, str], List[Tuple[int, float]]],
                        param_meta: Dict[str, Dict[str, Any]]
                        ) -> List[Dict[str, Any]]:
    """``{(deviceId, paramCode): [(ts_ms, val)]}`` → 扁平记录列表（按时间去重排序）。"""
    rows: List[Dict[str, Any]] = []
    for (dev, par), pairs in pairs_by_series.items():
        meta = param_meta.get(par) or {}
        for ts, val in pairs:
            rows.append({
                "_time": _ms_text(ts),
                "_ts_ms": int(ts),
                "_value": val,
                "_field": par,          # 兼容旧契约：点位轴也放在 _field
                "paramValue": val,
                "paramCode": par,
                "paramName": meta.get("propertyName"),
                "deviceId": dev,
                "dataType": meta.get("dataType"),
                "unit": (meta.get("unit") or None),
            })
    rows.sort(key=lambda r: (r["_ts_ms"], r["deviceId"], r["paramCode"]))
    return rows


def _meta_map(device_id: str) -> Dict[str, Dict[str, Any]]:
    try:
        return {str(p.get("paramCode")): p
                for p in _cd().points_of_device(device_id)}
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------------------
# 原始取数
# ---------------------------------------------------------------------------
def data(device: str, params: Optional[Sequence[str]] = None,
         start: Optional[str] = None, stop: Optional[str] = None,
         *, limit: int = DEFAULT_LIMIT, bucket: Optional[str] = None
         ) -> Dict[str, Any]:
    """按时间范围取原始读数。

    ``params`` 省略时取该设备**全部**点位。``limit`` 是每个点位的条数上限。

    返回 ``{device_id, device_name, start, stop, count, records, per_series,
    capped, truncated_params}``。
    """
    dev = resolve_device(device)
    did = dev["deviceId"]
    lim = int(limit or DEFAULT_LIMIT)
    if lim < 1 or lim > MAX_LIMIT:
        raise BadArgument(f"limit 应在 1..{MAX_LIMIT} 之间")

    wanted = [str(p).strip().upper() for p in (params or []) if str(p).strip()]
    meta = _meta_map(did)
    if wanted:
        unknown = [p for p in wanted if meta and p not in meta]
        if unknown:
            raise UnknownParam(
                f"设备 {did} 下没有点位 {unknown}；可选：{sorted(meta)}"
            )
    else:
        wanted = sorted(meta)

    s, e = _norm_range(start, stop)
    b, m, f = _bucket_measurement(bucket, "paramValue")
    flux = _mods()["build_flux"](
        bucket=b, measurement=m, start=s, stop=e,
        devices=[did], params=wanted or None, field=f, limit=lim,
    )
    raw = _run(flux, "ts.data")

    series: Dict[Tuple[str, str], List[Tuple[int, float]]] = {}
    for r in raw:
        par = r.get("paramCode")
        ts, val = r.get("_ts_ms"), r.get("_value")
        if par is None or ts is None:
            continue
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        series.setdefault((str(r.get("deviceId") or did), str(par)), []).append(
            (int(ts), float(val)))

    per_series = {par: len(pairs) for (_, par), pairs in series.items()}
    records = _records_from_pairs(series, meta)
    capped = [p for p, n in per_series.items() if n >= lim]
    missing = [p for p in wanted if p not in per_series]
    return {
        "status": "ok",
        "device_id": did,
        "device_name": dev.get("deviceName"),
        **_range_fields(s, e),
        "limit": lim,
        "limit_scope": "per_param",
        "count": len(records),
        "records": records,
        "per_series": per_series,
        "capped": bool(capped),
        "truncated_params": capped,
        "empty_params": missing,
        "field_summary": _field_summary(records),
        "n_params": len(per_series),
    }


def _field_summary(records: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按点位聚合 count/min/max/mean（与旧契约的 ``field_summary`` 同形）。"""
    acc: Dict[str, Dict[str, Any]] = {}
    for r in records:
        par, v = r.get("paramCode"), r.get("_value")
        if par is None or not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        s = acc.setdefault(par, {"count": 0, "min": None, "max": None,
                                 "sum": 0.0, "mean": None})
        s["count"] += 1
        s["sum"] += v
        s["min"] = v if s["min"] is None else min(s["min"], v)
        s["max"] = v if s["max"] is None else max(s["max"], v)
    for s in acc.values():
        if s["count"]:
            s["mean"] = round(s["sum"] / s["count"], 6)
        s["sum"] = round(s["sum"], 6)
        s["min"] = round(s["min"], 6) if isinstance(s["min"], (int, float)) else s["min"]
        s["max"] = round(s["max"], 6) if isinstance(s["max"], (int, float)) else s["max"]
    return acc


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------
def aggregate(device: str, *, start: Optional[str] = None,
              stop: Optional[str] = None, window: str = "5m",
              fn: str = "mean", params: Optional[Sequence[str]] = None,
              bucket: Optional[str] = None) -> Dict[str, Any]:
    """按窗口聚合（``aggregateWindow``）。

    先整体查一次；若因某个点位不可聚合（字符串/布尔）失败，
    自动降级为**逐点位重试**，只丢掉真正失败的序列 —— 不能让一个坏点位
    拖垮整台设备的聚合结果。
    """
    dev = resolve_device(device)
    did = dev["deviceId"]
    if fn not in AGG_FNS:
        raise BadArgument(f"不支持的聚合函数：{fn}，可选：{list(AGG_FNS)}")
    win = str(window or "").strip()
    if not win:
        raise BadArgument("window 不能为空（例：1m / 5m / 1h）")
    if not _WINDOW_RE.match(win):
        raise BadArgument(
            f"window 写法非法：{win}；需为 Flux duration，如 "
            f"{' / '.join(AGG_WINDOWS[:5])}，允许单位 ns|us|ms|s|m|h|d|w"
        )
    window = win

    meta = _meta_map(did)
    wanted = [str(p).strip().upper() for p in (params or []) if str(p).strip()] \
        or sorted(meta)
    s, e = _norm_range(start, stop)
    b, m, f = _bucket_measurement(bucket, "paramValue")

    bf = _mods()["build_flux"]

    def _q(codes: Optional[Sequence[str]]) -> List[Dict[str, Any]]:
        flux = bf(bucket=b, measurement=m, start=s, stop=e, devices=[did],
                  params=codes or None, field=f, agg=fn, window=window,
                  create_empty=False)
        return _run(flux, "ts.aggregate")

    degraded: List[str] = []
    fell_back = False
    try:
        raw = _q(wanted)
    except TsUnavailable:
        raw = []
        fell_back = True
        for code in wanted:
            try:
                raw.extend(_q([code]))
            except TsUnavailable:
                degraded.append(code)

    series: Dict[Tuple[str, str], List[Tuple[int, float]]] = {}
    for r in raw:
        par, ts, val = r.get("paramCode"), r.get("_ts_ms"), r.get("_value")
        if par is None or ts is None:
            continue
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        series.setdefault((did, str(par)), []).append((int(ts), float(val)))

    records = _records_from_pairs(series, meta)
    return {
        "status": "ok",
        "device_id": did,
        "device_name": dev.get("deviceName"),
        **_range_fields(s, e),
        "window": window,
        "fn": fn,
        "count": len(records),
        "records": records,
        "per_series": {par: len(v) for (_, par), v in series.items()},
        "fallback_per_series": fell_back,
        "degraded_params": degraded,
        "empty_params": [p for p in wanted if p not in
                         {par for (_, par) in series}],
    }


# ---------------------------------------------------------------------------
# 最新值
# ---------------------------------------------------------------------------
def latest(device: str, *, start: Optional[str] = None,
           stop: Optional[str] = None,
           params: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """每个点位的最后一次读数（``last()``），并给出运行状态的诚实结论。

    ``run_status`` / ``alarm_code`` 恒为 ``UNKNOWN`` / ``None``：
    ``equipment_status`` / ``equipment_alarm`` 两张表是空的，没有数据源，
    不能拿 ``PW_T_CYC > 0`` 之类的间接信号去猜。
    """
    dev = resolve_device(device)
    did = dev["deviceId"]
    meta = _meta_map(did)
    wanted = [str(p).strip().upper() for p in (params or []) if str(p).strip()] \
        or sorted(meta)

    s, e = _norm_range(start, stop)
    st = _settings()
    flux = _mods()["build_flux"](
        bucket=st.bucket, measurement=st.measurement, start=s, stop=e,
        devices=[did], params=wanted or None, field="paramValue", agg="last",
    )
    raw = _run(flux, "ts.latest")

    latest_values: Dict[str, Any] = {}
    latest_ms: Optional[int] = None
    records: List[Dict[str, Any]] = []
    for r in raw:
        par, v, ts = r.get("paramCode"), r.get("_value"), r.get("_ts_ms")
        if par is None:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            latest_values[str(par)] = v
        if ts is not None and (latest_ms is None or int(ts) > latest_ms):
            latest_ms = int(ts)
        m = meta.get(str(par)) or {}
        records.append({
            "_time": r.get("_time"),
            "_ts_ms": ts,
            "_value": v,
            "_field": str(par),
            "paramCode": str(par),
            "paramName": m.get("propertyName"),
            "deviceId": did,
            "dataType": m.get("dataType"),
        })
    records.sort(key=lambda x: str(x["paramCode"]))
    return {
        "status": "ok",
        "device_id": did,
        "device_name": dev.get("deviceName"),
        **_range_fields(s, e),
        "count": len(records),
        "records": records,
        "latest_values": latest_values,
        "latest_time": _ms_text(latest_ms),
        "latest_ms": latest_ms,
        "n_params": len(latest_values),
        "run_status": "UNKNOWN",
        "run_status_label": _RUN_STATUS_LABEL["UNKNOWN"],
        "alarm_code": None,
        "note": _RUN_STATUS_NOTE,
    }


# ---------------------------------------------------------------------------
# 描述统计
# ---------------------------------------------------------------------------
def stats(device: str, *, start: Optional[str] = None,
          stop: Optional[str] = None,
          params: Optional[Sequence[str]] = None,
          include_guard: bool = True) -> Dict[str, Any]:
    """描述统计（count/min/max/mean/std/cv/p50/p95/distinct）。

    口径全部来自 ``cc_stats``；同时给出字典守卫结论，
    让调用方能区分「没有波动」和「数据本身无效」。
    """
    dev = resolve_device(device)
    did = dev["deviceId"]
    cd, st = _cd(), _st()
    meta = _meta_map(did)
    wanted = [str(p).strip().upper() for p in (params or []) if str(p).strip()] \
        or sorted(meta)
    if params:
        unknown = [p for p in wanted if meta and p not in meta]
        if unknown:
            raise UnknownParam(
                f"设备 {did} 下没有点位 {unknown}；可选：{sorted(meta)}")

    s, e = _norm_range(start, stop)
    b, m, f = _bucket_measurement(None, "paramValue")
    flux = _mods()["build_flux"](
        bucket=b, measurement=m, start=s, stop=e,
        devices=[did], params=wanted or None, field=f,
    )
    raw = _run(flux, "ts.stats")

    series: Dict[str, List[Tuple[int, float]]] = {}
    for r in raw:
        par, ts, val = r.get("paramCode"), r.get("_ts_ms"), r.get("_value")
        if par is None or ts is None:
            continue
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        series.setdefault(str(par), []).append((int(ts), float(val)))

    out: Dict[str, Any] = {}
    for par in wanted:
        pairs = series.get(par) or []
        vals = [v for _, v in pairs]
        sm = st.summary(vals) if vals else {}
        item: Dict[str, Any] = {
            "paramCode": par,
            "paramName": (meta.get(par) or {}).get("propertyName"),
            "unit": (meta.get(par) or {}).get("unit"),
            "dataType": (meta.get(par) or {}).get("dataType"),
            "count": len(vals),
            "min": sm.get("min"),
            "max": sm.get("max"),
            "mean": sm.get("mean"),
            "std": sm.get("std"),
            "cv": sm.get("cv"),
            "p50": sm.get("p50"),
            "p95": sm.get("p95"),
            "first_ms": pairs[0][0] if pairs else None,
            "last_ms": pairs[-1][0] if pairs else None,
        }
        item["first_time"] = _ms_text(item["first_ms"])
        item["last_time"] = _ms_text(item["last_ms"])
        if include_guard:
            p = cd.get_point(did, par)
            item["guard"] = cd.guard(p) if p else {"skip": True, "code": "unknown_point",
                                                  "reason": "点位字典中不存在", "hint": ""}
        out[par] = item

    return {
        "status": "ok",
        "device_id": did,
        "device_name": dev.get("deviceName"),
        **_range_fields(s, e),
        "count": len([p for p in wanted if p in series]),
        "stats": out,
        "empty_params": [p for p in wanted if p not in series],
        "note": (
            "统计基于**原始读数**（含停机累计长读数、冻结前缀、重复上报）。"
            "循环时间点位（如 PW_T_CYC）的 max 会被停机累计值抬高；"
            "做过程分析请改用 profile=spc 的 /samples 或 /api/quality/* 接口。"
        ),
    }


# ---------------------------------------------------------------------------
# 整线总览
# ---------------------------------------------------------------------------
def line_overview(*, start: Optional[str] = None, stop: Optional[str] = None,
                  live: bool = False) -> Dict[str, Any]:
    """整线设备总览。

    默认**离线**（读字典里的 pointCount / rowCount），秒级返回；
    ``live=True`` 时额外查一次库内真实行数（较慢，供数据核对用）。
    """
    cd = _cd()
    try:
        devices = cd.all_devices()
        line = cd.line_info()
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"设备字典不可用：{redact(exc)}") from exc

    live_counts: Dict[str, int] = {}
    range_info: Optional[Dict[str, Any]] = None
    if live:
        try:
            matrix = _db().device_point_matrix()
            for d, pars in matrix.items():
                live_counts[d] = sum(int(v or 0) for v in pars.values())
        except Exception as exc:  # noqa: BLE001
            logger.warning("line_overview live 行数探测失败：%s", redact(exc))

    out_devices: List[Dict[str, Any]] = []
    for d in devices:
        did = d.get("deviceId")
        guards: Dict[str, int] = {}
        for p in cd.points_of_device(did):
            code = cd.guard(p)["code"]
            guards[code] = guards.get(code, 0) + 1
        item = {k: d.get(k) for k in DEVICE_FIELDS}
        item["by_guard"] = guards
        if live:
            item["live_rows"] = live_counts.get(did, 0)
        out_devices.append(item)

    if live:
        try:
            range_info = data_range()
        except TsError as exc:
            range_info = {"error": exc.code}

    return {
        "status": "ok",
        "line": line,
        "device_count": len(out_devices),
        "devices": out_devices,
        "totals": {
            "points": sum(int(d.get("pointCount") or 0) for d in devices),
            "rows_dict": sum(int(d.get("rowCount") or 0) for d in devices),
            "rows_live": sum(live_counts.values()) if live else None,
        },
        "data_range": range_info,
        "start": start,
        "stop": stop,
    }


# ---------------------------------------------------------------------------
# 删除/对账辅助
# ---------------------------------------------------------------------------
def count_rows(device: str, params: Optional[Sequence[str]] = None,
               start: Optional[str] = None, stop: Optional[str] = None) -> int:
    """统计行数（按 ``paramValue`` field 过滤，排除旁路 field）。"""
    dev = resolve_device(device)
    b, m, f = _bucket_measurement(None, "paramValue")
    try:
        return int(_db().count_rows(start, stop, devices=[dev["deviceId"]],
                                    params=list(params or []) or None,
                                    field=f, bucket=b, measurement=m))
    except (ValueError, RuntimeError) as exc:
        raise BadRange(f"时间参数非法：{redact(exc)}") from exc
    except Exception as exc:  # noqa: BLE001
        raise TsUnavailable(f"InfluxDB 不可达：{redact(exc)}") from exc
