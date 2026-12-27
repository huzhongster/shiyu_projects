# -*- coding: utf-8 -*-
"""jac-tdengine-skill :: scripts/main.py —— 涂装设备时序库（TDengine）探查与口径聚合。

为什么需要它
------------
100 台涂装设备的六测点（UNB/VIB/BRG/TMP/CUR/SPD，宽表里对应
``unbalance_um`` / ``vib_mm_s`` / ``bearing_temp_c`` / ``temp_c`` /
``current_a`` / ``speed_rpm``）只住在 TDengine，而且模型是**宽表**：
一台设备一张子表，8 个测点是 8 个**列**，不是 tag。模型最容易犯的三个错
都能在这里被拦住：

1. 拿 ``device_code`` 当设备身份 —— 只有 73 个编码，16 个跨实例复用，
   分组会把不同工段的设备并成一条曲线；正确身份是**子表名**（``tbname``）。
2. 把测点名当 tag 过滤（``WHERE param_code='P-TMP'``）—— 宽表里没有这个列，
   会直接报错或返回 0 行。
3. 拿"行数"当"读数"—— 一行含 5~6 个非空测点，行数与有效测点读数是两个维度，具体值以实时查询为准。

子命令
------
    supertables                              5 张超级表：库、行数、子表数、列
    metrics                                  8 个测点列：单位、有读数的设备数
    devices  [--code|--uid|--area]           设备台账：子表名/uid/device_code
    matrix   [--area]                        区域 × 测点 覆盖矩阵
    profile   --entity --param [...窗]       单曲线画像（统计 + 趋势 + 停机占比）
    series    --entity --param [--every]     原始/降采样序列
    agg       --entity --param [...窗]       全样本 vs 生产样本的极值对照
    quality   --entity --param [...窗]       缺测率/停机占比/恒定值/滞后
    sql        --query "SELECT ..."          只读 SQL 直查
    check                                    口径自检

时间窗（四种写法互斥）
----------------------
``--day YYYY-MM-DD`` 表示该自然日整天（00:00:00 ~ 23:59:59.999）；
``--start`` / ``--stop`` 收 ISO 字符串（日期或带时分秒）；
``--days N`` 表示"截至数据末日回溯 N 天"。**数据覆盖范围以实时查询为准**
（先查 ``MIN(ts)`` / ``MAX(ts)``），默认窗口是数据末日那一天；窗口外日期返回
0 行是数据范围问题，不是故障。
"""
from __future__ import annotations

import sys
import pathlib

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from datetime import datetime  # noqa: E402
from typing import Any  # noqa: E402

import jac_cli  # noqa: E402
import jac_dict  # noqa: E402
import jac_stats  # noqa: E402
import jac_ts  # noqa: E402

DAY_MS = 86_400_000

#: 自检期望值（当前演示库实测基线；数据窗口与行数以实时查询为准）
EXPECTED_SUPERTABLES = 5
EXPECTED_ROWS = 1_008_000        # 当前数据实测基线
EXPECTED_SERIES = 637            # 当前数据实测基线：子表 × 测点 有读数的组合数

#: 全 NULL 的测点列：建表时留了位，生成器没写值。任何"平均电压"都是假的。
EMPTY_COLUMNS = ("voltage_v",)

METRICS = jac_ts.TD_METRIC_COLUMNS

#: 六测点业务码 → 宽表列名。BRG 优先用本项目补充的 bearing_temp_c；
#: bearing_index 是源清单里语义待确认的无量纲列，单独用 BRG_INDEX 访问。
METRIC_CODES = {
    "TMP": "temp_c", "VIB": "vib_mm_s", "BRG": "bearing_temp_c",
    "SPD": "speed_rpm", "CUR": "current_a", "UNB": "unbalance_um",
    "BRG_INDEX": "bearing_index", "AUX_VOLT": "voltage_v",
}

CAVEATS = [
    "TDengine 是宽表：一行 = 一台涂装设备一个时刻的 5~6 个测点；"
    "行数 ≠ 测点读数，两者不能相加，具体数值以实时查询为准",
    "设备身份用子表名（tbname，如 d_ed01_pe201pp101）；device_code 只有 73 个、"
    "16 个跨实例复用，用它分组会并错曲线",
    "run_state（1 运行 / 0 停机）与 quality（2 正常 / 0 异常）是**测量值**，"
    "不是涂装参数的 OK/NOK 判定；参数判定在 MySQL mes_paint_param_result",
    "数据覆盖范围以实时查询为准（先查 MIN(ts)/MAX(ts)）；环境表 st_env_metric 与告警表 "
    "st_alarm_event 是建好的空表",
    "voltage_v 全为 NULL，不能算任何统计量；bearing_temp_c 是 FAN/PUMP 的合成补充列，"
    "源清单里的 bearing_index 语义仍待确认（quality=2）",
]

