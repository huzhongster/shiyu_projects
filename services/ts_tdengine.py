# -*- coding: utf-8 -*-
"""services.ts_tdengine —— TDengine（paint_ts）取数层。

## 数据模型

TDengine 是**宽表**模型，和"一条曲线一个 series"的行式直觉不一样：

* 一台设备一张子表（``d_<area>_<device>``），8 个测点是 8 个**列**；
* 测点身份 = **列名**（``temp_c`` / ``speed_rpm`` …），不是 tag；
* ``device_code`` **只有 73 个**（含 ``@SYSTEM`` 哨兵、16 个编码跨实例复用），
  拿 ``device_code`` 分组会把不同工段的设备合成一条曲线 —— 见
  ``dict/ts_dictionary.json`` 的 ``F2``。

所以本模块只做一件事：把宽表查询结果翻译成 ``services.ts`` 期望的
**统一形状**（``{series_key: {...}}``、``[{tsMs, value}]``），
``/ts/points``、``/ts/samples`` 的 payload 因此与其它数据源逐字段一致，
前端不需要知道底层是哪种存储。

## 系列键

    series_key = "<子表名>|<测点列名>"      例：d_spmt02_eau101fan001|vib_mm_s

``entity`` 是**子表名**（唯一物理身份），``param`` 是**列名**。用
``device_code`` 当 entity 会让 27 个实例互相覆盖，这是刻意不做的。

## 口径（页面脚注里要说明）

============================ ====================================================
维度                          TDengine（paint_ts）
============================ ====================================================
一行代表                      一台设备一个时刻的 5~6 个测点
``rowCount``                  = 行数（**≠** 读数）
系列数                        537（100 子表 × 平均 5.37 测点）
缺测                          该列为 ``NULL``
============================ ====================================================

因此 ``source_totals()`` 里 ``rowCount`` 是**行数**，另给一个
``readings``（= 行数 × 参与统计的测点数），避免"行数少 5 倍 = 数据少了"的误读。
"""
from __future__ import annotations

import functools
import json
import logging
from pathlib import Path
from typing import Any

from core.api_errors import bad_param
from routes.api_v1.envelope import as_float, fmt_time, nn, round_or_none

try:  # 包内相对导入（server 侧）
    from skills._shared import jac_ts
except ImportError:  # pragma: no cover
    import jac_ts  # type: ignore[no-redef]

log = logging.getLogger(__name__)

__all__ = [
    "TD_METRIC_COLUMNS", "registry", "unit_of", "label_of", "tag_directory",
    "aggregates", "source_totals", "series_span", "count_series",
    "scalar_agg", "nok_count", "raw_samples", "decimated_samples",
    "latest_ts", "raw_window", "batch_raw_window", "hourly_window",
]

#: 测点列 → (单位, 中文名)；白名单，任何拼进 SQL 的列名都必须先过这里
TD_METRIC_COLUMNS: dict[str, tuple[str, str]] = dict(jac_ts.TD_METRIC_COLUMNS)

#: ``scalar_agg`` 支持的聚合函数 → TDengine 函数
_AGG_FN = {
    "count": "COUNT",
    "min": "MIN",
    "max": "MAX",
    "mean": "AVG",
    "stddev": "STDDEV",
}


# ============================================================
# 注册表：子表 ↔ 测点列（dict/equipment_dictionary.json 是唯一真源）
# ============================================================
@functools.lru_cache(maxsize=1)
def registry() -> dict[str, Any]:
    """读取 ``dict/equipment_dictionary.json``（100 张子表的主数据）。

    Note:
        TDengine **不存主数据** —— 测点表只能告诉你有多少行，不能告诉你
        ``d_xxx`` 是哪个工段的哪台设备。主数据在 MySQL ``mes_ts_point``，
        仓库里同步了一份带 sha256 的快照，这里只读快照、不查库。
        文件缺失时返回空壳（``items={}``），让页面显示"无测点"而不是 500。
    """
    path = Path(__file__).resolve().parent.parent / "dict" / "equipment_dictionary.json"
    try:
        with path.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
        if not isinstance(payload.get("items"), dict):
            raise ValueError("items 不是对象")
        return payload
    except Exception as exc:  # noqa: BLE001
        log.warning("services.ts_tdengine: 注册表不可用（%s）—— %s", path, exc)
        return {"items": {}, "_meta": {}}


