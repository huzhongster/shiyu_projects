# -*- coding: utf-8 -*-
"""services.ts —— 时序数据底座（InfluxDB 三源只读浏览）。

## 为什么单独一个模块

``services.series`` 只服务 ``tightening_result``（拧紧点位曲线，带 OK/NOK 判定），
``services.spc`` 只服务 SPC 口径（控制限 / Cpk）。两者都**写死了 measurement 与
``point_id`` 这个 tag**。数据底座要回答的问题不同：

    库里到底有哪些时序数据？每个点位/参数有多少读数、跨度多长、能不能拿来算能力？

三个 measurement 的键完全不同（见 ``poc_demo_data/docs/influxdb_design.md``）：

=============== =================================== ============ ===========
measurement     点位键（tag）                        系列数        读数
=============== =================================== ============ ===========
tightening_result ``point_id``                        56          230,048
mes_tool_metric   ``equipment`` + ``param_code``      76        1,194,796
mes_env_metric    ``equipment`` + ``param_code``       4           73,232
=============== =================================== ============ ===========

所以这里用一张 ``SOURCES`` 注册表把差异收进数据，用同一套代码路径出包。

## 为什么不用 ``reduce()`` 算每系列统计（实测 9.3 s → 0.5 s）

第一版按"一次扫描算完"的思路写了 ``reduce(identity: {...})``，实测 **9.3 s**
（119 万点，冷热都一样），页面首屏无法接受。InfluxDB 2.1 对
``count/min/max/mean/stddev/first/last`` 这些**简单聚合**能走 TSM 块元数据，
实测单条 **0.02–0.18 s**。于是改为 7 条廉价聚合查询在 Python 里合并：

=================== ======== =======
查询                 耗时      作用
=================== ======== =======
``count()``          0.18 s   每系列读数
``min()``/``max()``  0.02 s   极值 + 恒定值判定
``mean()``           0.04 s   均值
``stddev()``         0.06 s   样本标准差（与 ``jac_stats.describe`` 同口径）
``first()``/``last()`` 0.04 s 时间跨度（``keep+duplicate`` 让 ``_time`` 可聚合）
=================== ======== =======

常数条查询 = 与系列数无关，全源一次 ≈ 0.5 s，再挂 300 s TTL 缓存。

InfluxDB 2.1.1 的 ``reduce`` 还有个坑：``fn`` 的第二个形参**必须**叫
``accumulator``，写成 ``(r, a)`` 会直接 400 ``found unexpected argument a``。

## 口径（页面脚注直接引用 ``notes``）

* **网格统计恒为全量**（``range(start: 0)``）—— 网格回答"库里有什么"，
  时间窗过滤是曲线页（``/ts/samples``）的事。
* ``stddev`` 用**样本**标准差（n-1），与 ``skills._shared.jac_stats.describe()``
  的 ``sigma_overall`` 一致；能力指数要用组内 sigma 请走 ``/spc/*``。
* ``intervalMs`` 是 **首末跨度 /（读数-1）**，即"平均采样间隔"，
  **不是中位数** —— 拧紧是事件驱动的，间隔本就不齐。
* 时间输出：``*Ts`` 字段是**毫秒时间戳**（前端 ECharts 要），
  ``*At`` 字段是本地 ``YYYY-MM-DD HH:mm:ss``（人读）。
* ``guard`` 判定**只在服务端算**，前端不重算 —— 否则前后端两套口径。
"""
from __future__ import annotations

import functools
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Sequence

from core.api_errors import ApiError, bad_param, store_unavailable
from core.cache import ttl_cache
from routes.api_v1.envelope import (
    as_float,
    fmt_time,
    nn,
    parse_time,
    resolve_window,
    round_or_none,
)

from services import points as points_service

log = logging.getLogger(__name__)

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_env, jac_stats, jac_ts
except ImportError:  # pragma: no cover
    import jac_env  # type: ignore[no-redef]
    import jac_stats  # type: ignore[no-redef]
    import jac_ts  # type: ignore[no-redef]

__all__ = [
    "BUCKET",
    "SOURCES",
    "GUARD_LABELS",
    "MIN_SAMPLES",
    "LAG_TOLERANCE_MS",
    "SOURCE_STATS_TTL",
    "guard_of",
    "point_rows",
    "points",
    "require_source",
    "samples",
    "source_keys",
    "sources",
    "window_stats",
]

BUCKET = jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts")

#: 数据底座缓存时长（秒）。全源聚合 ≈ 0.5 s，但滑块拖动会连打，
#: 300 s 与 ``services.datahub._influx_counts`` 的 15 min 折中。
SOURCE_STATS_TTL = 300

#: 少于这么多样本不给算能力（Cpk 在 n<30 时置信区间宽到没有意义）
MIN_SAMPLES = 30

#: 读数滞后容忍：某系列末次读数比**同源最新读数**早超过 7 天，判 ``lagging``。
#: 注意基准是"同源最新读数"而不是 ``now()`` —— 数据集是历史切片
#: （2026-08-13 ~ 2026-11-12），拿 ``now()`` 比会把 56 个点全判成滞后。
LAG_TOLERANCE_MS = 7 * 86400 * 1000

#: ``/ts/samples`` 单次返回读数上限
MAX_POINTS = 20000
DEFAULT_MAX_POINTS = 2000


# ============================================================
# 数据源注册表
# ============================================================
@dataclass(frozen=True)
class Source:
    """一个时序数据源（= 一个 measurement）的描述。

    Attributes:
        key: 逻辑名（``/ts/*`` 的 ``source`` 参数首选值）。
        measurement: Influx measurement 名。
        label: 中文名（页面标题）。
        value_field: 数值 field。
        status_field: 状态 field（``tightening_result`` 是 ``ok``，
            ``mes_tool_metric`` 是 ``status``，环境参数没有）。
        keys: 唯一确定一条曲线的 tag 组合（分组键）。
        kind: ``point``（按 ``point_id``）/ ``equipment``（按设备+参数）。
        unit: 缺省单位（``measurement`` 级；参数级单位见 ``PARAM_UNITS``）。
        group_by: 网格分节维度说明。
    """

    key: str
    measurement: str
    label: str
    value_field: str
    status_field: str | None
    keys: tuple[str, ...]
    kind: str
    unit: str
    group_by: str


SOURCES: dict[str, Source] = {
    "tightening": Source(
        key="tightening",
        measurement="tightening_result",
        label="拧紧结果",
        value_field="final_torque",
        status_field="ok",
        keys=("point_id",),
        kind="point",
        unit="N·m",
        group_by="door",
    ),
    "tool": Source(
        key="tool",
        measurement="mes_tool_metric",
        label="设备过程参数",
        value_field="value",
        status_field="status",
        keys=("equipment", "param_code"),
        kind="equipment",
        unit="",
        group_by="line",
    ),
    "env": Source(
        key="env",
        measurement="mes_env_metric",
        label="环境参数",
        value_field="value",
        status_field=None,
        keys=("equipment", "param_code"),
        kind="equipment",
        unit="",
        group_by="equipment",
    ),
}