_READONLY_STARTS = ("select", "show", "describe", "desc", "with")
_WRITE_WORDS = (
    "insert", "update", "delete", "drop", "create", "alter", "import",
    "insert into", "rebalance", "compact", "trim", "reset",
)


# --------------------------------------------------------------------------- #
# 取数小工具
# --------------------------------------------------------------------------- #
def _table(key: str = "equip") -> str:
    """逻辑名 → ``库.超级表``。"""
    return jac_ts.td_table(key)


_DATA_WINDOW_CACHE: tuple[int, int] | None = None


def _data_window() -> tuple[int, int]:
    """实时查询设备宽表 ``MIN(ts)`` / ``MAX(ts)``，返回本地日界毫秒区间。

    不写死演示库日期；查询失败时才回退到当天，保证纯参数校验不受影响。
    """
    global _DATA_WINDOW_CACHE
    if _DATA_WINDOW_CACHE is not None:
        return _DATA_WINDOW_CACHE
    try:
        rows = jac_ts.td_query(
            f"SELECT MIN(ts) AS a, MAX(ts) AS b FROM {_table()}")
        if rows:
            first = jac_ts.td_parse_ts(rows[0].get("a"))
            last = jac_ts.td_parse_ts(rows[0].get("b"))
            if first is not None and last is not None:
                first_day = jac_ts.td_local(first).date().isoformat()
                last_day = jac_ts.td_local(last).date().isoformat()
                _DATA_WINDOW_CACHE = (
                    jac_ts.td_day(first_day),
                    jac_ts.td_day(last_day) + DAY_MS - 1,
                )
                return _DATA_WINDOW_CACHE
    except Exception:  # noqa: BLE001 - 取不到就回退到当天
        pass
    today = datetime.now().date().isoformat()
    _DATA_WINDOW_CACHE = (jac_ts.td_day(today),
                          jac_ts.td_day(today) + DAY_MS - 1)
    return _DATA_WINDOW_CACHE


def _entity(value: Any) -> str:
    """校验子表名（``d_xxx`` / ``p_xxx``）。非法名字在拼 SQL 前就被拦下。"""
    return jac_ts.td_subtable(value)


def _param(value: Any) -> str:
    """测点列名白名单。**绝不要**直接把调用方的字符串拼进 SQL。"""
    col = jac_ts.metric_column(value)
    if not col:
        raise ValueError(
            f"未知测点列 {value!r}；{_table()} 的测点列只有："
            + "、".join(f"{c}（{METRICS[c][1]}）" for c in METRICS))
    return col


def _curve(args: argparse.Namespace) -> tuple[str, str]:
    """校验 ``--entity/--param``，缺参/非法时给出可直接照做的错误。

    这两个参数故意不交给 argparse 的 ``required=True``：argparse 缺参只会以
    退出码 2 打印 usage，模型拿到的是"怎么用"而不是"下一步该查什么"。在这里
    抛 ``ValueError``，由 :func:`run` 统一转成 ``bad_input`` 信封。
    """
    cmd = getattr(args, "cmd", "profile")
    missing = [f"--{name}" for name in ("entity", "param")
               if not str(getattr(args, name, "") or "").strip()]
    if missing:
        raise ValueError(
            f"{cmd} 缺少必填参数：{'、'.join(missing)}；"
            "先用 devices --code/--uid 查子表名、metrics --json 选测点列，"
            f"例如 devices --code EAU103FAN061_MA1，再 {cmd} "
            "--entity d_ed01_pe201pp101 --param temp_c --day YYYY-MM-DD")
    try:
        entity = _entity(args.entity)
    except jac_ts.TDengineError as exc:
        raise ValueError(
            f"{exc}；子表名形如 d_ed01_pe201pp101，先用 matrix --json 查可选值") from None
    return entity, _param(args.param)


def _ms(text: Any, *, end_of_day: bool = False) -> int:
    """ISO 字符串 → 毫秒（本地墙钟，与 :func:`jac_ts.td_day` 同口径）。"""
    dt = datetime.fromisoformat(str(text).strip().replace("Z", "").replace("/", "-"))
    base = jac_ts.td_day(str(dt.date()))
    ms = base + (dt.hour * 3600 + dt.minute * 60 + dt.second) * 1000 \
        + dt.microsecond // 1000
    if end_of_day and (dt.hour, dt.minute, dt.second, dt.microsecond) == (0, 0, 0, 0):
        ms += DAY_MS - 1
    return ms