def unit_of(param: Any) -> str:
    """测点列 → 单位（未知列返回空串）。"""
    meta = TD_METRIC_COLUMNS.get(str(nn(param) or "").strip())
    return meta[0] if meta else ""


def label_of(param: Any) -> str:
    """测点列 → 中文名。"""
    meta = TD_METRIC_COLUMNS.get(str(nn(param) or "").strip())
    return meta[1] if meta else str(nn(param) or "")


def _series_key(sub: str, code: str) -> str:
    return f"{sub}|{code}"


def _table(src: Any) -> str:
    """``Source``/逻辑源名 → ``库.超级表``。"""
    if isinstance(src, str):
        from services import ts as ts_service
        src = ts_service.require_source(src)
    return jac_ts.td_table(src.measurement)


def _columns(src: Any) -> tuple[str, ...]:
    """某数据源参与统计的测点列（白名单过滤 + 保序）。"""
    allowed = tuple(getattr(src, "td_metrics", ()) or ())
    return tuple(c for c in allowed if c in TD_METRIC_COLUMNS)


def _sub_by_code() -> dict[str, list[str]]:
    """``device_code`` → [子表名...]（同一编码可能挂在多个实例上）。"""
    out: dict[str, list[str]] = {}
    for sub, item in (registry().get("items") or {}).items():
        out.setdefault(str(item.get("device_code") or ""), []).append(sub)
    return out


def _ts_key(row: dict[str, Any]) -> str | None:
    """在结果行里找时间列（``ts`` / ``_wstart`` / ``_wend``）。"""
    for key in row:
        low = key.lower()
        if low in ("ts", "_wstart") or low.startswith("_w"):
            return key
    return None


def _window_ms(window: Any) -> tuple[int | None, int | None]:
    """把 ``(start_ms, stop_ms)`` 规整为毫秒整数二元组。

    Note:
        ``services.ts`` 传进来的就是这个形状（``WindowMs``），两项都可以是
        ``None``（= 不加时间条件）。这里容忍字符串/``datetime`` 是为了让
        ``/ts/samples`` 的 ``start`` / ``end`` 参数可以直接透传 —— 归一化
        在 ``envelope.parse_time`` 里已经做过一次，这里只做类型保险。
    """
    if isinstance(window, (tuple, list)) and len(window) == 2:
        return jac_ts.td_parse_ts(window[0]), jac_ts.td_parse_ts(window[1])
    start, _, stop = str(window or "").partition("..")
    return jac_ts.td_parse_ts(start), jac_ts.td_parse_ts(stop)


# ============================================================
# 目录 / 统计
# ============================================================
def tag_directory(src: Any) -> dict[str, dict[str, str]]:
    """``系列键 → {param_name, line, station, ...}``（**不查库**）。

    Note:
        TDengine 的宽表里测点名就是列名，主数据全在注册表里，所以这是
        **纯内存**操作，不产生任何查询。

        ``line`` 放的是 ``area_name``，``station`` 放 ``system_code``
        —— 复用 ``services.ts._equipment_rows()`` 对这两个字段的用法。
    """
    out: dict[str, dict[str, str]] = {}
    for sub, item in (registry().get("items") or {}).items():
        for code in _columns(src):
            if code not in (item.get("columns") or ()):
                continue
            out[_series_key(sub, code)] = {
                "param_name": label_of(code),
                "line": str(item.get("area_name") or ""),
                "station": str(item.get("system_code") or ""),
                "device_code": str(item.get("device_code") or ""),
                "device_name": str(item.get("device_name") or ""),
                "area_code": str(item.get("area_code") or ""),
                "device_class": str(item.get("device_class") or ""),
            }
    return out


