# -*- coding: utf-8 -*-
"""jac-process-param :: scripts/main.py —— 过程参数台账：参数清单、设备覆盖、报警码、班次口径、双语义参数。

设计要点
--------
1. **`_time` 是 UTC，MySQL 的 `ts` 是本地（UTC+8），两者相差正好 8 小时。**
   本技能统一在**本地小时**上做班次判断：local_hour = (utc_hour + 8) % 24，
   生产窗口 06:00–22:30，A 班 06:00–14:00、B 班 14:30–22:30。
2. `P-TMP` 是**双语义参数**：`TQ-*` 轴端温度 ≈37.5℃，`PT-*` 烘箱温度 ≈141.3℃。
   不带 `equipment` 直接聚合会得到毫无意义的 58.5℃。
3. `alarm_code` 是 **field 不是 tag**，计数必须先 filter `_field=="alarm_code"`，
   且不能 `group(columns:["_value"])`（会撞 group key）—— 用 `duplicate` 造新列。
4. 只有 `A-TMP-H`（3,402，全部挂在 `P-TMP`）与 `A-SPK`（2,357，散布 9 个参数）两种报警码。

子命令
------
profile    参数清单：点位数、设备覆盖、均值/极值、报警数
coverage   参数 × 设备矩阵
alarm      报警码与 status 分布
window     班次口径：本地小时直方图 + A/B/off 归集
link       双语义与跨设备参数识别
check      7 条口径断言（PARA-01 ~ PARA-07）
"""
from __future__ import annotations

import sys
import pathlib

_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402

import jac_cli  # noqa: E402
import jac_ts  # noqa: E402

BUCKET = "poc_ts"
M_TOOL = "mes_tool_metric"
M_ENV = "mes_env_metric"
R_START = "2026-08-12T00:00:00Z"

LOCAL_UTC_OFFSET = 8
PROD_START_MIN = 6 * 60          # 06:00 本地
SHIFT_A_END_MIN = 14 * 60        # 14:00
SHIFT_B_START_MIN = 14 * 60 + 30  # 14:30
PROD_END_MIN = 22 * 60 + 30      # 22:30

EXPECT_MEASUREMENTS = 3
EXPECT_TOOL_PARAMS = 9
EXPECT_ENV_PARAMS = 2
EXPECT_TOOL_POINTS = 1194796
EXPECT_ENV_POINTS = 73232
EXPECT_TIGHTENING_POINTS = 230048
EXPECT_TOTAL_POINTS = 1498076
EXPECT_P_TMP_POINTS = 314420
EXPECT_TMP_EQUIPMENT = 20
EXPECT_TOOL_EQUIPMENT = 24        # 16 TQ + 4 WD + 4 PT
EXPECT_ALL_EQUIPMENT = 26         # 再加 2 台 ENV
EXPECT_ALARM_TMPH = 3402
EXPECT_ALARM_SPK = 2357
EXPECT_STATUS_0 = 1189037
EXPECT_STATUS_1 = 5759
EXPECT_PT_TMP_MEAN = 141.3
EXPECT_TQ_TMP_MEAN = 37.5
IDLE_UTC_HOURS = tuple(range(15, 22))   # 本地 23:00–05:59，无任何样本

PARAM_CN = {
    "P-CUR": "主轴电流 A",
    "P-CURW": "电流波形峰值 A",
    "P-CYC": "循环时间 s",
    "P-FLOW": "涂胶流量 ml/min",
    "P-FORC": "压装力 kN",
    "P-HMT": "环境湿度 %RH",
    "P-HUM": "工具湿度 %RH",
    "P-HV": "高压 kV",
    "P-SPD": "转速 r/min",
    "P-TMP": "温度 ℃（双语义）",
    "P-TMT": "环境温度 ℃",
}


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _r(x, n=3):
    if x is None:
        return None
    try:
        return round(float(x), n)
    except (TypeError, ValueError):
        return None