def _window(args: argparse.Namespace) -> tuple[int, int]:
    """``--day/--start/--stop/--days`` → ``(start_ms, stop_ms)``（闭区间）。"""
    data_start, data_end = _data_window()
    day_arg = getattr(args, "day", None)
    start_arg = getattr(args, "start", None)
    stop_arg = getattr(args, "stop", None)
    days = int(getattr(args, "days", 0) or 0)

    if day_arg and (start_arg or stop_arg or days > 0):
        raise ValueError(
            "--day 与 --start/--stop/--days 只能选一种："
            f"已给 --day {day_arg!r}，请去掉其他时间窗参数")

    if day_arg:
        dt = datetime.fromisoformat(
            str(day_arg).strip().replace("Z", "").replace("/", "-"))
        if (dt.hour, dt.minute, dt.second, dt.microsecond) != (0, 0, 0, 0):
            raise ValueError(
                f"--day 只收自然日（如 2026-01-01），收到 {day_arg!r}；"
                "要精确到时分秒请用 --start/--stop")
        start = _ms(day_arg)
        stop = _ms(day_arg, end_of_day=True)
    elif start_arg or stop_arg:
        start = _ms(start_arg) if start_arg else data_start
        stop = _ms(stop_arg, end_of_day=True) if stop_arg else data_end
    elif days > 0:
        stop = data_end
        start = max(data_start, stop - days * DAY_MS + 1)
    else:
        start, stop = data_end - DAY_MS + 1, data_end

    if stop < start:
        raise ValueError(f"时间窗反了：start={start} > stop={stop}（都是毫秒时间戳）")
    return start, stop


def _fmt(ms: int | None) -> str | None:
    """毫秒 → 本地 ``YYYY-MM-DD HH:mm:ss``。"""
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def _values(sql_rows: list[dict[str, Any]], key: str = "v") -> list[float]:
    """取出数值列，空值丢掉。"""
    out: list[float] = []
    for row in sql_rows:
        raw = row.get(key)
        if raw is None:
            continue
        try:
            out.append(float(raw))
        except (TypeError, ValueError):
            continue
    return out


def _fetch_series(entity: str, param: str, window: tuple[int, int],
                  *, running_only: bool = False, limit: int | None = None
                  ) -> list[dict[str, Any]]:
    """原始读数 ``[{ts, value}]``（不含 NULL，按时间升序）。"""
    where = [f"tbname = '{entity}'", jac_ts.td_ts_clause(*window),
             f"{param} IS NOT NULL"]
    if running_only:
        where.append("run_state = 1")
    tail = f" LIMIT {int(limit)}" if limit else ""
    sql = (f"SELECT ts, {param} AS v FROM {_table()} "
           f"WHERE {' AND '.join(w for w in where if w)} ORDER BY ts{tail}")
    return [{"ts": jac_ts.td_parse_ts(r.get("ts")), "value": r.get("v")}
            for r in jac_ts.td_query(sql)]


def _state_counts(entity: str, window: tuple[int, int]) -> dict[str, int]:
    """窗口内 ``run_state`` 分布（1 运行 / 0 停机）。"""
    sql = (f"SELECT run_state, COUNT(*) AS n FROM {_table()} "
           f"WHERE tbname = '{entity}' AND {jac_ts.td_ts_clause(*window)} "
           f"GROUP BY run_state")
    out: dict[str, int] = {}
    for row in jac_ts.td_query(sql):
        out[f"run_state={row.get('run_state')}"] = int(row.get("n") or 0)
    return out


def _subtable_areas() -> dict[str, str]:
    """``子表名 → 区域名``（一次聚合拿全，100 行）。"""
    sql = (f"SELECT tbname, area_name, COUNT(*) AS n FROM {_table()} "
           f"GROUP BY tbname, area_name")
    out: dict[str, str] = {}
    for row in jac_ts.td_query(sql):
        name = row.get("tbname")
        if name:
            out[str(name)] = str(row.get("area_name") or "")
    return out


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def cmd_supertables(_args: argparse.Namespace) -> dict[str, Any]:
    """5 张超级表的规模与列结构。"""
    out: list[dict[str, Any]] = []
    for key in jac_ts.TD_TABLES:
        table = _table(key)
        db, stable = table.split(".")
        item: dict[str, Any] = {"key": key, "table": table, "stable": stable,
                                "database": db}
        try:
            rows = jac_ts.td_query(f"SELECT COUNT(*) AS n FROM {table}")
            item["rows"] = int(rows[0].get("n") or 0) if rows else 0
            span = jac_ts.td_query(
                f"SELECT MIN(ts) AS a, MAX(ts) AS b FROM {table}")
            item["first"] = _fmt(jac_ts.td_parse_ts(span[0].get("a"))) if span else None
            item["last"] = _fmt(jac_ts.td_parse_ts(span[0].get("b"))) if span else None
            subs = jac_ts.td_query(
                "SELECT COUNT(*) AS n FROM information_schema.ins_tables "
                f"WHERE db_name = '{db}' AND stable_name = '{stable}'")
            item["subtables"] = int(subs[0].get("n") or 0) if subs else 0
            cols = jac_ts.td_query(f"DESCRIBE {table}")
            item["columns"] = [str(r.get("field")) for r in cols
                               if str(r.get("note") or "") != "TAG"]
            item["tags"] = [str(r.get("field")) for r in cols
                            if str(r.get("note") or "") == "TAG"]
            item["empty"] = item["rows"] == 0
        except jac_ts.TDengineError as exc:  # 单表出错不拖垮整张清单
            item["error"] = str(exc)
        out.append(item)
    return jac_cli.ok({
        "database": jac_ts.td_config()["database"],
        "supertables": out,
        "count": len(out),
        "with_data": [x["key"] for x in out if x.get("rows")],
        "caveats": CAVEATS,
    })