def _empty_stats() -> dict[str, Any]:
    """空统计（与 ``services.ts._empty_samples().stats`` 同构）。"""
    return {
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
        "intervalMs": None,
        "firstAt": None,
        "lastAt": None,
    }


def aggregates(src: Any) -> dict[str, dict[str, Any]]:
    """全量每系列统计：``{series_key: {n, min, max, mean, sd, firstTsMs, ...}}``。

    Note:
        **每个测点列一条查询**（8 列 → 8 条），用 ``PARTITION BY tbname``
        让 100 张子表并行出结果：查询条数只跟**列数**有关，跟设备数无关。

        ``COUNT(col)`` 只数**非 NULL**，所以停机的设备（该列为 NULL）
        会得到 ``n=0`` —— 这正是"缺测 = NULL"的语义，不需要额外过滤。

        注册表里的系列会先以 ``n=0`` 占位，再被实测值覆盖：否则
        ``live=True/False`` 两种模式的网格行数会不一样（有数据的设备
        才出现），前端切换时会闪。
    """
    stats: dict[str, dict[str, Any]] = {}
    directory = tag_directory(src)
    for key in directory:
        stats[key] = _empty_stats()

    table = _table(src)
    for code in _columns(src):
        sql = (
            f"SELECT tbname, COUNT({code}) AS n, MIN({code}) AS mn, MAX({code}) AS mx, "
            f"AVG({code}) AS av, STDDEV({code}) AS sd, FIRST(ts) AS f, LAST(ts) AS l "
            f"FROM {table} PARTITION BY tbname"
        )
        for row in jac_ts.td_query(sql):
            sub = str(nn(row.get("tbname")) or "")
            if not sub:
                continue
            n = int(as_float(row.get("n")) or 0)
            if n <= 0:
                continue  # 该设备没有这个测点（列全 NULL），不出行
            slot = stats.setdefault(_series_key(sub, code), _empty_stats())
            slot.update(
                {
                    "n": n,
                    "min": round_or_none(as_float(row.get("mn")), 4),
                    "max": round_or_none(as_float(row.get("mx")), 4),
                    "mean": round_or_none(as_float(row.get("av")), 4),
                    "sd": round_or_none(as_float(row.get("sd")), 4),
                    "firstTsMs": jac_ts.td_parse_ts(row.get("f")),
                    "lastTsMs": jac_ts.td_parse_ts(row.get("l")),
                }
            )

    for slot in stats.values():
        first, last, n = slot["firstTsMs"], slot["lastTsMs"], slot["n"]
        slot["intervalMs"] = (
            int(round((last - first) / (n - 1))) if (first and last and n > 1) else None
        )
        slot["firstAt"] = fmt_time(first) if first else None
        slot["lastAt"] = fmt_time(last) if last else None
    return stats