#: ``param_code`` → 单位。Influx 里**没有 unit tag**（实测 row keys 只有
#: line/station/equipment/param_code/param_name），所以单位只能在这里映射。
#: 数值取自 ``poc_demo_data/docs/influxdb_design.md`` 的参数字典。
PARAM_UNITS: dict[str, str] = {
    "P-CUR": "A",       # 电机电流
    "P-CURW": "kA",     # 焊接电流
    "P-CYC": "cyc",     # 焊接周波
    "P-FLOW": "mL/min",  # 涂料流量
    "P-FORC": "kN",     # 电极压力
    "P-HUM": "%RH",     # 烘箱湿度
    "P-HMT": "%RH",     # 环境湿度
    "P-HV": "kV",       # 静电电压
    "P-SPD": "rpm",     # 主轴转速
    "P-TMP": "℃",       # 轴端温度 / 烘箱温度（同名不同线，取 param_name 区分）
    "P-TMT": "℃",       # 环境温度
}

#: ``guard`` 结论的中文标签。
#: ``skip=True`` = **这条曲线本身不可用**（无读数 / 恒定值 / 全 NOK / 样本不足），
#: 网格上打灰底；``capable=False`` = 数据能用但**不能算能力指数**（没规格限）。
#: 两者必须分开：设备参数「无规格限」但曲线完全值得看，
#: 若把它也归进 ``skip``，「仅可统计」开关会把整个设备页签刷成空白。
GUARD_LABELS: dict[str, str] = {
    "ok": "可统计",
    "empty": "无读数",
    "constant": "恒定值",
    "all_nok": "全部不合格",
    "sparse": "样本不足",
    "no_limits": "无规格限",
    "lagging": "读数滞后",
}

#: 判为「曲线本身不可用」的 code
_SKIP_CODES = frozenset({"empty", "constant", "all_nok", "sparse"})

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# ============================================================
# 小工具
# ============================================================
def source_keys() -> list[str]:
    """全部数据源逻辑名（有序）。"""
    return list(SOURCES)


def require_source(key: Any) -> Source:
    """按逻辑名或 measurement 名解析数据源，未知则抛 ``BAD_PARAM``。"""
    if isinstance(key, Source):
        return key
    text = (nn(key) or "").strip()
    if not text:
        return SOURCES["tightening"]
    if text in SOURCES:
        return SOURCES[text]
    for src in SOURCES.values():
        if src.measurement == text:
            return src
    raise bad_param(
        f"未知数据源 {text}",
        hint="可选值：" + " / ".join(f"{k}（{SOURCES[k].measurement}）" for k in SOURCES),
    )


def _to_ms(value: Any) -> int | None:
    """``datetime`` / ``"YYYY-MM-DD HH:mm:ss"`` → epoch 毫秒（**整数运算**）。

    Note:
        不用 ``int(ts.timestamp() * 1000)``：``timestamp()`` 是浮点秒，
        乘以 1000 后 `int()` 向下取整会掉 1 ms（`1785513601.001 * 1000`
        → `1785513601000.9997` → `...000`）。

        字符串分支是为了 ``series.pair_value_status``：它返回的是已格式化的
        **本地**时间字符串（SPC 曲线直接给人看），这里要转回毫秒给 ECharts。

        naive 时间按**本地时区**解释 —— 本项目 ``envelope.fmt_time`` / ``parse_time``
        全程用 naive 本地时间，按 UTC 解释会把时间戳整体错 8 小时
        （实测 ``_to_ms(fmt_time(ms))`` 得到 ``ms + 8h``）。
    """
    if value is None:
        return None
    if isinstance(value, str):
        parsed = parse_time(value)
        return _to_ms(parsed) if parsed is not None else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        f = float(value)
        return int(f * 1000) if f < 1e11 else int(f)
    if not isinstance(value, datetime):
        return None
    dt = value if value.tzinfo else value.astimezone()
    delta = dt.astimezone(timezone.utc) - _EPOCH
    return delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000


def _safe_tag(value: Any, name: str) -> str:
    """Flux 字面量转义：tag 值来自 query 参数，含引号会拼出畸形查询。"""
    text = (nn(value) or "").strip()
    if not text:
        return ""
    if '"' in text or "\\" in text or "\n" in text or "\r" in text:
        raise bad_param(f"{name} 含非法字符", hint='tag 值不能包含双引号、反斜杠或换行')
    return text


def _unit_of(src: Source, param: Any) -> str:
    """参数级单位优先，退回 ``measurement`` 级单位。"""
    code = (nn(param) or "").strip()
    return PARAM_UNITS.get(code) or src.unit or ""


def _series_key(src: Source, row: dict) -> str:
    return "|".join(str(nn(row.get(k)) or "") for k in src.keys)


def _point_key(src: Source, entity: str, param: str) -> str:
    return entity if src.kind == "point" else f"{entity}|{param}"


def _key_conds(src: Source, entity: str | None = None, param: str | None = None) -> list[str]:
    conds: list[str] = []
    if src.kind == "point":
        ent = _safe_tag(entity, "point_id")
        if ent:
            conds.append(f'r.point_id == "{ent}"')
    else:
        ent = _safe_tag(entity, "equipment")
        prm = _safe_tag(param, "param_code")
        if ent:
            conds.append(f'r.equipment == "{ent}"')
        if prm:
            conds.append(f'r.param_code == "{prm}"')
    return conds


def _group_clause(src: Source) -> str:
    return "  |> group(columns: [" + ", ".join(f'"{k}"' for k in src.keys) + "])"


def _base_lines(src: Source, window: str, *, field: str | None, entity: str | None = None,
                param: str | None = None, extra: Sequence[str] = ()) -> list[str]:
    """``from → range → filter`` 公共前缀。"""
    cond = [f'r._measurement == "{src.measurement}"']
    if field:
        cond.append(f'r._field == "{field}"')
    cond.extend(_key_conds(src, entity, param))
    cond.extend(extra)
    return [
        f'from(bucket: "{BUCKET}")',
        f"  |> {window}",
        "  |> filter(fn: (r) => " + " and ".join(cond) + ")",
    ]


def _agg_query(src: Source, fn: str, window: str, *, entity: str | None = None,
               param: str | None = None) -> str:
    lines = _base_lines(src, window, field=src.value_field, entity=entity, param=param)
    lines.append(_group_clause(src))
    lines.append(f"  |> {fn}()")
    return "\n".join(lines)