def cmd_metrics(_args: argparse.Namespace) -> dict[str, Any]:
    """8 个测点列：单位、中文名、有读数的设备数。"""
    out: list[dict[str, Any]] = []
    for col, (unit, label) in METRICS.items():
        # ⚠ TDengine 的 ``COUNT(DISTINCT tbname)`` 不生效（返回近行数量级，
        # 实测 100 张子表给出 1445）—— 只能 ``GROUP BY tbname`` 后自己数。
        rows = jac_ts.td_query(
            f"SELECT COUNT({col}) AS n FROM {_table()} GROUP BY tbname")
        readings = sum(int(r.get("n") or 0) for r in rows)
        live = sum(1 for r in rows if int(r.get("n") or 0) > 0)
        out.append({
            "param": col,
            "code": next((c for c, name in METRIC_CODES.items() if name == col), ""),
            "label": label,
            "unit": unit,
            "readings": readings,
            "subtables": live,
            "all_null": readings == 0 or col in EMPTY_COLUMNS,
        })
    return jac_cli.ok({
        "table": _table(),
        "metrics": out,
        "series": sum(m["subtables"] for m in out),
        "note": "param 传的是**列名**（如 temp_c），不是业务参数码（如 P-TMP）",
    })


def cmd_devices(args: argparse.Namespace) -> dict[str, Any]:
    """设备台账：子表名 / uid / device_code / 区域 / 系统（不连库，读字典）。"""
    code = (getattr(args, "code", None) or "").strip()
    uid = (getattr(args, "uid", None) or "").replace("|", "/").strip()
    area = (getattr(args, "area", None) or "").strip()
    limit = max(1, int(getattr(args, "limit", 50) or 50))

    rows: list[dict[str, Any]] = []
    for sub, item in jac_dict.equipment().items():
        if not isinstance(item, dict):
            continue
        row = {
            "tbname": sub,
            "uid": str(item.get("physical_key") or "").replace("|", "/"),
            "device_code": item.get("device_code"),
            "device_name": item.get("device_name"),
            "device_type": item.get("device_type"),
            "device_class": item.get("device_class"),
            "area_code": item.get("area_code"),
            "area_name": item.get("area_name"),
            "system_code": item.get("system_code"),
        }
        if code and str(row["device_code"] or "") != code:
            continue
        if uid and row["uid"] != uid:
            continue
        if area and area not in f"{row['area_name'] or ''} {row['area_code'] or ''}":
            continue
        rows.append(row)

    if not rows:
        raise ValueError(
            "没有匹配设备；--code 示例 EAU103FAN061_MA1，--uid 示例 "
            "SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1")
    rows.sort(key=lambda r: (str(r["area_code"] or ""), str(r["system_code"] or ""),
                             str(r["tbname"] or "")))
    total = len(rows)
    shown = rows[:limit]
    return jac_cli.ok({
        "devices": shown,
        "count": len(shown),
        "total": total,
        "truncated": total > len(shown),
        "note": "device_code 可能跨区域复用；命中多张子表时用 uid/tbname 区分",
    })


def cmd_matrix(args: argparse.Namespace) -> dict[str, Any]:
    """区域 × 测点的覆盖矩阵（每个格子是"有读数的子表数"）。"""
    areas = _subtable_areas()
    area_filter = (getattr(args, "area", None) or "").strip()
    if area_filter:
        areas = {k: v for k, v in areas.items() if area_filter in v}
        if not areas:
            raise ValueError(f"没有区域名包含 {area_filter!r}；区域值见 supertables")

    grid: dict[str, dict[str, int]] = {a: {} for a in set(areas.values())}
    live: dict[str, int] = {}
    for col in METRICS:
        rows = jac_ts.td_query(
            f"SELECT tbname, COUNT({col}) AS n FROM {_table()} GROUP BY tbname")
        n = 0
        for row in rows:
            name = str(row.get("tbname") or "")
            if name not in areas or int(row.get("n") or 0) <= 0:
                continue
            n += 1
            area = areas[name]
            grid[area][col] = grid[area].get(col, 0) + 1
        live[col] = n

    rows_out = [
        {"area": area,
         "subtables": sum(1 for a in areas.values() if a == area),
         "live": {col: grid[area].get(col, 0) for col in METRICS}}
        for area in sorted(grid)
    ]
    return jac_cli.ok({
        "table": _table(),
        "params": list(METRICS),
        "areas": rows_out,
        "live_by_param": live,
        "live_series": sum(live.values()),
        "note": "格子里的数 = 该区域里有该测点读数的子表数；0 表示该列在这些设备上全 NULL",
    })