def source_totals(src: Any) -> dict[str, Any]:
    """单源规模：与 ``services.ts._source_totals()`` 同构的 payload。

    Note:
        ``pointCount`` 是**系列数**（子表 × 测点列 = 537），
        ``rowCount`` 是**行数**（一行含 5~6 个测点读数）。两者关系写进
        ``notes``，避免被拿去和涂装参数结果的 23 万条记录直接比大小。
    """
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
        "readings": 0,
        "firstTsMs": None,
        "lastTsMs": None,
        "firstAt": None,
        "lastAt": None,
        "spanDays": None,
        "intervalMs": None,
        "notes": [],
    }
    table = _table(src)
    try:
        rows = jac_ts.td_query(
            f"SELECT tbname, COUNT(*) AS n, MIN(ts) AS f, MAX(ts) AS l "
            f"FROM {table} PARTITION BY tbname"
        )
        directory = tag_directory(src)
        counts = {str(nn(r.get("tbname")) or ""): int(as_float(r.get("n")) or 0) for r in rows}
        firsts = [jac_ts.td_parse_ts(r.get("f")) for r in rows]
        lasts = [jac_ts.td_parse_ts(r.get("l")) for r in rows]
        first_ms = min([x for x in firsts if x]) if any(firsts) else None
        last_ms = max([x for x in lasts if x]) if any(lasts) else None

        out["pointCount"] = sum(1 for key in directory if counts.get(key.split("|")[0]))
        out["rowCount"] = sum(counts.values())
        # 读数 = Σ(每张子表行数 × 该子表参与的测点列数)
        per_sub: dict[str, int] = {}
        for key in directory:
            per_sub[key.split("|")[0]] = per_sub.get(key.split("|")[0], 0) + 1
        out["readings"] = sum(n * per_sub.get(sub, 0) for sub, n in counts.items())
        out["firstTsMs"] = first_ms
        out["lastTsMs"] = last_ms
        out["firstAt"] = fmt_time(first_ms) if first_ms else None
        out["lastAt"] = fmt_time(last_ms) if last_ms else None
        if first_ms and last_ms and last_ms > first_ms:
            out["spanDays"] = round((last_ms - first_ms) / 86400000.0, 1)
        intervals = sorted(
            int(round((jac_ts.td_parse_ts(r.get("l")) - jac_ts.td_parse_ts(r.get("f")))
                      / (int(as_float(r.get("n")) or 1) - 1)))
            for r in rows
            if int(as_float(r.get("n")) or 0) > 1
            and jac_ts.td_parse_ts(r.get("f")) and jac_ts.td_parse_ts(r.get("l"))
        )
        if intervals:
            mid = len(intervals) // 2
            out["intervalMs"] = (
                intervals[mid] if len(intervals) % 2
                else int(round((intervals[mid - 1] + intervals[mid]) / 2))
            )
        out["notes"] = [
            f"{out['pointCount']} 个系列 = {len(counts)} 张子表 × 各自测点列（宽表一行含多个测点）。",
            f"{out['rowCount']} 行 × 平均 {round(out['rowCount'] and out['readings'] / out['rowCount'] or 0, 2)} "
            f"个测点 = {out['readings']} 个测点读数；行数不等于测点读数。",
            "entity 取子表名（不是 device_code）：73 个编码里有 16 个跨实例复用。",
        ]
        out["available"] = bool(counts)
        if not out["available"]:
            out["reason"] = "子表已建但没有任何数据（先跑 output/tdengine/02_insert_*.sql）"
    except Exception as exc:  # noqa: BLE001 —— 时序库不可用不该让整页 500
        out["reason"] = f"{type(exc).__name__}: {str(exc)[:180]}"
        log.warning("services.ts_tdengine: 数据源 %s 不可用 —— %s", src.key, out["reason"])
    return out


# ============================================================
# 单曲线原语（对应 services.ts 的 5 个私有函数）
# ============================================================
def series_span(src: Any, entity: str, param: str) -> tuple[int | None, int | None]:
    """单条曲线在库里的首末时间（毫秒）；缺测（NULL）不算。"""
    sub = jac_ts.td_subtable(entity)
    col = jac_ts.metric_column(param)
    if col is None:
        raise bad_param(f"未知测点 {param!r}",
                        hint="可选：" + " / ".join(sorted(TD_METRIC_COLUMNS)))
    rows = jac_ts.td_query(
        f"SELECT FIRST(ts) AS f, LAST(ts) AS l FROM {jac_ts.td_config()['database']}.{sub} "
        f"WHERE {col} IS NOT NULL"
    )
    if not rows:
        return None, None
    return jac_ts.td_parse_ts(rows[0].get("f")), jac_ts.td_parse_ts(rows[0].get("l"))