def _span_query(src: Source, fn: str, window: str, *, entity: str | None = None,
                param: str | None = None) -> str:
    """``first`` / ``last`` 取时间：``min()/max()`` 不能聚合 ``_time``，
    必须先 ``keep`` + ``duplicate`` 把时间复制成 ``_value``。"""
    lines = _base_lines(src, window, field=src.value_field, entity=entity, param=param)
    lines.append(_group_clause(src))
    lines.append("  |> keep(columns: [" + ", ".join(['"_time"', *(f'"{k}"' for k in src.keys)]) + "])")
    lines.append('  |> duplicate(column: "_time", as: "_value")')
    lines.append(f"  |> {fn}()")
    return "\n".join(lines)


def _status_query(src: Source, fn: str, window: str, *, entity: str | None = None,
                  param: str | None = None) -> str:
    lines = _base_lines(src, window, field=src.status_field, entity=entity, param=param)
    lines.append(_group_clause(src))
    lines.append(f"  |> {fn}()")
    return "\n".join(lines)


ZERO_WINDOW = "range(start: 0)"


# ============================================================
# 纯函数：窗口统计 / guard
# ============================================================
def window_stats(values: Sequence[Any]) -> dict[str, Any]:
    """一组读数的描述统计（**样本**标准差口径，与 ``jac_stats.describe`` 一致）。

    Returns:
        ``{n, min, max, mean, sd, p50, cv, range}``；空样本全 ``None``。

    Note:
        直接用 ``jac_stats.describe``：``median`` 即 P50（线性插值），
        ``sigma_overall`` 即样本标准差，``cv`` 是**百分比**（``σ/|μ|*100``）。
        曲线页 KPI 用它，与降采样路径的 Flux ``stddev()`` 口径一致
        —— 两条路径给出的 ``sd`` 可以互相比对。
    """
    desc = jac_stats.describe([float(v) for v in values if v is not None])
    mn, mx = desc.get("min"), desc.get("max")
    return {
        "n": desc.get("n") or 0,
        "min": mn,
        "max": mx,
        "mean": desc.get("mean"),
        "sd": desc.get("sigma_overall"),
        "p50": desc.get("median"),
        "cv": desc.get("cv"),
        "range": (
            round(mx - mn, 4)
            if (mn is not None and mx is not None)
            else desc.get("range")
        ),
    }


def guard_of(
    stats: dict[str, Any] | None,
    spec: dict[str, Any] | None = None,
    *,
    ref_last_ms: int | None = None,
    min_samples: int = MIN_SAMPLES,
    lag_ms: int = LAG_TOLERANCE_MS,
) -> dict[str, Any]:
    """可统计性判定（**纯函数**，前端不再重算）。

    判定顺序有意如此：**数据本身的问题优先于"缺规格限"**，
    否则设备参数永远只会显示 "无规格限"，把"恒定值/样本不足"这些
    真问题盖掉。

    Returns:
        ``{skip, capable, code, label, reason}``

    Note:
        ``skip`` 与 ``capable`` 是**两件事**：

        * ``skip=True`` —— 曲线本身不可用（无读数 / 恒定值 / 全 NOK / 样本不足）；
        * ``capable=False`` —— 数据可用，但没规格限，不能算 Cpk/Ppk。

        恒定值和全 NOK 的曲线照样要画出来给人看 —— 这正是数据底座的价值，
        所以 ``skip`` 只用来在网格上标「这条曲线现在不值得点开」，
        不是删掉它。
    """
    s = stats or {}
    n = int(s.get("n") or 0)
    lsl = (spec or {}).get("lsl")
    usl = (spec or {}).get("usl")
    has_limits = lsl is not None and usl is not None and bool((spec or {}).get("limitsValid", True))

    def make(code: str, reason: str, *, capable: bool | None = None) -> dict[str, Any]:
        return {
            "skip": code in _SKIP_CODES,
            "capable": (has_limits and code in ("ok", "lagging")) if capable is None else capable,
            "code": code,
            "label": GUARD_LABELS.get(code, code),
            "reason": reason,
        }

    if n <= 0:
        return make("empty", "库里没有读数")

    mn, mx = s.get("min"), s.get("max")
    if mn is not None and mx is not None and float(mn) == float(mx):
        return make("constant", f"全部读数恒为 {mn}，曲线呈水平直线属数据特性")

    nok = int(s.get("nok") or 0)
    n_status = int(s.get("nStatus") or 0)
    if n_status and nok >= n_status:
        return make("all_nok", f"{n_status} 条读数全部判定为不合格")

    if n < int(min_samples):
        return make("sparse", f"样本量 {n} < {min_samples}，能力指数不可靠")

    if not has_limits:
        return make(
            "no_limits",
            "该参数没有规格上下限，不能进入能力计算（曲线与描述统计均可用）",
        )

    last_ms = s.get("lastTsMs")
    if ref_last_ms and last_ms and (int(ref_last_ms) - int(last_ms)) > int(lag_ms):
        days = round((int(ref_last_ms) - int(last_ms)) / 86400000.0, 1)
        return make("lagging", f"末次读数比同源最新读数早 {days} 天，可能已停采")

    return make("ok", f"{n} 条读数，规格限齐备")


# ============================================================
# 数据源规模
# ============================================================
def _source_totals(src: Source) -> dict[str, Any]:
    """单源规模：系列数 / 读数 / 时间跨度 / 采样间隔。失败不抛，返回不可用。"""
    out: dict[str, Any] = {
        "source": src.key,
        "measurement": src.measurement,
        "label": src.label,
        "kind": src.kind,
        "keys": list(src.keys),
        "groupBy": src.group_by,
        "available": False,
        "reason": None,
        "pointCount": 0,
        "rowCount": 0,
        "firstTsMs": None,
        "lastTsMs": None,
        "firstAt": None,
        "lastAt": None,
        "spanDays": None,
        "intervalMs": None,
    }
    try:
        counts = jac_ts.query(_agg_query(src, "count", ZERO_WINDOW))
        out["pointCount"] = len(counts)
        out["rowCount"] = sum(int(as_float(r.get("_value")) or 0) for r in counts)

        first_rows = jac_ts.query(_span_query(src, "first", ZERO_WINDOW))
        last_rows = jac_ts.query(_span_query(src, "last", ZERO_WINDOW))
        first_ms = min((_to_ms(r.get("_value")) or 0) for r in first_rows) if first_rows else None
        last_ms = max((_to_ms(r.get("_value")) or 0) for r in last_rows) if last_rows else None
        out["firstTsMs"] = first_ms or None
        out["lastTsMs"] = last_ms or None
        out["firstAt"] = fmt_time(first_ms) if first_ms else None
        out["lastAt"] = fmt_time(last_ms) if last_ms else None
        if first_ms and last_ms and last_ms > first_ms:
            out["spanDays"] = round((last_ms - first_ms) / 86400000.0, 1)

        # 采样间隔按**每条曲线**算完再取中位数：源级 rowCount 是多个系列之和，
        # 拿它当分母会把 4 条并行采样的环境序列算成 1/4 个间隔。
        intervals: list[int] = []
        first_by_key = {_series_key(src, r): _to_ms(r.get("_value")) for r in first_rows}
        last_by_key = {_series_key(src, r): _to_ms(r.get("_value")) for r in last_rows}
        n_by_key = {_series_key(src, r): int(as_float(r.get("_value")) or 0) for r in counts}
        for key, n in n_by_key.items():
            f, l = first_by_key.get(key), last_by_key.get(key)
            if f and l and n > 1 and l > f:
                intervals.append(int(round((l - f) / (n - 1))))
        if intervals:
            intervals.sort()
            mid = len(intervals) // 2
            out["intervalMs"] = (
                intervals[mid] if len(intervals) % 2 else int(round((intervals[mid - 1] + intervals[mid]) / 2))
            )
        out["available"] = True
    except Exception as exc:  # noqa: BLE001 —— 时序库不可用不该让整页 500
        out["reason"] = f"{type(exc).__name__}: {str(exc)[:180]}"
        log.warning("services.ts: 数据源 %s 不可用 —— %s", src.key, out["reason"])
    return out