def _q(flux):
    return jac_ts.query(flux)


def _base(measurement, field="value", extra=""):
    return (f'from(bucket:"{BUCKET}") |> range(start:{R_START})'
            f' |> filter(fn:(r)=>r._measurement=="{measurement}"'
            f' and r._field=="{field}"{extra})')


def _local_hour(utc_hour):
    return (int(utc_hour) + LOCAL_UTC_OFFSET) % 24


def _shift_of_local_hour(h):
    m = int(h) * 60
    if PROD_START_MIN <= m < SHIFT_A_END_MIN:
        return "A"
    if SHIFT_B_START_MIN <= m < PROD_END_MIN:
        return "B"
    if SHIFT_A_END_MIN <= m < SHIFT_B_START_MIN:
        return "break"
    return "off"


# --------------------------------------------------------------------------
# profile
# --------------------------------------------------------------------------
def _agg(measurement):
    """一次拿齐每个 param_code 的 count/mean/min/max。"""
    out = {}
    for fn in ("count", "mean", "min", "max"):
        rows = _q(_base(measurement) + f' |> group(columns:["param_code"]) |> {fn}()')
        for r in rows:
            code = r.get("param_code")
            if code is None:
                continue
            out.setdefault(code, {})[fn] = r.get("_value")
    return out


def _equip_counts(measurement):
    rows = _q(_base(measurement)
              + ' |> group(columns:["param_code","equipment"]) |> count()')
    d = defaultdict(list)
    for r in rows:
        d[r["param_code"]].append({"equipment": r.get("equipment"),
                                   "n": int(r.get("_value") or 0)})
    return {k: sorted(v, key=lambda x: str(x["equipment"])) for k, v in d.items()}


def _profile_data(args):
    tool_agg = _agg(M_TOOL)
    env_agg = _agg(M_ENV)
    tool_eq = _equip_counts(M_TOOL)
    env_eq = _equip_counts(M_ENV)
    params = []
    for code in sorted(set(tool_agg) | set(env_agg)):
        measurement = M_TOOL if code in tool_agg else M_ENV
        a = tool_agg.get(code) or env_agg.get(code) or {}
        eq = (tool_eq.get(code) if code in tool_eq else env_eq.get(code)) or []
        prefixes = sorted({str(e["equipment"]).split("-")[0] for e in eq
                           if e.get("equipment")})
        params.append({
            "param_code": code,
            "param_name": PARAM_CN.get(code, code),
            "measurement": measurement,
            "n_points": int(a.get("count") or 0),
            "n_equipment": len(eq),
            "equipment_prefixes": prefixes,
            "multi_semantics": len(prefixes) > 1,
            "value_mean": _r(a.get("mean")),
            "value_min": _r(a.get("min")),
            "value_max": _r(a.get("max")),
        })
    return jac_cli.ok({
        "n_params": len(params),
        "n_tool_params": len(tool_agg),
        "n_env_params": len(env_agg),
        "params": params,
        "totals": {
            "tool_points": sum(p["n_points"] for p in params if p["measurement"] == M_TOOL),
            "env_points": sum(p["n_points"] for p in params if p["measurement"] == M_ENV),
        },
        "caveats": [
            "value_mean 对多设备参数是跨设备的混合均值，P-TMP 尤其不能这么看（见 link）",
            "P-TMP 的 min/max 跨 TQ 与 PT 两类设备，极值差 100℃ 以上属正常",
            "只有 mes_tool_metric 有 alarm_code 与 status 两个 field",
        ],
    })


def _profile(args):
    return _profile_data(args)