def cmd_profile(args: argparse.Namespace) -> dict[str, Any]:
    """单曲线画像：描述统计 + 趋势 + 停机占比。"""
    entity, param = _curve(args)
    window = _window(args)
    samples = _fetch_series(entity, param, window,
                            running_only=getattr(args, "running_only", False))
    vals = [float(s["value"]) for s in samples if s["value"] is not None]
    stats = jac_stats.describe(vals)
    unit, label = METRICS[param]

    trend: dict[str, Any] = {"direction": "unknown", "slope_per_day": None,
                             "r2": None}
    if len(samples) >= 3:
        xs = [float(s["ts"]) / DAY_MS for s in samples if s["ts"] is not None]
        ys = [float(s["value"]) for s in samples if s["ts"] is not None]
        fit = jac_stats.linear_fit(xs, ys)
        trend = {
            "direction": jac_stats.trend_direction(ys),
            "slope_per_day": fit.get("slope"),
            "r2": fit.get("r2"),
            "reason": fit.get("reason"),
        }

    states = _state_counts(entity, window)
    total_rows = sum(states.values())
    idle = states.get("run_state=0", 0)
    notes = []
    if not vals:
        notes.append(f"{param} 在窗口内没有读数（该列可能全 NULL，或时间窗不在数据范围内）")
    if param in EMPTY_COLUMNS:
        notes.append(f"{param} 是空列：整列 NULL，任何统计量都没有意义")
    if trend.get("r2") is not None and trend["r2"] < 0.3:
        notes.append(f"R²={trend['r2']} < 0.3：只能说『看不出趋势』，不能说『平稳』")
    if idle:
        notes.append(f"{idle}/{total_rows} 行处于 run_state=0 停机，未剔除时会把极值拉偏"
                     "（加 --running-only 只看生产样本）")

    return jac_cli.ok({
        "entity": entity,
        "param": param,
        "label": label,
        "unit": unit,
        "window": {"start": _fmt(window[0]), "stop": _fmt(window[1])},
        "stats": stats,
        "trend": trend,
        "run_state": states,
        "running_only": bool(getattr(args, "running_only", False)),
        "notes": notes,
    })


def cmd_series(args: argparse.Namespace) -> dict[str, Any]:
    """原始序列，或 ``--every`` 秒的服务端降采样。"""
    entity, param = _curve(args)
    window = _window(args)
    every = int(getattr(args, "every", 0) or 0)
    if every > 0:
        where = f"tbname = '{entity}' AND {jac_ts.td_ts_clause(*window)}"
        sql = (f"SELECT _wstart AS ts, AVG({param}) AS v FROM {_table()} "
               f"WHERE {where} {jac_ts.td_interval_clause(every)}")
        rows = [{"ts": jac_ts.td_parse_ts(r.get("ts")), "value": r.get("v")}
                for r in jac_ts.td_query(sql)]
        mode = f"interval({every}s)"
    else:
        rows = _fetch_series(entity, param, window,
                             limit=int(getattr(args, "max_points", 0) or 0) or None)
        mode = "raw"

    unit, label = METRICS[param]
    return jac_cli.ok({
        "entity": entity,
        "param": param,
        "label": label,
        "unit": unit,
        "window": {"start": _fmt(window[0]), "stop": _fmt(window[1])},
        "mode": mode,
        "n": len(rows),
        "points": [{"ts": r["ts"], "at": _fmt(r["ts"]), "value": r["value"]}
                   for r in rows],
    })


def cmd_agg(args: argparse.Namespace) -> dict[str, Any]:
    """全样本 vs 生产样本（run_state=1）的极值对照。"""
    entity, param = _curve(args)
    window = _window(args)
    all_vals = [float(s["value"]) for s in _fetch_series(entity, param, window)
                if s["value"] is not None]
    run_vals = [float(s["value"]) for s in _fetch_series(entity, param, window,
                                                         running_only=True)
                if s["value"] is not None]
    unit, label = METRICS[param]

    def _pack(vals: list[float]) -> dict[str, Any]:
        desc = jac_stats.describe(vals)
        return {"n": desc["n"], "min": desc["min"], "max": desc["max"],
                "mean": desc["mean"], "sd": desc["sigma_overall"],
                "p50": desc["median"], "p95": desc["p95"], "cv": desc["cv"]}

    info = _pack(all_vals)
    prod = _pack(run_vals)
    delta = None
    if info["min"] is not None and prod["min"] is not None:
        delta = {
            "min": round(prod["min"] - info["min"], 4),
            "max": round(prod["max"] - info["max"], 4),
        }
    notes = []
    if prod["n"] == 0:
        notes.append("生产样本为 0：该曲线在整个窗口内都是 run_state=0（停机）")
    elif info["n"] and prod["n"] < info["n"]:
        notes.append(f"生产样本占 {prod['n'] / info['n'] * 100:.1f}%："
                     "报极值/波动时必须写清用的是哪一套")
    return jac_cli.ok({
        "entity": entity,
        "param": param,
        "label": label,
        "unit": unit,
        "window": {"start": _fmt(window[0]), "stop": _fmt(window[1])},
        "all_samples": info,
        "production_samples": prod,
        "delta_production_minus_all": delta,
        "notes": notes,
    })