@ttl_cache(SOURCE_STATS_TTL, name="services.ts.source_totals")
def _all_source_totals() -> list[dict[str, Any]]:
    return [_source_totals(src) for src in SOURCES.values()]


def sources() -> dict[str, Any]:
    """``GET /ts/sources`` 的 payload：三个数据源 + 合计。

    Note:
        时序库整体连不上时**仍然返回 200**（``available=false`` + ``reason``）：
        源清单是唯一能降级的端点，前端据此显示"时序库未连接 + 重试"
        而不是白屏。``/ts/points`` 与 ``/ts/samples`` 则会 503。
    """
    items = [dict(x) for x in _all_source_totals()]
    ok_items = [x for x in items if x["available"]]
    first_ms = [x["firstTsMs"] for x in ok_items if x["firstTsMs"]]
    last_ms = [x["lastTsMs"] for x in ok_items if x["lastTsMs"]]
    notes = [
        "读数合计 = 各系列 count() 之和（现查 InfluxDB，不是建库时的字典快照）。",
        "平均采样间隔 = 每条曲线首末跨度 /（读数 - 1）后取中位数；拧紧是事件驱动，"
        "间隔本就不齐，所以这里是平均值而不是中位数时刻间隔。",
        "环境参数与设备参数在 Influx 里没有 unit tag，单位取自参数码映射表。",
    ]
    return {
        "available": bool(ok_items),
        "bucket": BUCKET,
        "sources": items,
        "totals": {
            "sourceCount": len(items),
            "available": len(ok_items),
            "pointCount": sum(x["pointCount"] for x in ok_items),
            "rowCount": sum(x["rowCount"] for x in ok_items),
            "firstTsMs": min(first_ms) if first_ms else None,
            "lastTsMs": max(last_ms) if last_ms else None,
            "spanDays": (
                round((max(last_ms) - min(first_ms)) / 86400000.0, 1)
                if first_ms and last_ms
                else None
            ),
        },
        "notes": notes,
    }


# ============================================================
# 点位清单（网格）
# ============================================================
def _aggregates(src: Source) -> dict[str, dict[str, Any]]:
    """全量每系列统计：``{series_key: {n, min, max, mean, sd, firstTsMs, ...}}``。

    Note:
        为什么是 7 条廉价聚合而不是一条 ``reduce()``：见模块 docstring
        （``reduce`` 9.3 s / 元数据聚合 0.5 s）。所有查询都用
        ``group(keys) |> agg()``，系列数不影响查询条数。
    """
    stats: dict[str, dict[str, Any]] = {}

    def slot(key: str) -> dict[str, Any]:
        return stats.setdefault(
            key,
            {
                "n": 0,
                "min": None,
                "max": None,
                "mean": None,
                "sd": None,
                "firstTsMs": None,
                "lastTsMs": None,
                "nStatus": 0,
                "nok": None,
                "alarm": None,
                "unknown": None,
            },
        )

    for fn in ("count", "min", "max", "mean", "stddev"):
        for row in jac_ts.query(_agg_query(src, fn, ZERO_WINDOW)):
            s = slot(_series_key(src, row))
            val = as_float(row.get("_value"))
            if fn == "count":
                s["n"] = int(val or 0)
            elif fn == "stddev":
                s["sd"] = round_or_none(val, 4)
            else:
                s[fn] = round_or_none(val, 4)

    for fn in ("first", "last"):
        for row in jac_ts.query(_span_query(src, fn, ZERO_WINDOW)):
            s = slot(_series_key(src, row))
            ms = _to_ms(row.get("_value"))
            if ms is not None:
                if fn == "first":
                    s["firstTsMs"] = ms
                else:
                    s["lastTsMs"] = ms

    if src.status_field:
        for row in jac_ts.query(_status_query(src, "count", ZERO_WINDOW)):
            s = slot(_series_key(src, row))
            s["nStatus"] = int(as_float(row.get("_value")) or 0)
        for row in jac_ts.query(_status_query(src, "sum", ZERO_WINDOW)):
            s = slot(_series_key(src, row))
            total = as_float(row.get("_value")) or 0.0
            if src.status_field == "ok":
                # ok ∈ {1,0}：sum = 合格数 → 不合格数 = 状态行数 - 合格数
                s["nok"] = max(0, s["nStatus"] - int(round(total)))
                s["unknown"] = max(0, s["n"] - s["nStatus"])
            else:
                # status ∈ {0,1}：sum = 报警点数
                s["alarm"] = int(round(total))

    for s in stats.values():
        first, last, n = s["firstTsMs"], s["lastTsMs"], s["n"]
        s["intervalMs"] = int(round((last - first) / (n - 1))) if (first and last and n > 1) else None
        s["firstAt"] = fmt_time(first) if first else None
        s["lastAt"] = fmt_time(last) if last else None
    return stats