# --------------------------------------------------------------------------
# coverage
# --------------------------------------------------------------------------
def _coverage_data(args):
    tool_eq = _equip_counts(M_TOOL)
    env_eq = _equip_counts(M_ENV)
    matrix = {}
    for code, rows in list(tool_eq.items()) + list(env_eq.items()):
        matrix[code] = {str(r["equipment"]): r["n"] for r in rows}
    equipments = sorted({e for m in matrix.values() for e in m})
    per_equipment = {}
    for e in equipments:
        codes = sorted(c for c, m in matrix.items() if e in m)
        per_equipment[e] = {"n_params": len(codes), "params": codes}
    return jac_cli.ok({
        "n_params": len(matrix),
        "n_equipment": len(equipments),
        "matrix": matrix,
        "per_equipment": per_equipment,
        "equipment_groups": {
            "TQ": sorted(e for e in equipments if e.startswith("TQ-")),
            "PT": sorted(e for e in equipments if e.startswith("PT-")),
            "ENV": sorted(e for e in equipments if e.startswith("ENV-")),
            "WD": sorted(e for e in equipments if e.startswith("WD-")),
        },
        "caveats": [
            "P-TMP 覆盖 20 台：16 台 TQ 工具 + 4 台 PT 喷涂机器人",
            "P-HMT / P-TMT 只在 2 台 ENV 环境传感器上",
            "WD-* 焊枪在 InfluxDB 里没有任何时序数据（只在 MySQL/Neo4j 有台账）",
        ],
    })


def _coverage(args):
    return _coverage_data(args)


# --------------------------------------------------------------------------
# alarm
# --------------------------------------------------------------------------
def _alarm_data(args):
    rows = _q(_base(M_TOOL, "alarm_code")
              + ' |> duplicate(column:"_value", as:"code")'
                ' |> group(columns:["param_code","code"]) |> count()')
    by_code = Counter()
    by_param = defaultdict(Counter)
    for r in rows:
        code = r.get("code")
        n = int(r.get("_value") or 0)
        by_code[code] += n
        by_param[r.get("param_code")][code] += n
    st = _q(_base(M_TOOL, "status")
            + ' |> duplicate(column:"_value", as:"st") |> group(columns:["st"]) |> count()')
    status = {str(r.get("st")): int(r.get("_value") or 0) for r in st}
    total_status = sum(status.values())
    return jac_cli.ok({
        "alarm_codes": dict(by_code.most_common()),
        "n_alarm_codes": len(by_code),
        "n_alarm_records": sum(by_code.values()),
        "by_param": {k: dict(v.most_common()) for k, v in sorted(by_param.items())},
        "status": status,
        "status_note": "status=1 且带 alarm_code，两者严格一一对应（5759 = 3402 + 2357）",
        "alarm_rate": _r(sum(by_code.values()) / total_status, 6) if total_status else None,
        "caveats": [
            "A-TMP-H（温度越上限）只出现在 P-TMP 上，共 3,402 条",
            "A-SPK（转速/电流越界）散布在全部 9 个工具参数上，共 2,357 条",
            "alarm_code 是 field 不是 tag，聚合前必须 filter _field==\"alarm_code\"",
            "status=1 的记录数恰好等于全部报警记录数，说明「异常」就是用 alarm_code 标记的",
        ],
    })


def _alarm(args):
    return _alarm_data(args)


# --------------------------------------------------------------------------
# window
# --------------------------------------------------------------------------
def _hour_histogram(measurement=M_TOOL, param="P-CYC"):
    # timeSrc 默认是 "_stop"，会让桶标签比真实小时大 1，必须显式指定 "_start"
    rows = _q(_base(measurement, "value", f' and r.param_code=="{param}"')
              + ' |> aggregateWindow(every:1h, fn:count, createEmpty:false,'
                ' timeSrc:"_start")')
    utc = Counter()
    for r in rows:
        t = r.get("_time")
        if t is None:
            continue
        utc[int(t.hour)] += int(r.get("_value") or 0)
    return utc