def cmd_quality(args: argparse.Namespace) -> dict[str, Any]:
    """数据可用性：缺测率、停机占比、恒定值、滞后。"""
    entity, param = _curve(args)
    window = _window(args)
    clause = jac_ts.td_ts_clause(*window)
    row = jac_ts.td_query(
        f"SELECT COUNT(*) AS rows_n, COUNT({param}) AS v_n, "
        f"MIN(ts) AS a, MAX(ts) AS b FROM {_table()} "
        f"WHERE tbname = '{entity}' AND {clause}")[0]
    rows_n = int(row.get("rows_n") or 0)
    v_n = int(row.get("v_n") or 0)
    first = jac_ts.td_parse_ts(row.get("a"))
    last = jac_ts.td_parse_ts(row.get("b"))

    states = _state_counts(entity, window)
    total_states = sum(states.values())
    idle_pct = round(states.get("run_state=0", 0) / total_states * 100, 2) \
        if total_states else None

    distinct = jac_ts.td_query(
        f"SELECT COUNT(DISTINCT {param}) AS n FROM {_table()} "
        f"WHERE tbname = '{entity}' AND {clause}")[0]
    distinct_n = int(distinct.get("n") or 0)

    dataset_end = _data_window()[1]
    lag_h = round((dataset_end - last) / 3_600_000, 2) if last else None

    blockers: list[str] = []
    warnings: list[str] = []
    if rows_n == 0:
        blockers.append("窗口内没有任何行：时间窗不在当前实际数据覆盖范围内（先查 MIN(ts)/MAX(ts)）")
    elif v_n == 0:
        blockers.append(f"{param} 整列 NULL（空列），这条曲线不可用")
    else:
        missing = round((rows_n - v_n) / rows_n * 100, 2)
        if missing > 0:
            warnings.append(f"缺测 {missing}%（该列为 NULL 的行被跳过）")
        if distinct_n <= 1:
            blockers.append(f"{param} 只有 {distinct_n} 个不同取值：恒定值，算不出能力")
        if idle_pct is not None and idle_pct > 0:
            warnings.append(f"{idle_pct}% 的行是 run_state=0 停机，极值/波动会被拉偏")
        if lag_h is not None and lag_h > 1:
            warnings.append(f"末次读数比数据末日晚 {lag_h} 小时（非 1 分钟粒度）")

    return jac_cli.ok({
        "entity": entity,
        "param": param,
        "window": {"start": _fmt(window[0]), "stop": _fmt(window[1])},
        "rows": rows_n,
        "readings": v_n,
        "missing_pct": round((rows_n - v_n) / rows_n * 100, 2) if rows_n else None,
        "distinct_values": distinct_n,
        "constant": distinct_n <= 1,
        "run_state": states,
        "idle_pct": idle_pct,
        "first": _fmt(first),
        "last": _fmt(last),
        "lag_hours": lag_h,
        # ``ok`` 只表示「这条曲线能不能用」；停机占比高是设备常态（备用风机
        # 本来就一半时间待机），不能因此判不可用 —— 放进 warnings 里面提。
        "ok": not blockers,
        "blockers": blockers,
        "warnings": warnings,
    })


def cmd_sql(args: argparse.Namespace) -> dict[str, Any]:
    """只读 SQL 直查（拒绝多语句与写操作）。"""
    sql = (getattr(args, "query", None) or "").strip().rstrip(";").strip()
    if not sql:
        raise ValueError("--query 不能为空")
    low = sql.lower()
    if ";" in sql:
        raise PermissionError("只允许单条语句：去掉分号后的第二条 SQL")
    if not low.startswith(_READONLY_STARTS):
        raise PermissionError(
            f"只允许以 {'/'.join(s.upper() for s in _READONLY_STARTS[:3])} 开头的查询，"
            f"收到：{sql[:40]!r}")
    for word in _WRITE_WORDS:
        if word in low:
            raise PermissionError(f"只读技能：SQL 里不允许出现 {word.upper()}")
    rows = jac_ts.td_query(sql)
    limit = int(getattr(args, "limit", 50) or 50)
    return jac_cli.ok({
        "sql": sql,
        "rows": len(rows),
        "truncated": len(rows) > limit,
        "data": rows[:limit],
        "note": "时间列是 ISO 字符串；比较 MySQL 的 ts 前先用 td_parse_ts 归一",
    })