def _tag_directory(src: Source) -> dict[str, dict[str, str]]:
    """设备/环境源的 tag 目录：``equipment|param_code → {param_name, line, station}``。

    Note:
        走一条 ``group(全 tag) |> last()`` —— 块元数据聚合，0.05 s 级；
        比另开 ``schema.tagValues`` 三次更简单，且能拿到 tag 之间的对应关系
        （``P-TMP`` 在总装线叫"轴端温度"、在涂装线叫"烘箱温度"，
        必须按系列取 ``param_name`` 才对）。
    """
    if src.kind == "point":
        return {}
    lines = _base_lines(src, ZERO_WINDOW, field=src.value_field)
    lines.append('  |> group(columns: ["equipment", "param_code", "param_name", "line", "station"])')
    lines.append("  |> last()")
    out: dict[str, dict[str, str]] = {}
    try:
        rows = jac_ts.query("\n".join(lines))
    except Exception as exc:  # noqa: BLE001
        log.warning("services.ts: tag 目录读取失败（%s）—— %s", src.measurement, exc)
        return {}
    for row in rows:
        ent = str(nn(row.get("equipment")) or "")
        prm = str(nn(row.get("param_code")) or "")
        if not ent or not prm:
            continue
        out.setdefault(
            f"{ent}|{prm}",
            {
                "param_name": str(nn(row.get("param_name")) or prm).strip(),
                "line": str(nn(row.get("line")) or "").strip(),
                "station": str(nn(row.get("station")) or "").strip(),
            },
        )
    return out


def _tightening_rows(src: Source, stats: dict[str, dict[str, Any]], ref_last_ms: int | None) -> list[dict[str, Any]]:
    """``tightening_result`` 的 56 个点位：主数据 + 全量统计。"""
    rows: list[dict[str, Any]] = []
    for pid, meta in sorted(points_service.all_points().items()):
        s = stats.get(pid) or {"n": 0}
        spec = {
            "lsl": meta.get("lsl"),
            "usl": meta.get("usl"),
            "target": meta.get("target"),
            "limitsValid": bool(meta.get("limits_valid")),
        }
        guard = guard_of(s, spec, ref_last_ms=ref_last_ms)
        rows.append(
            {
                "key": pid,
                "entity": pid,
                "param": None,
                "label": meta.get("part") or pid,
                "code": pid,
                "subLabel": " · ".join(x for x in (meta.get("station"), meta.get("tool")) if x),
                "group": meta.get("door") or meta.get("door_code") or "未分组",
                "unit": src.unit,
                "tags": [
                    {"label": f"关键度 {meta.get('crit') or '—'}", "tone": "blue"},
                    {"label": f"工位 {meta.get('station') or '—'}", "tone": "grey"},
                ],
                "spec": spec,
                "stats": s,
                "guard": guard,
            }
        )
    return rows


def _equipment_rows(src: Source, stats: dict[str, dict[str, Any]], ref_last_ms: int | None) -> list[dict[str, Any]]:
    """设备/环境参数：``equipment|param_code`` 一条曲线。"""
    directory = _tag_directory(src)
    rows: list[dict[str, Any]] = []
    for key in sorted(stats):
        ent, _, prm = key.partition("|")
        info = directory.get(key) or {}
        s = stats[key]
        guard = guard_of(s, None, ref_last_ms=ref_last_ms)
        # 分节维度按注册表来：设备参数按产线分（同一条线上有 48 个参数，
        # 按设备分会碎成 28 节），环境参数按设备分（只有 2 台，按线分就 1 节）。
        if src.group_by == "equipment":
            group = ent or "未分组"
            sub_label = " · ".join(x for x in (info.get("station"), info.get("line")) if x)
        else:
            group = info.get("line") or ent or "未分组"
            sub_label = " · ".join(x for x in (ent, info.get("station")) if x)
        rows.append(
            {
                "key": key,
                "entity": ent,
                "param": prm,
                "label": info.get("param_name") or prm,
                "code": prm,
                "subLabel": sub_label,
                "group": group,
                "unit": _unit_of(src, prm),
                "tags": [
                    {"label": f"设备 {ent}", "tone": "grey"},
                    {"label": f"工位 {info.get('station') or '—'}", "tone": "grey"},
                ],
                "spec": None,
                "stats": s,
                "guard": guard,
            }
        )
    return rows


@ttl_cache(SOURCE_STATS_TTL, name="services.ts.point_rows")
def _cached_point_rows(source_key: str, live: bool) -> list[dict[str, Any]]:
    src = require_source(source_key)
    if not live:
        # 快路径：只出主数据，统计位上「无读数」（前端会显示 "—"）。
        # 走同一个行装配函数，避免 live / 非 live 两种返回形状不一致 ——
        # 那种差异只会在前端空指针时才被发现。
        if src.kind == "point":
            return _tightening_rows(src, {}, None)
        return _equipment_rows(src, {k: {"n": 0} for k in _tag_directory(src)}, None)

    try:
        stats = _aggregates(src)
    except Exception as exc:  # noqa: BLE001 —— 时序库不可用 → 503，而不是空网格
        log.warning("services.ts.point_rows(%s) 失败 —— %s", src.key, exc)
        raise store_unavailable(
            f"时序库读取失败（{src.measurement}）",
            hint="检查 JAC_INFLUXDB_URL / JAC_INFLUXDB_TOKEN，或稍后重试",
            detail={"source": src.key, "error": f"{type(exc).__name__}: {str(exc)[:180]}"},
        ) from exc

    ref_last_ms = max((s.get("lastTsMs") or 0) for s in stats.values()) or None
    if src.kind == "point":
        return _tightening_rows(src, stats, ref_last_ms)
    return _equipment_rows(src, stats, ref_last_ms)


def point_rows(source: Any = None, *, live: bool = True) -> list[dict[str, Any]]:
    """某数据源的全部点位行（未按 group/keyword 过滤）。"""
    src = require_source(source)
    return [dict(r) for r in _cached_point_rows(src.key, bool(live))]