def _window_data(args):
    utc = _hour_histogram()
    total = sum(utc.values())
    by_shift = Counter()
    detail = []
    for h in range(24):
        lh = _local_hour(h)
        s = _shift_of_local_hour(lh)
        by_shift[s] += utc.get(h, 0)
        detail.append({"utc_hour": h, "local_hour": lh, "shift": s,
                       "n_points": utc.get(h, 0)})
    idle = {h: utc.get(h, 0) for h in IDLE_UTC_HOURS}
    return jac_cli.ok({
        "reference_series": f"{M_TOOL} / P-CYC",
        "n_points": total,
        "utc_offset_hours": LOCAL_UTC_OFFSET,
        "production_window_local": ["06:00", "22:30"],
        "shifts_local": {"A": ["06:00", "14:00"], "break": ["14:00", "14:30"],
                         "B": ["14:30", "22:30"]},
        "by_shift": dict(by_shift),
        "share": {k: _r(v / total, 4) if total else None
                  for k, v in by_shift.items()},
        "idle_utc_hours": idle,
        "idle_total": sum(idle.values()),
        "by_hour": detail,
        "caveats": [
            "InfluxDB 的 _time 是 UTC，MySQL 的 ts 是本地（UTC+8），相差正好 8 小时",
            "直接按 hour(t: v.time) 判断班次会错位 8 小时：UTC 06-14 对应本地 14-22，是 B 班不是 A 班",
            "本数据的采集窗口是本地 06:00–22:30，所以 UTC 15:00–21:59 完全没有样本",
            "按 UTC 日期分组会把一个生产日劈成两半（22:00–24:00 属于前一天）",
        ],
    })


def _window(args):
    return _window_data(args)


# --------------------------------------------------------------------------
# link
# --------------------------------------------------------------------------
OUTLIER_RATIO = 0.10  # 单台设备均值偏离所属组均值超过 10% 视为离群