def cmd_check(_args: argparse.Namespace) -> dict[str, Any]:
    """口径自检：库/表在不在、数据规模对不对、空表是否如实报空。"""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    found: list[str] = []
    for db in sorted(set(jac_ts.TD_TABLEDB.values())):
        try:
            for row in jac_ts.td_query(f"SHOW {db}.STABLES"):
                name = str(row.get("stable_name"))
                if name in jac_ts.TD_TABLES.values():
                    found.append(f"{db}.{name}")
        except jac_ts.TDengineError as exc:
            add(f"库 {db} 可访问", False, str(exc))
    expected = [f"{jac_ts.TD_TABLEDB[k]}.{v}" for k, v in jac_ts.TD_TABLES.items()]
    add(f"{EXPECTED_SUPERTABLES} 张超级表（分布在 3 个库）",
        sorted(found) == sorted(expected),
        "、".join(sorted(found)) or "（无）")

    try:
        # ⚠ 不要把跨行表达式放进 f-string 的 {} 里：Python 3.11 会报
        # "unterminated string literal"（PEP 701 是 3.12 才允许）
        rows = jac_ts.td_query(f"SELECT COUNT(*) AS n FROM {_table()}")
        n = int(rows[0].get("n") or 0) if rows else 0
        start_ms, end_ms = _data_window()
        add(f"设备宽表当前数据窗口（{_fmt(start_ms)} ~ {_fmt(end_ms)}）有 {EXPECTED_ROWS:,} 行",
            n == EXPECTED_ROWS, f"{n:,} 行")
    except jac_ts.TDengineError as exc:
        add("设备宽表可取数", False, str(exc))

    live = 0
    for col in METRICS:
        rows = jac_ts.td_query(
            f"SELECT COUNT({col}) AS n FROM {_table()} GROUP BY tbname")
        live += sum(1 for r in rows if int(r.get("n") or 0) > 0)
    add(f"{EXPECTED_SERIES} 条有效序列（子表 × 测点）", live == EXPECTED_SERIES,
        f"{live} 条")

    empties = []
    for col in EMPTY_COLUMNS:
        rows = jac_ts.td_query(f"SELECT COUNT({col}) AS n FROM {_table()}")
        if int(rows[0].get("n") or 0) == 0:
            empties.append(col)
    add(f"空列如实为 NULL（{len(EMPTY_COLUMNS)} 列）",
        len(empties) == len(EMPTY_COLUMNS), "、".join(empties) or "（没有空列）")

    states = jac_ts.td_query(
        f"SELECT run_state, COUNT(*) AS n FROM {_table()} GROUP BY run_state")
    domains = sorted(int(r.get("run_state")) for r in states if r.get("run_state") is not None)
    add("run_state 取值域 = {0,1}", domains == [0, 1], f"{domains}")

    for key in ("env", "alarm"):
        rows = jac_ts.td_query(f"SELECT COUNT(*) AS n FROM {_table(key)}")
        n = int(rows[0].get("n") or 0) if rows else 0
        add(f"{_table(key)} 为空的要如实报空", n == 0,
            f"{n:,} 行" if n else "0 行（建模预期，不是故障）")

    failed = [c for c in checks if not c["ok"]]
    return jac_cli.ok({
        "checks": checks,
        "passed": len(checks) - len(failed),
        "failed": len(failed),
        "verdict": "ok" if not failed else "mismatch",
        "caveats": CAVEATS,
    })