def points(
    source: Any = None,
    *,
    group: Any = None,
    keyword: Any = None,
    live: bool = True,
) -> dict[str, Any]:
    """``GET /ts/points`` 的 payload：按分节维度分组的点位清单。

    Args:
        source: 逻辑名或 measurement 名。
        group: 分节过滤（精确匹配，大小写不敏感）。
        keyword: 关键词（匹配 key / code / label / subLabel / group，大小写不敏感）。
        live: ``False`` 时只回主数据、不带统计（首屏快路径）。

    Note:
        统计**恒为全量**，不接受时间窗参数 —— 网格回答"库里有什么"，
        时间窗是曲线页的事。这样 ``live`` 结果可以整体缓存 300 s。
    """
    src = require_source(source)
    rows = point_rows(src, live=live)

    g = (nn(group) or "").strip().lower()
    if g:
        rows = [r for r in rows if str(r.get("group") or "").lower() == g]

    kw = (nn(keyword) or "").strip().lower()
    if kw:
        def hit(r: dict[str, Any]) -> bool:
            hay = " ".join(
                str(r.get(k) or "") for k in ("key", "code", "label", "subLabel", "group", "unit")
            ).lower()
            return kw in hay

        rows = [r for r in rows if hit(r)]

    # 分节：保持首次出现顺序（拧紧按车门、设备按产线），不排序 —— 顺序本身是信息
    order: list[str] = []
    buckets: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        gname = str(r.get("group") or "未分组")
        if gname not in buckets:
            buckets[gname] = []
            order.append(gname)
        buckets[gname].append(r)

    groups = []
    for gname in order:
        items = buckets[gname]
        groups.append(
            {
                "group": gname,
                "label": gname,
                "pointCount": len(items),
                "analyzable": sum(1 for x in items if not (x.get("guard") or {}).get("skip")),
                "capable": sum(1 for x in items if (x.get("guard") or {}).get("capable")),
                "rowCount": sum(int((x.get("stats") or {}).get("n") or 0) for x in items),
                "points": items,
            }
        )

    all_rows = [r for gname in order for r in buckets[gname]]
    totals = {
        "pointCount": len(all_rows),
        "analyzable": sum(1 for x in all_rows if not (x.get("guard") or {}).get("skip")),
        "capable": sum(1 for x in all_rows if (x.get("guard") or {}).get("capable")),
        "rowCount": sum(int((x.get("stats") or {}).get("n") or 0) for x in all_rows),
        "groupCount": len(groups),
    }

    notes = [
        "网格里的读数与统计是**全量**（不是当前时间窗）；时间窗过滤在曲线页。",
        "guard 判定由后端给出，前端不重算。「可统计」只要求数据可用；"
        "「可算能力」还需要规格上下限，所以设备/环境参数为 0，但曲线照样能打开。",
    ]
    if src.kind == "point":
        notes.append("分节维度是车门（door），点号前缀映射自 LH/RH/LR/RR。")
    elif src.key == "tool":
        notes.append("分节维度是产线（line）；系列键是 equipment + param_code。")
    else:
        notes.append("分节维度是设备（equipment）；环境参数没有规格限，故 capable 为 0。")

    return {
        "source": src.key,
        "measurement": src.measurement,
        "label": src.label,
        "kind": src.kind,
        "live": bool(live),
        "groups": groups,
        "totals": totals,
        "notes": notes,
    }


# ============================================================
# 原始读数（曲线页）
# ============================================================
def _series_span(src: Source, entity: str, param: str) -> tuple[int | None, int | None]:
    """单条曲线在库里的首末时间（毫秒）。"""
    first_rows = jac_ts.query(_span_query(src, "first", ZERO_WINDOW, entity=entity, param=param))
    last_rows = jac_ts.query(_span_query(src, "last", ZERO_WINDOW, entity=entity, param=param))
    first_ms = _to_ms(first_rows[0].get("_value")) if first_rows else None
    last_ms = _to_ms(last_rows[0].get("_value")) if last_rows else None
    return first_ms, last_ms


def _count_series(src: Source, window: str, entity: str, param: str) -> int:
    rows = jac_ts.query("\n".join(_base_lines(
        src, window, field=src.value_field, entity=entity, param=param,
    )) + "\n" + _group_clause(src) + "\n  |> count()")
    return int(as_float(rows[0].get("_value")) or 0) if rows else 0


def _scalar_agg(src: Source, fn: str, window: str, entity: str, param: str) -> float | None:
    rows = jac_ts.query("\n".join(_base_lines(
        src, window, field=src.value_field, entity=entity, param=param,
    )) + "\n" + _group_clause(src) + f"\n  |> {fn}()")
    return as_float(rows[0].get("_value")) if rows else None


def _nok_count(src: Source, window: str, entity: str, param: str) -> int:
    """窗口内不合格条数（``ok == 0``）。"""
    if not src.status_field:
        return 0
    lines = _base_lines(
        src, window, field=src.status_field, entity=entity, param=param,
        extra=['r._value == 0.0'] if src.status_field == "ok" else ['r._value == 1.0'],
    )
    lines.append(_group_clause(src))
    lines.append("  |> count()")
    rows = jac_ts.query("\n".join(lines))
    return int(as_float(rows[0].get("_value")) or 0) if rows else 0


def _raw_samples(src: Source, window: str, entity: str, param: str, *, with_status: bool) -> tuple[list[dict], int]:
    """窗口内全部原始读数；``tightening`` 走 ``series.pair_value_status`` 对齐 OK/NOK。"""
    if src.status_field == "ok" and with_status:
        from services import series as series_service

        value_rows = jac_ts.query("\n".join(_base_lines(
            src, window, field=src.value_field, entity=entity, param=param,
        )) + "\n" + _group_clause(src) + '\n  |> sort(columns: ["_time"])')
        ok_rows = jac_ts.query("\n".join(_base_lines(
            src, window, field="ok", entity=entity, param=param,
        )) + "\n" + _group_clause(src) + '\n  |> sort(columns: ["_time"])')
        paired, fallback = series_service.pair_value_status(value_rows, ok_rows)
        rows = paired.get(entity) or []
        out = [
            {"tsMs": _to_ms(ts), "value": value, "status": status}
            for ts, value, status in rows
        ]
        return [r for r in out if r["tsMs"] is not None], fallback

    lines = _base_lines(src, window, field=src.value_field, entity=entity, param=param)
    lines.append(_group_clause(src))
    lines.append('  |> sort(columns: ["_time"])')
    out = []
    for row in jac_ts.query("\n".join(lines)):
        ms = _to_ms(row.get("_time"))
        val = as_float(row.get("_value"))
        if ms is None or val is None:
            continue
        out.append({"tsMs": ms, "value": round(val, 4)})
    return out, 0


def _decimated_samples(
    src: Source, window: str, entity: str, param: str, *, every_seconds: int
) -> list[dict]:
    """降采样读数：``aggregateWindow(fn: mean)``，时间戳落在窗口起点。"""
    lines = _base_lines(src, window, field=src.value_field, entity=entity, param=param)
    lines.append(_group_clause(src))
    lines.append(f'  |> aggregateWindow(every: {int(every_seconds)}s, fn: mean, createEmpty: false)')
    lines.append('  |> sort(columns: ["_time"])')
    out = []
    for row in jac_ts.query("\n".join(lines)):
        ms = _to_ms(row.get("_time"))
        val = as_float(row.get("_value"))
        if ms is None or val is None:
            continue
        out.append({"tsMs": ms, "value": round(val, 4)})
    return out


