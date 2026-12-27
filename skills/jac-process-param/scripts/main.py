"""江淮涂装车间过程参数台账（TDengine 宽表口径）。

TDengine 里 **一个测点就是一列**，不是一行。所以本技能的"参数清单"是
`paint_ts.st_equip_metric` 的 8 个测点列：六测点
UNB/VIB/BRG/TMP/CUR/SPD 对应 `unbalance_um` / `vib_mm_s` /
`bearing_index` / `temp_c` / `current_a` / `speed_rpm`，另两列
`bearing_temp_c` / `voltage_v` 是恒 NULL 的辅助列。

六个子命令：

| 子命令 | 回答什么 |
|---|---|
| ``profile``  | 8 个测点列的台账：业务码、多少台设备有、多少条非空读数、均值/极值/变异系数 |
| ``coverage`` | 测点 × 设备矩阵，并按区域（17 个 ``area_name``）与设备类型（FAN/PUMP）归集 |
| ``alarm``    | ``st_alarm_event`` 是否为空、``run_state`` / ``quality`` 分布 |
| ``window``   | 本地小时直方图与 A/B 班次归集（TDengine 的 ``ts`` 已经是本地墙钟，不需要时区换算） |
| ``link``     | ``temp_c`` 的**双语义**（随 ``system_kind`` 变量程）与离群设备 |
| ``check``    | PARA-01 ~ PARA-07 七条口径断言 |

**数据覆盖范围与每日行数以实时查询为准**（当前样本单日 144,000 行 = 100 子表 × 1440 分钟）。
未指定 ``--day`` 时默认取设备宽表最新一个有数据的自然日；问其它日期返回 0 行是
数据范围问题，不是故障。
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
import statistics  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402

import jac_cli  # noqa: E402
import jac_ts  # noqa: E402

# --------------------------------------------------------------------------
# 口径常量（当前演示数据实测基线；默认日期按实时数据动态取值）
# --------------------------------------------------------------------------
DAY_MS = 86_400_000
_DEFAULT_DAY_CACHE: str | None = None

EXPECTED_TABLES = 5                    # 5 张超级表，分布在 3 个库
EXPECTED_SUBTABLES = 100               # st_equip_metric 的子表数
EXPECTED_ROWS = 144_000                # 100 × 1440
EXPECTED_SERIES = 637                  # 全部测点列 × 有该列的设备数（单日）
EXPECTED_READINGS = 873_600            # 非空读数总数（单日）

#: 每个测点列的 (单位, 中文名)。顺序 = 宽表列序，也是所有报告的顺序。
METRICS = dict(jac_ts.TD_METRIC_COLUMNS)

#: 六测点业务码 → 宽表列名（BRG 用补充的 bearing_temp_c；bearing_index 单独用 BRG_INDEX）。
METRIC_CODES = {
    "TMP": "temp_c", "VIB": "vib_mm_s", "BRG": "bearing_temp_c",
    "BRG_INDEX": "bearing_index", "SPD": "speed_rpm",
    "CUR": "current_a", "UNB": "unbalance_um",
}

#: 有数据时应该有多少台设备带这个测点（0 = 该列全 NULL）
EXPECTED_SERIES_BY_COLUMN = {
    "temp_c": 87,
    "bearing_index": 93,
    "bearing_temp_c": 100,
    "speed_rpm": 89,
    "vib_mm_s": 91,
    "unbalance_um": 91,
    "current_a": 86,
    "voltage_v": 0,
}

#: 永远 NULL 的列 —— 造数时就留空了，不是采集故障
EMPTY_COLUMNS = ("voltage_v",)

EXPECTED_RUN_STATE = {"0": 48_000, "1": 96_000}
EXPECTED_QUALITY = {"0": 10_080, "2": 133_920}

#: 生产班次（本地墙钟，单位分钟）。TDengine 的 ts 就是本地时间，不需要 +8。
SHIFTS = (("A", 360, 840), ("break", 840, 870), ("B", 870, 1350))  # [start, end)

OUTLIER_RATIO = 0.10                   # 设备均值偏离所属组均值超过 10% 视为离群


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _table() -> str:
    return jac_ts.td_table("equip")


def _default_day() -> str:
    """未传 ``--day`` 时，实时取设备宽表最新一条样本的本地自然日。"""
    global _DEFAULT_DAY_CACHE
    if _DEFAULT_DAY_CACHE:
        return _DEFAULT_DAY_CACHE
    try:
        rows = jac_ts.td_query(
            f"SELECT MAX(ts) AS b FROM {_table()}")
        if rows:
            last = jac_ts.td_parse_ts(rows[0].get("b"))
            if last is not None:
                from datetime import datetime  # noqa: PLC0415
                _DEFAULT_DAY_CACHE = datetime.fromtimestamp(last / 1000).date().isoformat()
                return _DEFAULT_DAY_CACHE
    except Exception:  # noqa: BLE001 - 取不到时的兑底
        pass
    from datetime import date  # noqa: PLC0415
    _DEFAULT_DAY_CACHE = date.today().isoformat()
    return _DEFAULT_DAY_CACHE


def _day(args) -> str:
    """解析请求的自然日；缺省为实时数据最新一天。"""
    return getattr(args, "day", None) or _default_day()


def _day_window(args) -> tuple[int, int]:
    """``--day`` → (当日 00:00:00.000, 当日 23:59:59.999) 的毫秒区间。"""
    start = jac_ts.td_day(_day(args))
    return start, start + DAY_MS - 1


def _clause(args) -> str:
    start, stop = _day_window(args)
    return jac_ts.td_ts_clause(start, stop)


def _fmt_ms(ms: int) -> str:
    from datetime import datetime  # noqa: PLC0415 —— 只有格式化时才要

    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def _r(value, digits: int = 3):
    return None if value is None else round(float(value), digits)


def _shift_of_minute(minute_of_day: int) -> str:
    for name, lo, hi in SHIFTS:
        if lo <= minute_of_day < hi:
            return name
    return "off"


def _column_stats(column: str, clause: str, *, running_only: bool = False) -> dict:
    """一个测点列在整表上的覆盖与量程。"""
    cond = f"{column} IS NOT NULL"
    if running_only:
        cond += " AND run_state = 1"
    row = jac_ts.td_query(
        f"SELECT COUNT({column}) AS n, MIN({column}) AS mn, MAX({column}) AS mx,"
        f" AVG({column}) AS av, STDDEV({column}) AS sd"
        f" FROM {_table()} WHERE {clause} AND {cond}"
    )[0]
    # 这一列有多少台设备真正有数据：必须 GROUP BY tbname 再数行，
    # COUNT(DISTINCT tbname) 在 TDengine 上会返回错值（实测 1445 而非 100）
    series = jac_ts.td_query(
        f"SELECT tbname, COUNT({column}) AS n FROM {_table()}"
        f" WHERE {clause} AND {cond} GROUP BY tbname"
    )
    unit, label = METRICS.get(column, ("", column))
    n = int(row.get("n") or 0)
    mean = row.get("av")
    return {
        "column": column,
        "metric_code": next((c for c, name in METRIC_CODES.items() if name == column), ""),
        "param_name": label,
        "unit": unit,
        "n_series": sum(1 for s in series if int(s.get("n") or 0) > 0),
        "n_points": n,
        "n_points_running": None,
        "mean": _r(mean),
        "min": _r(row.get("mn"), 2),
        "max": _r(row.get("mx"), 2),
        "stdev": _r(row.get("sd")),
        "cv": (_r(float(row.get("sd")) / float(mean), 4)
               if mean and row.get("sd") is not None else None),
    }


# --------------------------------------------------------------------------
# profile
# --------------------------------------------------------------------------
def _profile_data(args) -> dict:
    clause = _clause(args)
    running_only = bool(getattr(args, "running_only", False))
    params = []
    for column in METRICS:
        st = _column_stats(column, clause, running_only=running_only)
        if not running_only:
            # 同时给一份"只算生产样本"的读数个数，方便区分停机样本
            r = jac_ts.td_query(
                f"SELECT COUNT({column}) AS n FROM {_table()}"
                f" WHERE {clause} AND {column} IS NOT NULL AND run_state = 1"
            )[0]
            st["n_points_running"] = int(r.get("n") or 0)
        params.append(st)

    covered = [p for p in params if p["n_series"] > 0]
    return jac_cli.ok({
        "day": _day(args),
        "window": [_fmt_ms(m) for m in _day_window(args)],
        "table": _table(),
        "running_only": running_only,
        "n_columns": len(params),
        "n_columns_with_data": len(covered),
        "n_points": sum(p["n_points"] for p in params),
        "params": params,
        "empty_columns": [p["column"] for p in params if p["n_series"] == 0],
        "caveats": [
            "TDengine 是宽表：一行 = 一台设备一分钟，一个测点是一列，"
            "所以\"参数\"就是列名，没有 param_code",
            f"单日总读数是 {EXPECTED_READINGS:,}，不是 144,000 —— 144,000 是行数，"
            "每行最多 8 个测点，其中 voltage_v 恒 NULL",
            "停机时 unbalance_um 为 NULL（转速 0 测不出不平衡量），其余列仍有值但下降："
            "speed_rpm=0、vib≈0.15、current≈0.4、temp 降 12℃",
            "quality 不是质量判定，是\"轴承测点语义待确认\"的标记位",
        ],
    })


def _profile(args):
    return _profile_data(args)


# --------------------------------------------------------------------------
# coverage
# --------------------------------------------------------------------------
def _coverage_data(args) -> dict:
    clause = _clause(args)
    limit = max(1, int(getattr(args, "limit", 50) or 50))
    matrix = {}
    per_equipment = defaultdict(lambda: {"area_name": None, "device_type": None,
                                        "metrics": {}})
    for column in METRICS:
        rows = jac_ts.td_query(
            f"SELECT tbname, area_name, device_type, COUNT({column}) AS n"
            f" FROM {_table()} WHERE {clause} AND {column} IS NOT NULL"
            f" GROUP BY tbname, area_name, device_type"
        )
        for r in rows:
            n = int(r.get("n") or 0)
            if n <= 0:
                continue
            tb = r.get("tbname")
            matrix.setdefault(column, {})[tb] = n
            item = per_equipment[tb]
            item["area_name"] = r.get("area_name")
            item["device_type"] = r.get("device_type")
            item["metrics"][column] = n

    by_area = defaultdict(set)
    by_type = defaultdict(set)
    for tb, item in per_equipment.items():
        if item["area_name"]:
            by_area[item["area_name"]].add(tb)
        if item["device_type"]:
            by_type[item["device_type"]].add(tb)

    out = []
    for tb, item in sorted(per_equipment.items())[:limit]:
        out.append({"subtable": tb, "area_name": item["area_name"],
                    "device_type": item["device_type"],
                    "n_metrics": len(item["metrics"]),
                    "metrics": dict(sorted(item["metrics"].items()))})

    return jac_cli.ok({
        "day": _day(args),
        "n_metrics": len(matrix),
        "n_equipment": len(per_equipment),
        "matrix": {c: {tb: n for tb, n in sorted(v.items())} for c, v in matrix.items()},
        "per_equipment": out,
        "truncated": len(per_equipment) > len(out),
        "by_area": {k: len(v) for k, v in sorted(by_area.items())},
        "by_device_type": {k: len(v) for k, v in sorted(by_type.items())},
        "caveats": [
            "设备主键是子表名（如 d_hfmqs01_oe101fan001_ma1），不是 PE201PP101 "
            "这种业务编码；业务名称在 device_name / device_code 两个 tag 上",
            "device_code 在 100 台设备里只有 73 个不同值：有编码被多台设备复用，"
            "按 device_code 聚合会把不同设备合并",
            "17 个 area_name 里有 1 个带前导空格（' 中涂烘房'），按区域 join 前要 trim",
            "device_type 只有 FAN / PUMP 两种",
        ],
    })


def _coverage(args):
    return _coverage_data(args)


# --------------------------------------------------------------------------
# alarm
# --------------------------------------------------------------------------
def _alarm_data(args) -> dict:
    clause = _clause(args)
    alarm_table = jac_ts.td_table("alarm")
    env_table = jac_ts.td_table("env")
    try:
        n_alarm = int(jac_ts.td_query(
            f"SELECT COUNT(*) AS n FROM {alarm_table}")[0].get("n") or 0)
        alarm_codes = jac_ts.td_query(
            f"SELECT alarm_code, COUNT(*) AS n FROM {alarm_table}"
            f" GROUP BY alarm_code ORDER BY n DESC")
        alarm_levels = jac_ts.td_query(
            f"SELECT alarm_level, COUNT(*) AS n FROM {alarm_table} GROUP BY alarm_level")
    except jac_ts.TDengineError as exc:            # 表都可能不存在
        return jac_cli.fail(f"读 st_alarm_event 失败：{exc}", kind="store_error",
                            hint="确认 paint_ts.st_alarm_event 已在 00_create_ddl.sql 里建好")

    try:
        n_env = int(jac_ts.td_query(
            f"SELECT COUNT(*) AS n FROM {env_table}")[0].get("n") or 0)
    except jac_ts.TDengineError:
        n_env = None

    run_state = {str(r.get("run_state")): int(r.get("n") or 0) for r in jac_ts.td_query(
        f"SELECT run_state, COUNT(*) AS n FROM {_table()} WHERE {clause} GROUP BY run_state")}
    quality = {str(r.get("quality")): int(r.get("n") or 0) for r in jac_ts.td_query(
        f"SELECT quality, COUNT(*) AS n FROM {_table()} WHERE {clause} GROUP BY quality")}

    total = sum(run_state.values())
    return jac_cli.ok({
        "day": _day(args),
        "alarm_table": alarm_table,
        "n_alarm_records": n_alarm,
        "alarm_codes": {r["alarm_code"]: int(r["n"]) for r in alarm_codes},
        "alarm_levels": {str(r["alarm_level"]): int(r["n"]) for r in alarm_levels},
        "env_table": env_table,
        "n_env_records": n_env,
        "run_state": run_state,
        "run_state_note": "1=运行 / 0=停机；停机约占 1/3（每天 8 小时）",
        "idle_share": _r(run_state.get("0", 0) / total, 4) if total else None,
        "quality": quality,
        "quality_note": "quality 是数据语义标记不是质量判定："
                        "2=该设备有 bearing_index（语义待确认），0=没有这一列",
        "caveats": [
            "st_alarm_event 与 st_env_metric 都是空表 —— 演示数据只造了设备宽表，"
            "没有造告警事件和环境测点",
            "所以\"报警码有哪些 / 出现在哪个参数上\"这类问题在 TDengine 里没有答案；"
            "涂装参数超限事件在 MySQL mes_spc_event / mes_paint_param_result，"
            "不要用时序表的空告警表凑结论",
            "设备侧唯一的状态信息是 run_state（运行/停机）与 quality（语义标记），"
            "两者都不是 OK/NOK 判定",
        ],
    })


def _alarm(args):
    return _alarm_data(args)


# --------------------------------------------------------------------------
# window
# --------------------------------------------------------------------------
def _halfhour_histogram(args) -> list[dict]:
    """按 30 分钟桶取样本数 / 运行比例 / 平均温度。

    用 1800s 而不是 3600s：班次边界是 :00 和 :30，1 小时桶切不开。
    TDengine 的 ``ts`` 已经是本地墙钟，``_wstart`` 直接就是本地时间，
    **不需要**像 UTC 那样 +8。
    """
    start, stop = _day_window(args)
    rows = jac_ts.td_query(
        f"SELECT _wstart AS ts, COUNT(*) AS n, AVG(run_state) AS r, AVG(temp_c) AS t"
        f" FROM {_table()} WHERE {jac_ts.td_ts_clause(start, stop)} INTERVAL(1800s)"
    )
    day_start = jac_ts.td_day(_day(args))
    out = []
    for r in rows:
        ms = jac_ts.td_parse_ts(r["ts"])
        minute = int((ms - day_start) // 60_000)
        out.append({
            "ts": _fmt_ms(ms),
            "minute_of_day": minute,
            "hour": minute // 60,
            "shift": _shift_of_minute(minute),
            "n_points": int(r.get("n") or 0),
            "run_ratio": _r(r.get("r"), 2),
            "temp_mean": _r(r.get("t"), 2),
        })
    return out


def _window_data(args) -> dict:
    buckets = _halfhour_histogram(args)
    by_shift = Counter()
    by_hour = defaultdict(lambda: {"n_points": 0, "run": 0.0})
    for b in buckets:
        by_shift[b["shift"]] += b["n_points"]
        h = by_hour[b["hour"]]
        h["n_points"] += b["n_points"]
        h["run"] += float(b["run_ratio"] or 0) * b["n_points"]
    total = sum(by_shift.values())
    hour_rows = [{"hour": h, "n_points": v["n_points"],
                  "run_ratio": _r(v["run"] / v["n_points"], 2) if v["n_points"] else None}
                 for h, v in sorted(by_hour.items())]
    idle_hours = [r["hour"] for r in hour_rows
                  if r["run_ratio"] is not None and r["run_ratio"] < 0.5]
    return jac_cli.ok({
        "day": _day(args),
        "n_points": total,
        "shift_definition": {"A": "06:00-14:00", "break": "14:00-14:30",
                             "B": "14:30-22:30", "off": "22:30-06:00"},
        "by_shift": dict(by_shift),
        "share": {k: _r(v / total, 4) if total else None for k, v in by_shift.items()},
        "by_hour": hour_rows,
        "idle_hours": idle_hours,
        "idle_total": by_shift.get("off", 0),
        "caveats": [
            "TDengine 的 ts 是**本地墙钟**（自然日 00:00 就是本地 00:00），"
            "没有 UTC 偏移，不需要任何换算",
            "演示数据 24 小时都有样本（停机期间照常采集），所以 off 时段不是 0 条，"
            "而是 run_state=0；判班次要看 run_ratio 不只看行数",
            "实测停机发生在本地 06:30–14:00 与 22:00–22:30，合计 8 小时 / 33% 的行；"
            "生成器 TD_SHIFTS 用的是 epoch 小时（等价 UTC 小时），所以和口径表的 "
            "06:00-14:00 / 14:30-22:30 差 8 小时 —— 这是造数侧偏差，不是查询错",
        ],
    })


def _window(args):
    return _window_data(args)


# --------------------------------------------------------------------------
# link
# --------------------------------------------------------------------------
def _semantics(column: str, clause: str) -> dict:
    """按 ``system_kind`` 分组看同一个列名的量程差异。"""
    rows = jac_ts.td_query(
        f"SELECT system_kind, COUNT(*) AS n, AVG({column}) AS av,"
        f" MIN({column}) AS mn, MAX({column}) AS mx"
        f" FROM {_table()} WHERE {clause} AND {column} IS NOT NULL"
        f" GROUP BY system_kind"
    )
    groups = {r["system_kind"]: {"n_points": int(r.get("n") or 0),
                                 "mean": _r(r.get("av"), 2),
                                 "min": _r(r.get("mn"), 2),
                                 "max": _r(r.get("mx"), 2)}
              for r in rows}
    means = [g["mean"] for g in groups.values() if g["mean"]]
    return {
        "groups": groups,
        "n_groups": len(groups),
        "ratio": (_r(max(means) / min(means), 3)
                  if len(means) > 1 and min(means) else None),
        "blended_mean": _r(statistics.fmean(means), 2) if means else None,
    }


def _link_data(args) -> dict:
    clause = _clause(args)
    temps = _semantics("temp_c", clause)

    # 每个测点列：设备均值 vs 所属 system_kind 组均值
    outliers = []
    spread = {}
    for column in METRICS:
        rows = jac_ts.td_query(
            f"SELECT tbname, system_kind, AVG({column}) AS a FROM {_table()}"
            f" WHERE {clause} AND {column} IS NOT NULL AND run_state = 1"
            f" GROUP BY tbname, system_kind"
        )
        per = {r["tbname"]: (r["system_kind"], float(r["a"])) for r in rows}
        if not per:
            continue
        groups = defaultdict(list)
        for kind, v in per.values():
            groups[kind].append(v)
        gmean = {k: statistics.fmean(v) for k, v in groups.items()}
        vals = [v for _, v in per.values()]
        spread[column] = {
            "n_equipment": len(per),
            "group_mean": {k: _r(v, 2) for k, v in sorted(gmean.items())},
            "min_equipment_mean": _r(min(vals), 2),
            "max_equipment_mean": _r(max(vals), 2),
            "stdev_between_equipment": _r(statistics.pstdev(vals), 3),
        }
        for tb, (kind, v) in per.items():
            base = gmean.get(kind)
            if not base:
                continue
            dev = (v - base) / base
            if abs(dev) > OUTLIER_RATIO:
                outliers.append({"column": column, "subtable": tb,
                                 "system_kind": kind, "equipment_mean": _r(v, 2),
                                 "group_mean": _r(base, 2),
                                 "deviation_pct": _r(dev * 100, 2)})
    outliers.sort(key=lambda x: -abs(x["deviation_pct"] or 0))

    # 物理上不可能为负的测点（温度除外，低温可以为负）
    negatives = {c: spread[c]["min_equipment_mean"] for c in spread
                 if c != "temp_c" and spread[c]["min_equipment_mean"] is not None
                 and spread[c]["min_equipment_mean"] < 0}

    return jac_cli.ok({
        "day": _day(args),
        "dual_semantics": {
            "column": "temp_c",
            "n_groups": temps["n_groups"],
            "group_mean": {k: v["mean"] for k, v in temps["groups"].items()},
            "range_by_group": {k: [v["min"], v["max"]]
                               for k, v in temps["groups"].items()},
            "ratio": temps["ratio"],
            "blended_mean": temps["blended_mean"],
            "verdict": "同一个列名 temp_c 在 6 类系统上是 6 种物理量，"
                       "全局均值是混合伪值，禁止直接报",
        },
        "spread": spread,
        "outliers": outliers[:10],
        "n_outliers": len(outliers),
        "negative_columns": negatives,
        "caveats": [
            "temp_c 组间比值约 3.9 倍：PRETREAT（前处理槽液）≈37℃ vs "
            "OVEN（烘房炉温）≈144℃，混在一起平均毫无物理意义",
            "要报温度必须带 system_kind 或 area_name 过滤，或者说明是哪类系统",
            "演示数据组内很同质，按 system_kind 分组后没有设备偏离组均值 >10%，"
            "outliers 为空是正常的，不是查询写错",
            "bearing_index 的语义至今待确认（造数侧用 quality=2 标记），"
            "它的量级 1.8 不能解释成 ℃ 或 mm/s",
        ],
    })


def _link(args):
    return _link_data(args)


# --------------------------------------------------------------------------
# check
# --------------------------------------------------------------------------
def _check(args):
    problems = []
    warnings = []
    facts = {}

    # PARA-01 5 张超级表（分布在 3 个库）
    tables = {key: jac_ts.td_table(key) for key in jac_ts.TD_TABLES}
    facts["PARA-01"] = {"supertables": sorted(tables.values()), "n": len(tables),
                        "databases": sorted({v.split(".")[0] for v in tables.values()})}
    if len(tables) != EXPECTED_TABLES:
        problems.append(f"PARA-01 超级表数 {len(tables)} ≠ {EXPECTED_TABLES}")
    for key, full in tables.items():
        db, stable = full.split(".", 1)
        try:
            row = jac_ts.td_query(
                f"SELECT COUNT(*) AS n FROM information_schema.ins_tables"
                f" WHERE db_name='{db}' AND stable_name='{stable}'")[0]
            facts["PARA-01"].setdefault("subtables", {})[key] = int(row.get("n") or 0)
        except jac_ts.TDengineError as exc:
            problems.append(f"PARA-01 查 {full} 子表失败：{exc}")

    # PARA-02 宽表规模（单日）：100 子表 / 144,000 行 / 8 列 / 637 系列 / 873,600 读数
    prof = _profile_data(args)["data"]
    n_points = prof["n_points"]
    n_series = sum(p["n_series"] for p in prof["params"])
    sub = int(facts["PARA-01"].get("subtables", {}).get("equip") or 0)
    rows = jac_ts.td_query(
        f"SELECT COUNT(*) AS n FROM {_table()} WHERE {_clause(args)}")[0]
    n_rows = int(rows.get("n") or 0)
    facts["PARA-02"] = {"subtables": sub, "rows": n_rows, "n_columns": prof["n_columns"],
                        "n_columns_with_data": prof["n_columns_with_data"],
                        "series": n_series, "readings": n_points}
    if sub != EXPECTED_SUBTABLES:
        problems.append(f"PARA-02 子表数 {sub} ≠ {EXPECTED_SUBTABLES}")
    if n_rows != EXPECTED_ROWS:
        problems.append(f"PARA-02 单日行数 {n_rows} ≠ {EXPECTED_ROWS}（应为 100 子表 × 1440 分钟）")
    if prof["n_columns"] != len(METRICS):
        problems.append(f"PARA-02 测点列数 {prof['n_columns']} ≠ {len(METRICS)}")
    if n_series != EXPECTED_SERIES:
        problems.append(f"PARA-02 系列数 {n_series} ≠ {EXPECTED_SERIES}")
    if n_points != EXPECTED_READINGS:
        problems.append(f"PARA-02 非空读数 {n_points} ≠ {EXPECTED_READINGS}")

    # PARA-03 每列的设备覆盖与两列恒空
    per_column = {p["column"]: p["n_series"] for p in prof["params"]}
    facts["PARA-03"] = {"series_by_column": per_column,
                        "empty_columns": prof["empty_columns"]}
    for column, expect in EXPECTED_SERIES_BY_COLUMN.items():
        if per_column.get(column) != expect:
            problems.append(f"PARA-03 {column} 覆盖 {per_column.get(column)} 台 ≠ {expect}")
    if sorted(prof["empty_columns"]) != sorted(EMPTY_COLUMNS):
        problems.append(f"PARA-03 恒空列 {prof['empty_columns']} ≠ {list(EMPTY_COLUMNS)}")

    # PARA-04 告警/环境表为空 + 状态分布
    al = _alarm_data(args)["data"]
    facts["PARA-04"] = {"n_alarm_records": al["n_alarm_records"],
                        "n_env_records": al["n_env_records"],
                        "run_state": al["run_state"], "quality": al["quality"]}
    if al["n_alarm_records"] != 0:
        warnings.append(f"PARA-04 st_alarm_event 有 {al['n_alarm_records']} 条数据"
                        "（历史口径为 0，若已补造数据请更新 SKILL.md）")
    if al["n_env_records"] not in (0, None):
        warnings.append(f"PARA-04 st_env_metric 有 {al['n_env_records']} 条数据"
                        "（历史口径为 0）")
    for k, v in EXPECTED_RUN_STATE.items():
        if al["run_state"].get(k) != v:
            problems.append(f"PARA-04 run_state={k} {al['run_state'].get(k)} ≠ {v}")
    for k, v in EXPECTED_QUALITY.items():
        if al["quality"].get(k) != v:
            problems.append(f"PARA-04 quality={k} {al['quality'].get(k)} ≠ {v}")

    # PARA-05 班次口径：24 小时都有样本，停机合计正好 8 小时
    win = _window_data(args)["data"]
    ratios = [(r["hour"], r["run_ratio"]) for r in win["by_hour"]]
    idle_hours = sum(1 - (rt or 0) for _, rt in ratios)          # 折算成"停机小时数"
    blocks, cur = [], []
    for h, rt in ratios:
        if rt is not None and rt < 1.0:
            cur.append(h)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    longest = max((len(b) for b in blocks), default=0)
    facts["PARA-05"] = {"n_points": win["n_points"], "by_shift": win["by_shift"],
                        "idle_hours": win["idle_hours"],
                        "idle_hour_equivalent": _r(idle_hours, 2),
                        "stop_blocks": blocks, "longest_stop_block_hours": longest}
    if win["n_points"] != EXPECTED_ROWS:
        problems.append(f"PARA-05 30 分钟桶合计 {win['n_points']} ≠ {EXPECTED_ROWS}")
    if len(win["by_hour"]) != 24:
        problems.append(f"PARA-05 小时桶 {len(win['by_hour'])} ≠ 24")
    if abs(idle_hours - 8.0) > 0.01:
        problems.append(f"PARA-05 停机折算 {idle_hours:.2f} 小时 ≠ 8 小时"
                        f"（run_state=0 应占 {EXPECTED_RUN_STATE['0']:,} 行）")
    if longest < 6:
        warnings.append(f"PARA-05 最长连续停机只有 {longest} 小时，班次口径可能已变")

    # PARA-06 时间戳口径：ts 是本地墙钟，首行必须是当日 00:00:00
    times = jac_ts.td_query(
        f"SELECT MIN(ts) AS a, MAX(ts) AS b FROM {_table()} WHERE {_clause(args)}")[0]
    first = jac_ts.td_parse_ts(times["a"])
    last = jac_ts.td_parse_ts(times["b"])
    day_start = jac_ts.td_day(_day(args))
    span = int((last - first) / 60_000) + 1
    facts["PARA-06"] = {"min_ts": _fmt_ms(first), "max_ts": _fmt_ms(last),
                        "local_day_start": _fmt_ms(day_start),
                        "offset_hours": _r((first - day_start) / 3_600_000, 3),
                        "span_minutes": span}
    if first != day_start:
        problems.append(f"PARA-06 首行 {_fmt_ms(first)} ≠ 本地 {_fmt_ms(day_start)}，"
                        "ts 可能被当成 UTC 写入了（会整体偏 8 小时）")
    if span != 1440:
        problems.append(f"PARA-06 时间跨度 {span} 分钟 ≠ 1440")

    # PARA-07 覆盖与双语义
    cov = _coverage_data(args)["data"]
    link = _link_data(args)["data"]
    facts["PARA-07"] = {"n_equipment": cov["n_equipment"],
                        "n_areas": len(cov["by_area"]),
                        "by_device_type": cov["by_device_type"],
                        "temp_groups": link["dual_semantics"]["n_groups"],
                        "temp_ratio": link["dual_semantics"]["ratio"],
                        "n_outliers": link["n_outliers"],
                        "negative_columns": link["negative_columns"]}
    if cov["n_equipment"] != EXPECTED_SUBTABLES:
        problems.append(f"PARA-07 有数据的设备 {cov['n_equipment']} 台 ≠ {EXPECTED_SUBTABLES}")
    if len(cov["by_area"]) != 17:
        problems.append(f"PARA-07 区域数 {len(cov['by_area'])} ≠ 17")
    if sorted(cov["by_device_type"]) != ["FAN", "PUMP"]:
        problems.append(f"PARA-07 设备类型 {sorted(cov['by_device_type'])} ≠ ['FAN','PUMP']")
    if link["dual_semantics"]["n_groups"] < 2:
        problems.append("PARA-07 temp_c 只剩一种语义，双语义前提已变")
    ratio = link["dual_semantics"]["ratio"]
    if ratio is None or abs(ratio - 3.9) > 0.5:
        warnings.append(f"PARA-07 temp_c 组间比值 {ratio} 偏离历史口径 ≈3.89")
    if link["negative_columns"]:
        warnings.append(f"PARA-07 出现负值的测点列：{sorted(link['negative_columns'])}")

    return jac_cli.ok({
        "status": "ok" if not problems else "fail",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "n_problems": len(problems),
        "n_warnings": len(warnings),
    })


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _window_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--day", default=None,
                   help="自然日（本地），缺省取数据最新一天；覆盖范围以实时查询为准")


def build_parser():
    parser = jac_cli.build_parser(__doc__.split("\n")[0], with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("profile", parents=[jac_cli.common_parent()],
                       help="测点台账：8 个列的覆盖率/均值/极值/变异系数")
    p.add_argument("--running-only", action="store_true",
                   help="只统计 run_state=1 的生产样本（剔除停机）")
    _window_args(p)
    p.set_defaults(func=_profile)

    p = sub.add_parser("coverage", parents=[jac_cli.common_parent()],
                       help="测点 × 设备矩阵，按区域/设备类型归集")
    _window_args(p)
    p.set_defaults(func=_coverage)

    p = sub.add_parser("alarm", parents=[jac_cli.common_parent()],
                       help="告警表是否为空 + run_state / quality 分布")
    _window_args(p)
    p.set_defaults(func=_alarm)

    p = sub.add_parser("window", parents=[jac_cli.common_parent()],
                       help="本地小时直方图与 A/B 班次归集")
    _window_args(p)
    p.set_defaults(func=_window)

    p = sub.add_parser("link", parents=[jac_cli.common_parent()],
                       help="temp_c 双语义与设备离群识别")
    _window_args(p)
    p.set_defaults(func=_link)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="7 条口径断言（PARA-01 ~ PARA-07）")
    _window_args(p)
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：profile / coverage / alarm / window / link / check")
    try:
        return handler(args)
    except jac_ts.TDengineError as exc:
        return jac_cli.fail(f"TDengine 不可用：{exc}", kind="store_error",
                            hint="确认 TDengine 3.4.x 在跑，REST 端口 6041 可访问")
    except (ValueError, KeyError) as exc:
        return jac_cli.fail(str(exc), kind="bad_input")


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(main())