_HANDLERS = {
    "supertables": cmd_supertables,
    "metrics": cmd_metrics,
    "devices": cmd_devices,
    "matrix": cmd_matrix,
    "profile": cmd_profile,
    "series": cmd_series,
    "agg": cmd_agg,
    "quality": cmd_quality,
    "sql": cmd_sql,
    "check": cmd_check,
}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _window_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--day",
                   help="自然日，如 2026-01-01（当天 00:00:00 ~ 23:59:59.999）；"
                        "不能与 --start/--stop/--days 同用")
    p.add_argument("--start", help="起（ISO，如 2026-01-01 或 2026-01-01T06:00:00）")
    p.add_argument("--stop", help="止（ISO；只写日期时自动补到 23:59:59.999）")


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser("TDengine 时序库（paint_ts）探查与口径聚合",
                             with_common=False)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common() -> argparse.ArgumentParser:
        # ⚠ 每个子命令都要新调一次，不能共享同一个实例
        return jac_cli.common_parent()

    sub.add_parser("supertables", parents=[common()],
                   help="5 张超级表的规模与列结构")
    sub.add_parser("metrics", parents=[common()],
                   help="8 个测点列的单位/读数（列名 ≠ 业务参数码）")

    p = sub.add_parser("devices", parents=[common()],
                       help="设备台账：子表名/uid/device_code（不连库）")
    p.add_argument("--code", help="按 device_code 精确过滤（可能命中多张子表）")
    p.add_argument("--uid", help="按 区域/系统/设备 uid 精确过滤（/ 或 | 分隔）")
    p.add_argument("--area", help="按区域名/区域码子串过滤")

    p = sub.add_parser("matrix", parents=[common()], help="区域 × 测点覆盖矩阵")
    p.add_argument("--area", help="按区域名过滤（子串匹配）")

    p = sub.add_parser("profile", parents=[common()], help="单曲线画像（统计+趋势）")
    p.add_argument("--entity", help="子表名（必填），如 d_ed01_pe201pp101")
    p.add_argument("--param", help="测点列名（必填），如 temp_c")
    p.add_argument("--running-only", action="store_true",
                   help="只统计 run_state=1 的生产样本")
    _window_args(p)

    p = sub.add_parser("series", parents=[common()], help="原始/降采样序列")
    p.add_argument("--entity", help="子表名（必填）")
    p.add_argument("--param", help="测点列名（必填）")
    p.add_argument("--every", type=int, default=0,
                   help="降采样秒数（如 3600 = 每小时均值）；0 = 原始点")
    # ⚠ 不能叫 --limit：common_parent() 已经定义了 --limit（结果条数）
    p.add_argument("--max-points", type=int, default=0,
                   help="原始点条数上限；0 = 不限制（数据量大时注意返回体积）")
    _window_args(p)

    p = sub.add_parser("agg", parents=[common()], help="全样本 vs 生产样本极值对照")
    p.add_argument("--entity", help="子表名（必填）")
    p.add_argument("--param", help="测点列名（必填）")
    _window_args(p)

    p = sub.add_parser("quality", parents=[common()], help="缺测率/停机/恒定值/滞后")
    p.add_argument("--entity", help="子表名（必填）")
    p.add_argument("--param", help="测点列名（必填）")
    _window_args(p)

    p = sub.add_parser("sql", parents=[common()], help="只读 SQL 直查")
    p.add_argument("--query", required=True,
                   help="单条 SELECT/SHOW/DESCRIBE；拒绝写操作与多语句")

    sub.add_parser("check", parents=[common()], help="口径自检")
    return ap


def _td_error(exc: jac_ts.TDengineError) -> dict[str, Any]:
    """TDengine 异常 → 带「实际目标」的错误信封。

    诊断命令必须用 ``td_config()`` 解析出的地址，不能写死 ``127.0.0.1``：
    同一个技能在 test 连本机、在 prod 连 10.120.35.182，写死会把人带偏。
    """
    try:
        cfg = jac_ts.td_config()
        url = str(cfg.get("url") or "").rstrip("/")
        database = str(cfg.get("database") or "")
    except Exception:  # noqa: BLE001 —— 诊断信息失败不能盖住原始错误
        url, database = "", ""
    target = f"{url}，库 {database}" if url else "（目标地址解析失败）"
    curl = f"curl -u <user>:<password> {url or '<tdengine-url>'}/rest/sql"
    text = str(exc)

    # 9731 = Table does not exist：网络/认证都通了，缺的是目标库里的超级表。
    # 此时再提示「确认 taosd 在跑」会把方向带错。
    if "code=9731" in text:
        return jac_cli.fail(
            f"TDengine 缺表：{text}（实际目标 {target}）",
            kind="table_missing",
            hint=f"{curl} -d 'SHOW {database or 'paint_ts'}.STABLES'；"
                 "演示库只在 test 环境初始化，"
                 "其他环境要先跑 poc_demo_data/scripts/load_tdengine.py --env <env>")
    return jac_cli.fail(
        f"TDengine 取数失败：{text}（实际目标 {target}）",
        kind="store_unavailable",
        hint=f"确认目标 TDengine 可达、账号可用：{curl} -d 'SHOW DATABASES'")


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    try:
        return handler(args)
    except jac_ts.TDengineError as exc:
        return _td_error(exc)
    except PermissionError as exc:
        return jac_cli.fail(str(exc), kind="forbidden_write",
                            hint="本技能只读；改写成 SELECT 再试")
    except (ValueError, KeyError) as exc:
        return jac_cli.fail(f"{type(exc).__name__}: {exc}", kind="bad_input",
                            hint="设备用 devices --code/--uid 查子表名，"
                                 "测点列用 metrics --json 确认（子表名形如 d_ed01_pe201pp101）")
    except Exception as exc:  # noqa: BLE001 —— 兜底，绝不把 traceback 泄给模型
        return jac_cli.fail(f"{type(exc).__name__}: {exc}", kind="internal",
                            hint="换一种问法，或先跑 check 子命令自检")


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