def _store_failure_503(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """把“时序库读失败”统一转成 503，而不是让原始异常冒成 500。

    为什么用装饰器而不是在每个调用点 try：``samples()`` 里共有 9 处查询
    （``_series_span`` / ``_count_series`` / ``_raw_samples`` /
    ``_decimated_samples`` / 5×``_scalar_agg`` / ``_nok_count``），
    逐处包 once 必漏 —— 实测就是 ``_count_series`` 包了、``_series_span`` 忘了，
    所以 InfluxDB 一挂 ``/ts/samples`` 返 500 而 ``/ts/points`` 返 503。

    口径：``ApiError``（40001 参数错、40004 空窗口……）原样上抛；
    其余异常一律视为存储层故障。
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("services.ts.%s 时序库读取失败 —— %s", fn.__name__, exc)
            raise store_unavailable(
                "时序库读取失败",
                hint="检查 JAC_INFLUXDB_URL / JAC_INFLUXDB_TOKEN，或稍后重试",
                detail={"op": fn.__name__, "args": [str(a)[:64] for a in args]},
            ) from exc

    return wrapper


@_store_failure_503
def samples(
    source: Any = None,
    entity: Any = None,
    param: Any = None,
    *,
    start: Any = None,
    end: Any = None,
    days: int = 0,
    profile: str = "raw",
    max_points: int = DEFAULT_MAX_POINTS,
    with_status: bool = True,
) -> dict[str, Any]:
    """``GET /ts/samples`` 的 payload：单条曲线的原始读数 + 窗口统计。

    Args:
        source: 数据源逻辑名 / measurement 名。
        entity: 拧紧源是 ``point_id``，设备/环境源是 ``equipment``。
        param: 设备/环境源的 ``param_code``（拧紧源忽略）。
        profile: ``raw`` 原样返回；``decimated`` 按 ``max_points`` 均值降采样。
        max_points: ``raw`` 模式的上限（超出直接 400，**不静默截断**）；
            ``decimated`` 模式的目标点数。
        with_status: 拧紧源是否附带 OK/NOK（``raw`` 模式才逐点有状态）。

    Returns:
        ``{source, measurement, entity, param, label, unit, window, dataWindow,
        profile, bucketMs, count, totalCount, truncated, stats, spec, samples, notes}``

    Note:
        **``stats`` 永远用窗口全量算**，与 ``profile`` 无关：

        * ``raw`` 模式 —— 全部读数已在内存，用 ``window_stats``（含 ``p50``）；
        * ``decimated`` 模式 —— 用 Flux ``count/min/max/mean/stddev`` 聚合
          （同样是全窗口、块元数据级），只有 ``p50`` 为 ``None``
          （降采样后算中位数会算错，宁可不给）。

        这条约定对应长城项目 `PointTrend.vue` 里"抽稀只影响绘制、KPI 用全量"
        的要求；差别在于 jac 把统计放在服务端，前端不再自己扫数组。
    """
    src = require_source(source)
    ent = _safe_tag(entity, "point_id" if src.kind == "point" else "equipment")
    prm = _safe_tag(param, "param_code")

    if src.kind == "point":
        if not ent:
            raise bad_param(
                "entity 不能为空",
                hint="拧紧源请传 point_id，如 entity=LH-09",
            )
        meta = points_service.get_point(ent)
        if meta is None:
            raise bad_param(
                f"点位 {ent} 不在 56 点清单内",
                hint="点位 ID 取自 GET /api/v1/ts/points?source=tightening",
            )
        label = meta.get("part") or ent
        unit = src.unit
        spec = {
            "lsl": meta.get("lsl"),
            "usl": meta.get("usl"),
            "target": meta.get("target"),
            "limitsValid": bool(meta.get("limits_valid")),
        }
    else:
        if not ent or not prm:
            raise bad_param(
                "entity 与 param 都不能为空",
                hint="设备/环境源请同时传 equipment 与 param_code，如 entity=TQ-011&param=P-CUR",
            )
        info = _tag_directory(src).get(f"{ent}|{prm}") or {}
        label = info.get("param_name") or prm
        unit = _unit_of(src, prm)
        spec = None

    prof = (nn(profile) or "raw").strip().lower()
    if prof not in ("raw", "decimated"):
        raise bad_param(f"profile={profile} 不支持", hint="可选 raw / decimated")
    cap = max(1, min(int(max_points or DEFAULT_MAX_POINTS), MAX_POINTS))

    first_ms, last_ms = _series_span(src, ent, prm)

    # 时间窗锚点：**数据末端**，不是 ``now()``。
    # 本数据集 2026-11-12 收尾，而页面是 2026-11-16 打开的 ——
    # 用 ``now()`` 锚定会让默认视图永远空白，看起来像"库里没数据"。
    span_days = max(1, int(days or 1))
    auto_window = not (start or end)
    if auto_window:
        stop_ms = last_ms
        start_ms = (stop_ms - span_days * 86400000) if stop_ms is not None else None
    else:
        window = resolve_window(start, end, days, default_days=1)
        start_ms, stop_ms = _to_ms(window.start), _to_ms(window.stop)
        if stop_ms is None:
            stop_ms = last_ms
        if start_ms is None and stop_ms is not None:
            start_ms = stop_ms - span_days * 86400000
    if start_ms is not None and stop_ms is not None and start_ms >= stop_ms:
        raise bad_param(
            "时间窗为空",
            hint="start 必须早于 end（左闭右开，末端会自动 +1 s）",
            detail={"start": fmt_time(start_ms), "end": fmt_time(stop_ms)},
        )

    if start_ms is None or stop_ms is None:
        # 库里一条读数都没有：返回空包络，不报错（"没数据"是有效答案）
        return _empty_samples(src, ent, prm, label, unit, spec, prof, first_ms, last_ms)

    # 左闭右开 + 末端 1 s：恰好落在 stop 时刻的读数不该被漏掉
    range_clause = _flux_range(start_ms, stop_ms)

    try:
        total = _count_series(src, range_clause, ent, prm)
    except Exception as exc:  # noqa: BLE001
        log.warning("services.ts.samples(%s/%s) 失败 —— %s", ent, prm, exc)
        raise store_unavailable(
            "时序库读取失败",
            hint="检查 JAC_INFLUXDB_URL / JAC_INFLUXDB_TOKEN，或稍后重试",
            detail={"source": src.key, "entity": ent, "param": prm},
        ) from exc

    fallback = 0
    bucket_ms = 0
    if prof == "raw":
        if total > cap:
            raise bad_param(
                f"当前窗口内有 {total} 条读数，超过单次上限 {cap}",
                hint="请缩小时间窗或改用 profile=decimated（服务端降采样，统计仍用全量）",
                detail={"totalCount": total, "maxPoints": cap},
            )
        rows, fallback = _raw_samples(src, range_clause, ent, prm, with_status=with_status)
        values = [r["value"] for r in rows]
        stats = window_stats(values)
        stats.update(
            {
                "nok": sum(1 for r in rows if r.get("status") == "NOK"),
                "nStatus": sum(1 for r in rows if r.get("status") in ("OK", "NOK")),
                "unknown": sum(1 for r in rows if r.get("status") is None or r.get("status") == "UNKNOWN"),
                "alarm": None,
                "intervalMs": (
                    int(round((rows[-1]["tsMs"] - rows[0]["tsMs"]) / (len(rows) - 1)))
                    if len(rows) > 1
                    else None
                ),
                "firstTsMs": rows[0]["tsMs"] if rows else None,
                "lastTsMs": rows[-1]["tsMs"] if rows else None,
            }
        )
        stats["firstAt"] = fmt_time(stats["firstTsMs"]) if stats["firstTsMs"] else None
        stats["lastAt"] = fmt_time(stats["lastTsMs"]) if stats["lastTsMs"] else None
        samples_out = rows
    else:
        span_ms = max(1, stop_ms - start_ms)
        bucket_ms = max(1000, int(math.ceil(span_ms / cap / 1000.0) * 1000))
        samples_out = _decimated_samples(src, range_clause, ent, prm, every_seconds=bucket_ms // 1000)
        cnt = _scalar_agg(src, "count", range_clause, ent, prm)
        mn = _scalar_agg(src, "min", range_clause, ent, prm)
        mx = _scalar_agg(src, "max", range_clause, ent, prm)
        mean = _scalar_agg(src, "mean", range_clause, ent, prm)
        sd = _scalar_agg(src, "stddev", range_clause, ent, prm)
        nok = _nok_count(src, range_clause, ent, prm)
        stats = {
            "n": int(cnt or total),
            "min": round_or_none(mn, 4),
            "max": round_or_none(mx, 4),
            "mean": round_or_none(mean, 4),
            "sd": round_or_none(sd, 4),
            "p50": None,
            "cv": round(sd / abs(mean) * 100, 2) if (sd and mean) else None,
            "range": round_or_none((mx - mn) if (mx is not None and mn is not None) else None, 4),
            "nok": nok if src.status_field == "ok" else None,
            "nStatus": None,
            "unknown": None,
            "alarm": None,
            "intervalMs": None,
            "firstTsMs": samples_out[0]["tsMs"] if samples_out else None,
            "lastTsMs": samples_out[-1]["tsMs"] if samples_out else None,
            "firstAt": fmt_time(samples_out[0]["tsMs"]) if samples_out else None,
            "lastAt": fmt_time(samples_out[-1]["tsMs"]) if samples_out else None,
        }

    guard = guard_of(stats, spec, ref_last_ms=last_ms)
    notes = _samples_notes(src, prof, cap, bucket_ms, total, len(samples_out), fallback)
    if auto_window and last_ms:
        notes.insert(
            0,
            f"未指定时间窗：默认取数据末端（{fmt_time(last_ms)}）往前 {span_days} 天，"
            "不是从今天往前推 —— 库内最新读数早于今天时，按今天算会永远空白。",
        )

    return {
        "source": src.key,
        "measurement": src.measurement,
        "entity": ent,
        "param": prm or None,
        "label": label,
        "unit": unit,
        "profile": prof,
        "bucketMs": bucket_ms,
        "count": len(samples_out),
        "totalCount": total,
        "truncated": len(samples_out) < total,
        "stats": stats,
        "spec": spec,
        "guard": guard,
        "window": {
            "startMs": start_ms,
            "stopMs": stop_ms,
            "start": fmt_time(start_ms),
            "stop": fmt_time(stop_ms),
            "spanHours": round((stop_ms - start_ms) / 3600000.0, 2),
        },
        "dataWindow": {
            "firstTsMs": first_ms,
            "lastTsMs": last_ms,
            "firstAt": fmt_time(first_ms) if first_ms else None,
            "lastAt": fmt_time(last_ms) if last_ms else None,
        },
        "samples": samples_out,
        "notes": notes,
    }


def _flux_range(start_ms: int, stop_ms: int) -> str:
    """毫秒时间戳 → ``range(start:, stop:)``（**RFC3339 字符串**）。

    InfluxDB 2.1.1 对整数纳秒的 ``range`` 会静默返回 0 行 —— 绝不要传整数。
    ``stop`` 加 1 s 实现「左闭右开」：恰好落在 stop 时刻的读数不该被漏掉。
    """
    def _rfc(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return f"range(start: {_rfc(start_ms)}, stop: {_rfc(stop_ms + 1000)})"


def _empty_samples(
    src: Source, ent: str, prm: str, label: str, unit: str,
    spec: dict | None, prof: str, first_ms: int | None, last_ms: int | None
) -> dict[str, Any]:
    return {
        "source": src.key,
        "measurement": src.measurement,
        "entity": ent,
        "param": prm or None,
        "label": label,
        "unit": unit,
        "profile": prof,
        "bucketMs": 0,
        "count": 0,
        "totalCount": 0,
        "truncated": False,
        "stats": {
            "n": 0, "min": None, "max": None, "mean": None, "sd": None, "p50": None,
            "cv": None, "range": None, "nok": None, "nStatus": None, "unknown": None,
            "alarm": None, "intervalMs": None, "firstTsMs": None, "lastTsMs": None,
            "firstAt": None, "lastAt": None,
        },
        "spec": spec,
        "guard": guard_of(None, spec),
        "window": {"startMs": None, "stopMs": None, "start": None, "stop": None, "spanHours": 0},
        "dataWindow": {
            "firstTsMs": first_ms,
            "lastTsMs": last_ms,
            "firstAt": fmt_time(first_ms) if first_ms else None,
            "lastAt": fmt_time(last_ms) if last_ms else None,
        },
        "samples": [],
        "notes": ["该曲线在时序库里没有任何读数。"],
    }


def _samples_notes(
    src: Source, prof: str, cap: int, bucket_ms: int, total: int, returned: int, fallback: int
) -> list[str]:
    notes: list[str] = []
    if prof == "raw":
        notes.append(f"原样返回窗口内全部 {total} 条读数，未做任何插值或补数。")
    else:
        notes.append(
            f"窗口内 {total} 条读数，服务端按每 {bucket_ms // 1000} s 取均值降采样为 "
            f"{returned} 点绘制；**统计（除中位数）仍用全量算**。"
        )
        notes.append("降采样后不保留逐点合格判定，中位数（P50）因取均值后失真而不提供。")
    notes.append("时间窗左闭右开：结束时刻会自动 +1 s，保证恰好落在 end 的读数不被漏掉。")
    if src.status_field == "ok":
        notes.append(
            "合格判定以 Influx 的 ok 字段为准；缺状态行的样本标为「未知」，"
            "**不会**默认当成合格。"
        )
        if fallback:
            notes.append(f"本次有 {fallback} 条样本缺少 ok 字段，已按规格上下限兜底判定。")
    if total > cap and prof == "decimated":
        notes.append(f"max_points={cap}，超出部分被降采样合并，不是数据缺失。")
    return notes