def count_series(src: Any, window: Any, entity: str, param: str) -> int:
    """窗口内非空读数条数。"""
    sub = jac_ts.td_subtable(entity)
    col = jac_ts.metric_column(param)
    if col is None:
        return 0
    start_ms, stop_ms = _window_ms(window)
    where = f"{col} IS NOT NULL AND " + jac_ts.td_ts_clause(start_ms, stop_ms)
    rows = jac_ts.td_query(
        f"SELECT COUNT({col}) AS n FROM {jac_ts.td_config()['database']}.{sub} WHERE {where}"
    )
    return int(as_float(rows[0].get("n")) or 0) if rows else 0


def scalar_agg(src: Any, fn: str, window: Any, entity: str, param: str) -> float | None:
    """窗口内单值聚合（``count/min/max/mean/stddev``）。"""
    sql_fn = _AGG_FN.get(str(fn or "").strip().lower())
    col = jac_ts.metric_column(param)
    if sql_fn is None or col is None:
        return None
    sub = jac_ts.td_subtable(entity)
    start_ms, stop_ms = _window_ms(window)
    where = f"{col} IS NOT NULL AND " + jac_ts.td_ts_clause(start_ms, stop_ms)
    rows = jac_ts.td_query(
        f"SELECT {sql_fn}({col}) AS v FROM {jac_ts.td_config()['database']}.{sub} WHERE {where}"
    )
    return as_float(rows[0].get("v")) if rows else None


def nok_count(src: Any, window: Any, entity: str, param: str) -> int:
    """宽表源没有 OK/NOK 字段（``run_state`` 是**测量值**，不是判定）。"""
    return 0


def _state_clause(run_state: int | None = None, quality: int | None = None) -> str:
    """工况过滤片段；``run_state=1`` 统计运行样本，``None`` 不过滤。

    实时 MQTT 入库按测点拆行：只有带转速/电流的行能推导 ``run_state``，
    温度/振动等行该列为 NULL。筛选运行样本时把 NULL 一并保留——它表示
    \"该行没有状态位\"，不是\"停机\"；否则这些测点会被整窗过滤空。
    """
    parts: list[str] = []
    if run_state is not None:
        value = int(run_state)
        if value == 1:
            parts.append("(run_state = 1 OR run_state IS NULL)")
        else:
            parts.append(f"run_state = {value}")
    if quality is not None:
        parts.append(f"quality = {int(quality)}")
    return (" AND " + " AND ".join(parts)) if parts else ""


def latest_ts(src: Any, *, run_state: int | None = None,
              quality: int | None = None) -> int | None:
    """全库最新时间戳（ms）；用于把“最近 N 分钟”锚定到数据末端而不是今天。

    ``run_state=1`` 时取**最近一条运行样本**：演示库/夜班收尾后 MAX(ts) 会落在
    停机段，周期巡检若从停机尾部回溯 10 分钟会扫到 0 条，误报“无异常”。
    """
    if isinstance(src, str):
        from services import ts as ts_service
        src = ts_service.require_source(src)
    clause = _state_clause(run_state, quality)
    where = f" WHERE {clause[5:]}" if clause else ""
    rows = jac_ts.td_query(
        f"SELECT MAX(ts) AS ts FROM {_table(src)}{where}"
    )
    if not rows:
        return None
    return jac_ts.td_parse_ts(rows[0].get(_ts_key(rows[0]) or "ts"))


#: 非生产掩码需要的上下文列（run_state + 停机多信号组合）
CONTEXT_COLUMNS: tuple[str, ...] = (
    "run_state", "speed_rpm", "current_a", "vib_mm_s", "temp_c", "bearing_temp_c",
)


def _context_from_row(row: dict[str, Any]) -> dict[str, Any]:
    ctx: dict[str, Any] = {}
    for name in CONTEXT_COLUMNS:
        raw = row.get(name)
        if name == "run_state":
            val = as_float(raw)
            ctx[name] = int(val) if val is not None else None
        else:
            ctx[name] = as_float(raw)
    return ctx