def _link_data(args):
    tool_eq = _equip_counts(M_TOOL)
    per_param = {}
    for code, rows in sorted(tool_eq.items()):
        if len(rows) < 2:
            continue
        agg = _q(_base(M_TOOL, "value", f' and r.param_code=="{code}"')
                 + ' |> group(columns:["equipment"]) |> mean()')
        per = {str(r.get("equipment")): _r(r.get("_value")) for r in agg}
        groups = defaultdict(dict)
        for e, v in per.items():
            groups[str(e).split("-")[0]][e] = v
        group_mean = {g: _r(sum(v for v in vs.values() if v is not None)
                            / max(1, len([v for v in vs.values() if v is not None])))
                      for g, vs in groups.items()}
        vals = [v for v in per.values() if v is not None]
        per_param[code] = {
            "param_name": PARAM_CN.get(code, code),
            "n_equipment": len(per),
            "equipment_prefixes": sorted(groups),
            "group_mean": group_mean,
            "blended_mean": _r(sum(vals) / len(vals)) if vals else None,
            "spread": _r(max(vals) - min(vals), 2) if vals else None,
            "ratio_between_prefixes": (
                _r(max(group_mean.values()) / min(group_mean.values()), 3)
                if len(group_mean) > 1 and min(group_mean.values()) else None),
            "dual_semantics": len(group_mean) > 1,
            "_per": per,
            "_groups": groups,
        }

    dual = {c: d for c, d in per_param.items() if d["dual_semantics"]}
    homogeneous = {c: d for c, d in per_param.items() if not d["dual_semantics"]}

    # 离群设备：均值偏离本前缀组均值 > OUTLIER_RATIO
    outliers = []
    for code, d in per_param.items():
        for prefix, members in d["_groups"].items():
            base = d["group_mean"].get(prefix)
            if not base:
                continue
            for e, v in members.items():
                if v is None:
                    continue
                dev = (v - base) / base
                if abs(dev) > OUTLIER_RATIO:
                    outliers.append({"param_code": code, "equipment": e,
                                     "prefix": prefix, "value_mean": v,
                                     "group_mean": base,
                                     "deviation_pct": _r(dev * 100, 2)})
    outliers.sort(key=lambda x: -abs(x["deviation_pct"] or 0))

    # 负值参数：物理量不可能为负，出现即造数缺陷
    negatives = []
    for p in _profile_data(args)["data"]["params"]:
        if p["value_min"] is not None and p["value_min"] < 0:
            negatives.append({"param_code": p["param_code"],
                              "value_min": p["value_min"],
                              "n_points": p["n_points"]})

    for d in per_param.values():
        d.pop("_per", None)
        d.pop("_groups", None)

    return jac_cli.ok({
        "n_multi_equipment_params": len(per_param),
        "n_dual_semantics": len(dual),
        "dual_semantics_params": sorted(dual),
        "homogeneous_multi_device_params": sorted(homogeneous),
        "cross_prefix": {c: dual[c] for c in sorted(dual)},
        "homogeneous": {c: homogeneous[c] for c in sorted(homogeneous)},
        "outliers": outliers[:10],
        "n_outliers": len(outliers),
        "negatives": negatives,
        "guidance": [
            "查 P-TMP 必须带 equipment 或至少带设备前缀（TQ-/PT-），否则均值无意义",
            "P-CUR / P-SPD 覆盖 16 台 TQ，同语义，可以直接聚合（但别把离群设备混进去）",
            "P-TMT / P-HMT 只在 ENV 传感器上，是环境量不是设备量",
        ],
        "caveats": [
            "P-TMP 在 TQ 上是轴端温度（≈37.5℃），在 PT 上是烘箱温度（≈141.3℃），比值约 3.74 倍",
            "P-TMP 的全局均值 58.5℃ 是把两种物理量平均出来的伪值，任何时候都不许直接报",
            "TQ-026 的 P-TMP 均值明显高于其余 TQ，是健康度衰减的直接证据",
            "P-CURW 与 P-FORC 出现负值（min < 0），物理上不可能，属造数缺陷",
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

    # PARA-01 三个 measurement 与总点数
    ms = jac_ts.measurements()
    facts["PARA-01"] = {"measurements": ms, "n": len(ms)}
    if len(ms) != EXPECT_MEASUREMENTS:
        problems.append(f"PARA-01 measurement 数 {len(ms)} ≠ {EXPECT_MEASUREMENTS}")

    prof = _profile_data(args)["data"]
    tool_p = prof["totals"]["tool_points"]
    env_p = prof["totals"]["env_points"]
    facts["PARA-02"] = {"tool_params": prof["n_tool_params"],
                        "env_params": prof["n_env_params"],
                        "tool_points": tool_p, "env_points": env_p,
                        "total_with_tightening": tool_p + env_p + EXPECT_TIGHTENING_POINTS}
    if prof["n_tool_params"] != EXPECT_TOOL_PARAMS:
        problems.append(f"PARA-02 工具参数 {prof['n_tool_params']} ≠ {EXPECT_TOOL_PARAMS}")
    if prof["n_env_params"] != EXPECT_ENV_PARAMS:
        problems.append(f"PARA-02 环境参数 {prof['n_env_params']} ≠ {EXPECT_ENV_PARAMS}")
    if tool_p != EXPECT_TOOL_POINTS:
        problems.append(f"PARA-02 工具点数 {tool_p} ≠ {EXPECT_TOOL_POINTS}")
    if env_p != EXPECT_ENV_POINTS:
        problems.append(f"PARA-02 环境点数 {env_p} ≠ {EXPECT_ENV_POINTS}")
    if tool_p + env_p + EXPECT_TIGHTENING_POINTS != EXPECT_TOTAL_POINTS:
        problems.append("PARA-02 三个 measurement 合计 ≠ 1,498,076")

    # PARA-03 P-TMP 的双语义
    link = _link_data(args)["data"]
    tmp = link["cross_prefix"].get("P-TMP")
    tmp_points = next((p["n_points"] for p in prof["params"]
                       if p["param_code"] == "P-TMP"), None)
    facts["PARA-03"] = {"n_equipment": tmp["n_equipment"] if tmp else None,
                        "group_mean": tmp["group_mean"] if tmp else None,
                        "ratio": tmp["ratio_between_prefixes"] if tmp else None,
                        "n_points": tmp_points}
    if not tmp:
        problems.append("PARA-03 找不到 P-TMP")
    else:
        if tmp["n_equipment"] != EXPECT_TMP_EQUIPMENT:
            problems.append(f"PARA-03 P-TMP 设备数 {tmp['n_equipment']} ≠ {EXPECT_TMP_EQUIPMENT}")
        if tmp_points != EXPECT_P_TMP_POINTS:
            problems.append(f"PARA-03 P-TMP 点数 {tmp_points} ≠ {EXPECT_P_TMP_POINTS}")
        gm = tmp["group_mean"]
        if "PT" not in gm or "TQ" not in gm:
            problems.append(f"PARA-03 P-TMP 语义分组异常 {sorted(gm)}")
        else:
            if abs(gm["PT"] - EXPECT_PT_TMP_MEAN) > 2:
                problems.append(f"PARA-03 PT 烘箱均值 {gm['PT']} 偏离 {EXPECT_PT_TMP_MEAN}")
            if abs(gm["TQ"] - EXPECT_TQ_TMP_MEAN) > 2:
                problems.append(f"PARA-03 TQ 轴端均值 {gm['TQ']} 偏离 {EXPECT_TQ_TMP_MEAN}")

    # PARA-04 报警码
    al = _alarm_data(args)["data"]
    facts["PARA-04"] = {"alarm_codes": al["alarm_codes"],
                        "n_alarm_records": al["n_alarm_records"],
                        "status": al["status"]}
    if al["alarm_codes"].get("A-TMP-H") != EXPECT_ALARM_TMPH:
        problems.append(f"PARA-04 A-TMP-H {al['alarm_codes'].get('A-TMP-H')} ≠ {EXPECT_ALARM_TMPH}")
    if al["alarm_codes"].get("A-SPK") != EXPECT_ALARM_SPK:
        problems.append(f"PARA-04 A-SPK {al['alarm_codes'].get('A-SPK')} ≠ {EXPECT_ALARM_SPK}")
    if al["n_alarm_codes"] != 2:
        problems.append(f"PARA-04 报警码种类 {al['n_alarm_codes']} ≠ 2")
    tmp_h_params = sorted(k for k, v in al["by_param"].items() if "A-TMP-H" in v)
    facts["PARA-04"]["tmp_h_params"] = tmp_h_params
    if tmp_h_params != ["P-TMP"]:
        problems.append(f"PARA-04 A-TMP-H 不再只挂 P-TMP：{tmp_h_params}")
    if al["status"].get("0") != EXPECT_STATUS_0:
        problems.append(f"PARA-04 status=0 {al['status'].get('0')} ≠ {EXPECT_STATUS_0}")
    if al["status"].get("1") != EXPECT_STATUS_1:
        problems.append(f"PARA-04 status=1 {al['status'].get('1')} ≠ {EXPECT_STATUS_1}")
    if al["n_alarm_records"] != al["status"].get("1"):
        problems.append(f"PARA-04 报警记录 {al['n_alarm_records']} ≠ status=1 "
                        f"{al['status'].get('1')}，一一对应关系被破坏")

    # PARA-05 班次口径：空闲时段必须 0 样本
    win = _window_data(args)["data"]
    idle_total = win["idle_total"]
    facts["PARA-05"] = {"idle_utc_hours": list(IDLE_UTC_HOURS), "idle_total": idle_total,
                        "by_shift": win["by_shift"], "n_points": win["n_points"]}
    if idle_total != 0:
        problems.append(f"PARA-05 本地 23:00–05:59 出现 {idle_total} 个样本，采集窗口前提已变")
    if win["by_shift"].get("off", 0) != 0:
        problems.append(f"PARA-05 off 时段有 {win['by_shift'].get('off')} 个样本")

    # PARA-06 时区差 8 小时
    import jac_db  # noqa: PLC0415 —— 只有断言时需要 MySQL
    my = jac_db.query_one("SELECT MIN(ts) AS a, MAX(ts) AS b FROM mes_tightening_result")
    inf = _q(_base("tightening_result", "final_torque")
             + ' |> keep(columns:["_time"])')
    times = [r["_time"] for r in inf if r.get("_time")]
    delta = None
    if times and my:
        delta = (_utc(my["a"]) - min(times)).total_seconds() / 3600.0
    facts["PARA-06"] = {"mysql_first": str(my["a"]) if my else None,
                        "influx_first": str(min(times)) if times else None,
                        "offset_hours": _r(delta, 3),
                        "n_records": len(times)}
    if delta is None:
        problems.append("PARA-06 无法比对 MySQL 与 Influx 的时间")
    elif abs(delta - LOCAL_UTC_OFFSET) > 0.05:
        problems.append(f"PARA-06 MySQL(本地) 与 Influx(UTC) 的时差 {delta:.2f}h ≠ 8h")
    if len(times) != EXPECT_TIGHTENING_POINTS:
        problems.append(f"PARA-06 tightening_result 点数 {len(times)} ≠ {EXPECT_TIGHTENING_POINTS}")

    # PARA-07 参数覆盖
    cov = _coverage_data(args)["data"]
    facts["PARA-07"] = {"n_params": cov["n_params"], "n_equipment": cov["n_equipment"],
                        "groups": {k: len(v) for k, v in cov["equipment_groups"].items()},
                        "negatives": link["negatives"]}
    if cov["n_params"] != EXPECT_TOOL_PARAMS + EXPECT_ENV_PARAMS:
        problems.append(f"PARA-07 参数数 {cov['n_params']} ≠ 11")
    for prefix, expect in (("TQ", 16), ("WD", 4), ("PT", 4), ("ENV", 2)):
        got = len(cov["equipment_groups"].get(prefix) or [])
        if got != expect:
            problems.append(f"PARA-07 {prefix}-* 设备数 {got} ≠ {expect}")
    if cov["n_equipment"] != EXPECT_ALL_EQUIPMENT:
        problems.append(f"PARA-07 有数据的设备 {cov['n_equipment']} 台 ≠ {EXPECT_ALL_EQUIPMENT}")
    neg_codes = sorted(n["param_code"] for n in link["negatives"])
    facts["PARA-07"]["negative_params"] = neg_codes
    if neg_codes != ["P-CURW", "P-FORC"]:
        warnings.append(f"PARA-07 负值参数集合变化：{neg_codes}（历史上只有 P-CURW / P-FORC）")

    return jac_cli.ok({
        "status": "ok" if not problems else "fail",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
        "n_problems": len(problems),
        "n_warnings": len(warnings),
    })


def _utc(dt):
    from datetime import timezone  # noqa: PLC0415
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser():
    parser = jac_cli.build_parser(__doc__.split("\n")[0], with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("profile", parents=[jac_cli.common_parent()],
                       help="参数清单：点位数/设备覆盖/均值极值")
    p.set_defaults(func=_profile)

    p = sub.add_parser("coverage", parents=[jac_cli.common_parent()],
                       help="参数 × 设备矩阵")
    p.set_defaults(func=_coverage)

    p = sub.add_parser("alarm", parents=[jac_cli.common_parent()],
                       help="报警码与 status 分布")
    p.set_defaults(func=_alarm)

    p = sub.add_parser("window", parents=[jac_cli.common_parent()],
                       help="班次口径：本地小时直方图 + A/B/off 归集")
    p.set_defaults(func=_window)

    p = sub.add_parser("link", parents=[jac_cli.common_parent()],
                       help="双语义与跨设备参数识别")
    p.set_defaults(func=_link)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="7 条口径断言（PARA-01 ~ PARA-07）")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：profile / coverage / alarm / window / link / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(main())