def raw_samples(
    src: Any, window: Any, entity: str, param: str, *, with_status: bool,
    run_state: int | None = None, quality: int | None = None, limit: int | None = None,
    with_context: bool = False,
) -> tuple[list[dict[str, Any]], int]:
    """窗口内全部原始读数（``[{tsMs, value}]``，按时间升序）。

    ``run_state`` / ``quality`` 为可选工况过滤；异常检测必须传 ``run_state=1``，
    否则停机段的 ``speed_rpm=0``、``vib≈0.15`` 会产生假越限/假抖动。
    ``with_context=True`` 时额外返回 ``ctx``（run_state/speed/current/vib/temp），
    供 production_mask 对历史 NULL state 行做多信号停机兜底。
    """
    sub = jac_ts.td_subtable(entity)
    col = jac_ts.metric_column(param)
    if col is None:
        return [], 0
    start_ms, stop_ms = _window_ms(window)
    where = f"{col} IS NOT NULL AND " + jac_ts.td_ts_clause(start_ms, stop_ms) + _state_clause(run_state, quality)
    limit_sql = f" LIMIT {int(limit)}" if limit and int(limit) > 0 else ""
    extra_cols = ""
    if with_context:
        extra = [c for c in CONTEXT_COLUMNS if c != col]
        if extra:
            extra_cols = ", " + ", ".join(extra)
    rows = jac_ts.td_query(
        f"SELECT ts, {col} AS v{extra_cols} FROM {jac_ts.td_config()['database']}.{sub} "
        f"WHERE {where} ORDER BY ts ASC{limit_sql}"
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        ms = jac_ts.td_parse_ts(row.get(_ts_key(row) or "ts"))
        val = as_float(row.get("v"))
        if ms is None or val is None:
            continue
        item: dict[str, Any] = {"tsMs": ms, "value": round(val, 4)}
        if with_context:
            item["ctx"] = _context_from_row(row)
        out.append(item)
    return out, 0


def decimated_samples(
    src: Any, window: Any, entity: str, param: str, *, every_seconds: int,
    run_state: int | None = None, quality: int | None = None,
) -> list[dict[str, Any]]:
    """服务端降采样：``INTERVAL(…)`` + ``AVG()``，时间戳取窗口起点 ``_wstart``。"""
    sub = jac_ts.td_subtable(entity)
    col = jac_ts.metric_column(param)
    if col is None:
        return []
    start_ms, stop_ms = _window_ms(window)
    where = f"{col} IS NOT NULL AND " + jac_ts.td_ts_clause(start_ms, stop_ms) + _state_clause(run_state, quality)
    rows = jac_ts.td_query(
        f"SELECT _wstart, AVG({col}) AS v FROM {jac_ts.td_config()['database']}.{sub} "
        f"WHERE {where} {jac_ts.td_interval_clause(every_seconds)}"
    )
    out: list[dict[str, Any]] = []
    for row in rows:
        ms = jac_ts.td_parse_ts(row.get(_ts_key(row) or "_wstart"))
        val = as_float(row.get("v"))
        if ms is None or val is None:
            continue
        out.append({"tsMs": ms, "value": round(val, 4)})
    out.sort(key=lambda x: x["tsMs"])
    return out


# ============================================================
# 批量窗口取数（时序异常检测用）
# ============================================================
def _metric_cols(metrics: list[str] | tuple[str, ...] | None) -> list[str]:
    out: list[str] = []
    for m in metrics or []:
        col = jac_ts.metric_column(m)
        if col and col not in out:
            out.append(col)
    return out


def raw_window(
    src: Any, window: Any, entity: str, param: str, *,
    run_state: int | None = 1, limit: int | None = None,
    with_context: bool = False,
) -> list[dict[str, Any]]:
    """单系列原始窗口（检测入口）；``run_state=1`` 默认只取运行样本。"""
    rows, _ = raw_samples(src, window, entity, param, with_status=False,
                          run_state=run_state, limit=limit,
                          with_context=with_context)
    return rows


def batch_raw_window(
    src: Any, window: Any, metrics: list[str] | tuple[str, ...],
    *, run_state: int | None = 1, entities: list[str] | None = None,
    max_rows: int = 500000, with_context: bool = False,
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """一次取多子表 × 多测点列的原始窗口。

    ``with_context=True`` 时每个点附带 ``ctx``（状态/停机信号），供掩码过滤。
    Returns:
        ``{entity: {col: [{tsMs, value, (ctx)}, ...]}}``
    """
    cols = _metric_cols(metrics)
    if not cols:
        return {}
    start_ms, stop_ms = _window_ms(window)
    table = _table(src)
    where = jac_ts.td_ts_clause(start_ms, stop_ms) + _state_clause(run_state)
    if entities:
        subs = [jac_ts.td_subtable(e) for e in entities]
        where += " AND tbname IN (" + ", ".join("'%s'" % x for x in subs) + ")"
    select_list = list(cols)
    if with_context:
        for c in CONTEXT_COLUMNS:
            if c not in select_list:
                select_list.append(c)
    select_cols = ", ".join(select_list)
    rows = jac_ts.td_query(
        f"SELECT tbname, ts, {select_cols} FROM {table} "
        f"WHERE {where} ORDER BY tbname, ts ASC LIMIT {int(max_rows)}"
    )
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for row in rows:
        entity = str(row.get("tbname") or "").strip()
        ms = jac_ts.td_parse_ts(row.get(_ts_key(row) or "ts"))
        if not entity or ms is None:
            continue
        bucket = out.setdefault(entity, {})
        ctx = _context_from_row(row) if with_context else None
        for col in cols:
            val = as_float(row.get(col))
            if val is None:
                continue
            item: dict[str, Any] = {"tsMs": ms, "value": round(val, 4)}
            if ctx is not None:
                item["ctx"] = dict(ctx)
            bucket.setdefault(col, []).append(item)
    return out


def hourly_window(
    src: Any, window: Any, metrics: list[str] | tuple[str, ...],
    *, run_state: int | None = 1, entities: list[str] | None = None,
    interval_seconds: int = 3600, max_rows: int = 200000,
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """按子表做小时聚合（AVG/MIN/MAX/STDDEV/COUNT），用于 24h/7d 基线。"""
    cols = _metric_cols(metrics)
    if not cols:
        return {}
    start_ms, stop_ms = _window_ms(window)
    table = _table(src)
    where = jac_ts.td_ts_clause(start_ms, stop_ms) + _state_clause(run_state)
    if entities:
        subs = [jac_ts.td_subtable(e) for e in entities]
        where += " AND tbname IN (" + ", ".join("'%s'" % x for x in subs) + ")"
    aggs = []
    for col in cols:
        aggs += [f"AVG({col}) AS {col}", f"MIN({col}) AS {col}__min",
                 f"MAX({col}) AS {col}__max", f"STDDEV({col}) AS {col}__sd",
                 f"COUNT({col}) AS {col}__n"]
    sql = (
        f"SELECT tbname, _wstart AS ts, {', '.join(aggs)} "
        f"FROM {table} "
        f"WHERE {where} PARTITION BY tbname "
        f"{jac_ts.td_interval_clause(int(interval_seconds))} LIMIT {int(max_rows)}"
    )
    rows = jac_ts.td_query(sql)
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for row in rows:
        entity = str(row.get("tbname") or "").strip()
        ms = jac_ts.td_parse_ts(row.get(_ts_key(row) or "ts"))
        if not entity or ms is None:
            continue
        bucket = out.setdefault(entity, {})
        for col in cols:
            val = as_float(row.get(col))
            if val is None:
                continue
            bucket.setdefault(col, []).append({
                "tsMs": ms,
                "value": round(val, 4),
                "min": round_or_none(as_float(row.get(f"{col}__min")), 4),
                "max": round_or_none(as_float(row.get(f"{col}__max")), 4),
                "sd": round_or_none(as_float(row.get(f"{col}__sd")), 4),
                "n": int(row.get(f"{col}__n") or 0),
            })
    return out
