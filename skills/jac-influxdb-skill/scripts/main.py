# -*- coding: utf-8 -*-
"""jac-influxdb-skill :: scripts/main.py —— 时序库 ``poc_ts`` 的探查与聚合。

设计原则
--------
1. **时间窗一律 RFC3339**：InfluxDB 2.1.1 对整数纳秒 start/stop 会**静默返回
   0 行**（不报错），所以全程用 ``jac_ts.to_rfc3339``。
2. **口径写进代码**：``P-TMP`` 双重语义、空转样本剔除、``tightening_result``
   无 ``record_id``、双投影不可相加——都由子命令固化，而不是靠提示词提醒。
3. **窗口锚定数据末尾**：演示数据是 2026-08~2026-11 的历史区间，用 ``now()``
   会得到空窗，所以先查 measurement 的最后时间点再往前推。

子命令
------
    measurements                 measurement 清单
    params                       11 个 param_code
    profile --param-code ...     日均值 + 斜率 + R² + 方向
    series  --param-code ...     原始/聚合序列
    agg     --param-code ...     极值（默认剔除空转与周日）
    idle-check                   量化空转样本对极值的污染
    tightening                   拧紧结果时序点数（与 MySQL 交叉核对用）
    flux "<query>"               只读 Flux 直查
    check                        口径自检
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
import re  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from typing import Any  # noqa: E402

import jac_cli  # noqa: E402
import jac_env  # noqa: E402
import jac_prep  # noqa: E402
import jac_stats  # noqa: E402
import jac_ts  # noqa: E402

# 三个 measurement 的口径（实测，见 dict/ts_dictionary.json）
KNOWN_MEASUREMENTS: dict[str, dict[str, Any]] = {
    "mes_tool_metric": {
        "desc": "工具/设备运行参数",
        "value_field": "value",
        "param_tag": "param_code",
        "has_param": True,
    },
    "mes_env_metric": {
        "desc": "环境温湿度",
        "value_field": "value",
        "param_tag": "param_code",
        "has_param": True,
    },
    "tightening_result": {
        "desc": "拧紧结果的时序投影（无 record_id）",
        "value_field": "final_torque",
        "param_tag": "",
        "has_param": False,
    },
}

# P-TMP 双重语义：PT-* 是喷涂设备（≈141℃），TQ-* 是拧紧工具（≈37.5℃）。
DUAL_SEMANTIC_PARAMS = {"P-TMP"}

# 只读 Flux 的写操作特征（``from(bucket:`` 不算，只看管道写回与运维语句）
# ⚠ 管道是 "|>" 两字符，正则里必须吃掉 ">"，否则 to(bucket:...) 会漏过
_FLUX_WRITE = re.compile(
    r"\|\s*>\s*to\s*\(|\bto\s*\(bucket\s*:|\bdelete\s+from\b|"
    r"\bdrop\s+measurement\b|\bcreate\s+(?:database|bucket|retention)\b|"
    r"\bupdate\s+\w+\s+set\b",
    re.IGNORECASE,
)

_IDENT = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


# --------------------------------------------------------------------------- #
# Flux 构造与执行
# --------------------------------------------------------------------------- #
def _bucket() -> str:
    return jac_env.get("JAC_INFLUXDB_BUCKET", "poc_ts")


def _ident(value: str, what: str) -> str:
    """校验模板标识符（measurement / param_code / equipment）。"""
    if not value:
        raise ValueError(f"{what} 不能为空")
    if not _IDENT.match(value):
        raise ValueError(
            f"{what}={value!r} 含非法字符；只允许字母数字与 _ . -（≤64 字符）")
    return value


def _flux_str(value: str) -> str:
    """Flux 字符串转义。其余标识符都走 _ident 白名单，只有它需要转义。"""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _as_dt(value: Any) -> datetime | None:
    """把 Influx 返回的时间（datetime 或 ns 整数）统一成 datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value) / 1e9, tz=timezone.utc)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _last_time(measurement: str) -> datetime | None:
    """measurement 里最后一条记录的时间。

    ``max()`` 不能直接聚合 ``_time``（会报 ``no column "_value" exists``），
    必须先 ``duplicate`` 成 ``_value`` 再 ``group() |> max()``。
    这是唯一可靠的"数据末尾"锚点——用 ``now()`` 会得到空窗。
    """
    flux = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f'  |> range(start: 2026-01-01T00:00:00Z)\n'
        f'  |> filter(fn: (r) => r._measurement == "{_flux_str(measurement)}")\n'
        f'  |> keep(columns: ["_time"])\n'
        f'  |> duplicate(column: "_time", as: "_value")\n'
        f'  |> group()\n'
        f'  |> max()'
    )
    rows = jac_ts.query(flux)
    return _as_dt(rows[0].get("_value")) if rows else None


def _bounds(measurement: str, days: int,
            start: str = "", end: str = "") -> tuple[str, str, dict[str, Any]]:
    """生成 RFC3339 的 ``(start, stop)`` 与窗口说明。"""
    if end:
        end_dt = _as_dt(end)
    else:
        end_dt = _last_time(measurement) or datetime.now(timezone.utc)
    if end_dt is None:
        end_dt = datetime.now(timezone.utc)
    start_dt = _as_dt(start) if start else end_dt - timedelta(days=max(1, days))
    if start_dt is None:
        start_dt = end_dt - timedelta(days=max(1, days))
    return (
        jac_ts.to_rfc3339(start_dt),
        jac_ts.to_rfc3339(end_dt),
        {"start": jac_ts.to_rfc3339(start_dt), "stop": jac_ts.to_rfc3339(end_dt),
         "days": max(1, days),
         "anchor_note": "窗口以数据末尾为锚点，不是 now()"},
    )


def _measurement_filters(measurement: str, field: str = "",
                         param_code: str = "",
                         equipment: str = "") -> str:
    """拼 measurement / field / param_code / equipment 的 filter 链。"""
    parts = [f'r._measurement == "{_flux_str(measurement)}"']
    if field:
        parts.append(f'r._field == "{_flux_str(field)}"')
    if param_code:
        parts.append(f'r.param_code == "{_flux_str(param_code)}"')
    if equipment:
        parts.append(f'r.equipment == "{_flux_str(equipment)}"')
    cond = " and ".join(parts)
    return f"  |> filter(fn: (r) => {cond})\n"


def _value_field(measurement: str) -> str:
    return KNOWN_MEASUREMENTS.get(measurement, {}).get("value_field", "value")


def _need_equipment(measurement: str, param_code: str, equipment: str) -> bool:
    """P-TMP 这类双重语义参数必须先按设备过滤。"""
    return bool(param_code) and param_code in DUAL_SEMANTIC_PARAMS and not equipment


def _equipment_means(measurement: str, param_code: str, start: str,
                     stop: str) -> list[dict[str, Any]]:
    """按 equipment 分组求均值，用于在 need_filter 时给出可选项。"""
    flux = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f"  |> {jac_ts.window(start, stop)}\n"
        + _measurement_filters(measurement, _value_field(measurement), param_code)
        + '  |> group(columns: ["equipment"])\n'
        f"  |> mean()"
    )
    rows = jac_ts.query(flux)
    out = []
    for r in rows:
        try:
            val = float(r.get("_value"))
        except (TypeError, ValueError):
            continue
        out.append({"equipment": r.get("equipment"), "mean": round(val, 3)})
    return sorted(out, key=lambda x: -(x["mean"] or 0))


# --------------------------------------------------------------------------- #
# 子命令实现
# --------------------------------------------------------------------------- #
def _measurements(args: argparse.Namespace) -> dict[str, Any]:
    """列出 bucket 内全部 measurement。"""
    names = jac_ts.measurements()
    return jac_cli.ok({
        "bucket": _bucket(),
        "org": jac_env.get("JAC_INFLUXDB_ORG", "shiyu"),
        "measurements": names,
        "known": {k: v["desc"] for k, v in KNOWN_MEASUREMENTS.items()},
        "unexpected": [n for n in names if n not in KNOWN_MEASUREMENTS],
    })


def _params(args: argparse.Namespace) -> dict[str, Any]:
    """列出 param_code（bucket 级 tag，跨 measurement 汇总）。

    ⚠ ``schema.tagValues`` 是 **bucket 级**的：``param_codes()`` 返回的 11 个
    代码里 ``P-TMT`` 其实只存在于 ``mes_env_metric``（环境温度），
    不在 ``mes_tool_metric``。想知道某个 param 到底住在哪，用 ``matrix``。
    """
    measurement = args.measurement or "mes_tool_metric"
    codes = jac_ts.param_codes(measurement)
    dual = [c for c in codes if c in DUAL_SEMANTIC_PARAMS]
    return jac_cli.ok({
        "measurement": measurement,
        "param_code_count": len(codes),
        "param_codes": codes,
        "dual_semantic": dual,
        "note": ("tagValues 是 bucket 级的，不是 measurement 级；"
                 "P-TMT（环境温度）住在 mes_env_metric，用 matrix 查真实归属。"),
    })


def _matrix(args: argparse.Namespace) -> dict[str, Any]:
    """param_code → measurement / equipment / 点数的归属矩阵。

    这是**最容易漏的一步**：``P-HV`` 只挂在 ``PT-*`` 上，拿 ``TQ-016`` 去查
    会得到 0 行 —— 看起来像数据缺失，其实是用错了设备。取数前先跑这个。
    """
    targets = ([args.measurement] if args.measurement
               else [m for m, meta in KNOWN_MEASUREMENTS.items() if meta["has_param"]])
    rows: list[dict[str, Any]] = []
    for meas in targets:
        start, stop, _ = _bounds(meas, args.days or 90, args.start, args.end)
        flux = (
            f'from(bucket: "{_flux_str(_bucket())}")\n'
            f"  |> {jac_ts.window(start, stop)}\n"
            + _measurement_filters(meas, _value_field(meas))
            + '  |> group(columns: ["param_code", "equipment"])\n'
            "  |> count()"
        )
        for r in jac_ts.query(flux):
            rows.append({
                "measurement": meas,
                "param_code": r.get("param_code"),
                "equipment": r.get("equipment"),
                "points": int(r.get("_value") or 0),
            })

    by_param: dict[str, dict[str, Any]] = {}
    for r in rows:
        item = by_param.setdefault(r["param_code"] or "(无 param_code)",
                                   {"measurements": set(), "equipment": set(),
                                    "points": 0})
        item["measurements"].add(r["measurement"])
        if r["equipment"]:
            item["equipment"].add(r["equipment"])
        item["points"] += r["points"]

    declared = set(jac_ts.param_codes())
    return jac_cli.ok({
        "window_days": args.days or 90,
        "params": {k: {"measurements": sorted(v["measurements"]),
                       "equipment": sorted(v["equipment"]),
                       "n_equipment": len(v["equipment"]),
                       "points": v["points"]}
                   for k, v in sorted(by_param.items())},
        "declared_but_empty": sorted(declared - set(by_param)),
        "note": ("declared_but_empty 非空表示 tag 字典里有这个代码，"
                 "但窗口内没有任何数据点；不要当成 0 值参与计算。"),
        "caveats": [jac_prep.WARNINGS["dual_projection"]
                    if "tightening_result" in targets else ""],
    })


def _profile(args: argparse.Namespace) -> dict[str, Any]:
    """趋势画像：日均值序列 + 线性斜率 + R² + 方向。"""
    measurement = args.measurement or "mes_tool_metric"
    param_code = _ident(args.param_code, "param_code")
    equipment = _ident(args.equipment, "equipment") if args.equipment else ""
    start, stop, win = _bounds(measurement, args.days or 30, args.start, args.end)

    if _need_equipment(measurement, param_code, equipment):
        return jac_cli.fail(
            f"{param_code} 是双重语义参数，必须指定 --equipment 才能算均值",
            kind="need_filter",
            hint="从 candidates 里挑一个设备代码重试",
            candidates=_equipment_means(measurement, param_code, start, stop),
        )

    flux = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f"  |> {jac_ts.window(start, stop)}\n"
        + _measurement_filters(measurement, _value_field(measurement),
                               param_code, equipment)
        + "  |> aggregateWindow(every: 1d, fn: mean, createEmpty: false)\n"
    )
    rows = jac_ts.query(flux)

    daily: list[dict[str, Any]] = []
    for r in rows:
        ts = _as_dt(r.get("_time"))
        try:
            val = float(r.get("_value"))
        except (TypeError, ValueError):
            continue
        if ts is None:
            continue
        daily.append({"date": ts.strftime("%Y-%m-%d"), "value": round(val, 4)})
    daily.sort(key=lambda x: x["date"])
    # 去重（多 series 聚合后同一天可能出现多行）
    merged: dict[str, list[float]] = {}
    for d in daily:
        merged.setdefault(d["date"], []).append(d["value"])
    series = [{"date": k, "value": round(sum(v) / len(v), 4)}
              for k, v in sorted(merged.items())]
    values = [s["value"] for s in series]

    trend: dict[str, Any] = {"n_days": len(values)}
    if len(values) >= 3:
        slope, r2 = _linfit(list(range(len(values))), values)
        trend.update({
            "slope_per_day": round(slope, 6) if slope is not None else None,
            "r_squared": round(r2, 4) if r2 is not None else None,
            "direction": jac_stats.trend_direction(values),
            "verdict": _trend_verdict(slope, r2, values),
        })
    else:
        trend["verdict"] = "样本天数不足 3 天，不做趋势判断"

    summary = {"n_days": len(values)}
    if values:
        summary.update({
            "mean": round(sum(values) / len(values), 4),
            "min": round(min(values), 4), "max": round(max(values), 4),
            "first": series[0], "last": series[-1],
            "delta": round(series[-1]["value"] - series[0]["value"], 4),
        })

    return jac_cli.ok({
        "measurement": measurement, "param_code": param_code,
        "equipment": equipment or "(未过滤)",
        "window": win, "summary": summary, "trend": trend,
        "series": series[-60:],
        "caveats": [
            "日均值来自 aggregateWindow(every: 1d)，仍含空转时段；"
            "要算极值/波动请用 agg 子命令做生产时段过滤",
            jac_prep.WARNINGS["dual_projection"] if measurement == "tightening_result" else "",
        ],
    })


def _series(args: argparse.Namespace) -> dict[str, Any]:
    """取原始或聚合序列（供画图/自查）。"""
    measurement = args.measurement or "mes_tool_metric"
    param_code = _ident(args.param_code, "param_code") if args.param_code else ""
    equipment = _ident(args.equipment, "equipment") if args.equipment else ""
    field = args.field or _value_field(measurement)
    start, stop, win = _bounds(measurement, args.days or 7, args.start, args.end)

    flux = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f"  |> {jac_ts.window(start, stop)}\n"
        + _measurement_filters(measurement, field, param_code, equipment)
    )
    if args.every:
        flux += f'  |> aggregateWindow(every: {args.every}, fn: mean, createEmpty: false)\n'
    flux += f"  |> limit(n: {int(args.limit or 50)})"

    rows = jac_ts.query(flux)
    out = []
    for r in rows:
        ts = _as_dt(r.get("_time"))
        out.append({"time": ts.strftime("%Y-%m-%d %H:%M:%S") if ts else None,
                    "value": r.get("_value"),
                    "equipment": r.get("equipment"),
                    "param_code": r.get("param_code")})
    return jac_cli.ok({
        "measurement": measurement, "field": field,
        "param_code": param_code or "(全部)", "equipment": equipment or "(全部)",
        "window": win, "every": args.every or "(原始点)",
        "row_count": len(out), "rows": out,
        "hint": ("0 行通常不是数据缺失，而是设备挂错："
                 "P-CUR/P-SPD/P-TMP 只在 TQ-*，P-CURW/P-CYC/P-FORC 只在 WD-*，"
                 "P-FLOW/P-HUM/P-HV 只在 PT-*，P-TMT(环境) 只在 mes_env_metric。"
                 "先用 matrix 子命令核对归属。" if not out else ""),
    })


def _agg(args: argparse.Namespace) -> dict[str, Any]:
    """极值/波动，默认先剔除空转与周日样本。"""
    measurement = args.measurement or "mes_tool_metric"
    param_code = _ident(args.param_code, "param_code")
    equipment = _ident(args.equipment, "equipment") if args.equipment else ""
    start, stop, win = _bounds(measurement, args.days or 30, args.start, args.end)

    if _need_equipment(measurement, param_code, equipment):
        return jac_cli.fail(
            f"{param_code} 是双重语义参数，必须指定 --equipment",
            kind="need_filter",
            hint="从 candidates 里挑一个设备代码重试",
            candidates=_equipment_means(measurement, param_code, start, stop),
        )

    flux = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f"  |> {jac_ts.window(start, stop)}\n"
        + _measurement_filters(measurement, _value_field(measurement),
                               param_code, equipment)
    )
    rows = jac_ts.query(flux)
    for r in rows:
        r["_time"] = _as_dt(r.get("_time"))

    raw_vals = _floats(r.get("_value") for r in rows)
    kept = jac_prep.filter_production_samples(rows, "_time", shift=args.shift or None) \
        if not args.no_filter else rows
    kept_vals = _floats(r.get("_value") for r in kept)

    def _stat(vals: list[float]) -> dict[str, Any]:
        if not vals:
            return {"n": 0}
        desc = jac_stats.describe(vals)
        # ⚠ describe() 的键是 sigma / sigma_overall，没有 std
        return {"n": len(vals), "min": round(min(vals), 4),
                "max": round(max(vals), 4),
                "mean": round(sum(vals) / len(vals), 4),
                "sigma_within": desc.get("sigma"),
                "sigma_overall": desc.get("sigma_overall")}

    return jac_cli.ok({
        "measurement": measurement, "param_code": param_code,
        "equipment": equipment or "(未过滤)", "window": win,
        "stat_requested": args.stat,
        "production_samples": _stat(kept_vals),
        "all_samples": _stat(raw_vals),
        "filtered_out": len(raw_vals) - len(kept_vals),
        "caveats": [jac_prep.WARNINGS["idle"], jac_prep.WARNINGS["sunday"]]
        if not args.no_filter else ["已关闭生产时段过滤（--no-filter），极值可能被空转样本污染"],
    })


def _idle_check(args: argparse.Namespace) -> dict[str, Any]:
    """量化空转样本对极值的影响（同一参数两组对比）。"""
    measurement = args.measurement or "mes_tool_metric"
    param_code = _ident(args.param_code, "param_code")
    equipment = _ident(args.equipment, "equipment") if args.equipment else ""
    start, stop, win = _bounds(measurement, args.days or 30, args.start, args.end)

    if _need_equipment(measurement, param_code, equipment):
        return jac_cli.fail(
            f"{param_code} 是双重语义参数，必须指定 --equipment",
            kind="need_filter",
            candidates=_equipment_means(measurement, param_code, start, stop))

    flux = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f"  |> {jac_ts.window(start, stop)}\n"
        + _measurement_filters(measurement, _value_field(measurement),
                               param_code, equipment)
    )
    rows = jac_ts.query(flux)
    for r in rows:
        r["_time"] = _as_dt(r.get("_time"))
    rows = [r for r in rows if r["_time"] is not None]

    prod = jac_prep.filter_production_samples(rows, "_time")
    idle = [r for r in rows if r not in prod]  # 引用比较足够（未复制行）

    def _stat(items: list[dict[str, Any]]) -> dict[str, Any]:
        vals = _floats(r.get("_value") for r in items)
        if not vals:
            return {"n": 0}
        return {"n": len(vals), "min": round(min(vals), 4),
                "max": round(max(vals), 4),
                "mean": round(sum(vals) / len(vals), 4)}

    p, i, allstat = _stat(prod), _stat(idle), _stat(rows)
    # 三条极差口径必须分清：生产样本 / 空转样本 / 全样本（两组并集）
    span_p = (p["max"] - p["min"]) if p.get("n") else None
    span_i = (i["max"] - i["min"]) if i.get("n") else None
    span_all = (allstat["max"] - allstat["min"]) if allstat.get("n") else None
    inflation = (round((span_all - span_p) / span_p * 100, 2)
                 if span_p and span_all is not None and span_p > 0 else None)
    if inflation is None:
        verdict = "样本不足，无法比较"
    elif inflation > 1:
        verdict = f"空转样本把极差放大了 {inflation:.1f}%，算极值/波动前必须剔除"
    else:
        verdict = "空转样本未显著放大极差（≤1%）"
    return jac_cli.ok({
        "measurement": measurement, "param_code": param_code,
        "equipment": equipment or "(未过滤)", "window": win,
        "production": p, "idle_or_sunday": i, "all_samples": allstat,
        "idle_share_pct": round(len(idle) / len(rows) * 100, 3) if rows else None,
        "span_production": round(span_p, 4) if span_p is not None else None,
        "span_idle": round(span_i, 4) if span_i is not None else None,
        "span_all": round(span_all, 4) if span_all is not None else None,
        "span_inflation_pct": inflation,
        "verdict": verdict,
    })


def _tightening(args: argparse.Namespace) -> dict[str, Any]:
    """拧紧结果时序：每天点数 + 总量（与 MySQL 交叉核对，不相加）。"""
    measurement = "tightening_result"
    start, stop, win = _bounds(measurement, args.days or 30, args.start, args.end)
    # 一个 Point 有 5 个 field，会把结果摊成 5 行；锁一个 field 才是"点数"
    base = (
        f'from(bucket: "{_flux_str(_bucket())}")\n'
        f"  |> {jac_ts.window(start, stop)}\n"
        f'  |> filter(fn: (r) => r._measurement == "tightening_result" '
        f'and r._field == "ok")\n'
    )
    total_rows = jac_ts.query(base + "  |> group()\n  |> count()")
    total = int(total_rows[0]["_value"]) if total_rows else 0

    daily_rows = jac_ts.query(
        base + "  |> group()\n"
        "  |> aggregateWindow(every: 1d, fn: count, createEmpty: false)")
    daily = []
    for r in daily_rows:
        ts = _as_dt(r.get("_time"))
        try:
            n = int(r.get("_value") or 0)
        except (TypeError, ValueError):
            n = 0
        daily.append({"date": ts.strftime("%Y-%m-%d") if ts else None, "n": n})
    daily.sort(key=lambda x: x["date"] or "")

    return jac_cli.ok({
        "measurement": measurement, "window": win,
        "total_points": total,
        "n_days": len(daily),
        "daily": daily,
        "caveats": [jac_prep.WARNINGS["dual_projection"],
                    "tightening_result 没有 record_id tag，"
                    "与 MySQL 逐行对齐只能用 (ts, point_id, tool_id) 三元组"],
    })


def _flux(args: argparse.Namespace) -> dict[str, Any]:
    """只读 Flux 直查（拒绝写回/运维语句）。"""
    query_text = (args.query or "").strip()
    if not query_text:
        raise ValueError("Flux 为空")
    hit = _FLUX_WRITE.search(query_text)
    if hit:
        raise PermissionError(
            f"检测到写操作 {hit.group(0)!r}，本技能只读，拒绝执行。")
    rows = jac_ts.query(query_text)
    out = []
    for r in rows[: int(args.limit or 50)]:
        item = dict(r)
        ts = _as_dt(item.get("_time"))
        if ts is not None:
            item["_time"] = ts.strftime("%Y-%m-%d %H:%M:%S")
        out.append(item)
    return jac_cli.ok({
        "flux": query_text, "row_count": len(rows),
        "returned": len(out), "rows": out,
        "truncated": len(rows) > len(out),
    })


def _check(args: argparse.Namespace) -> dict[str, Any]:
    """口径自检：把提示词里的红线变成机器断言。"""
    problems: list[str] = []
    checks: dict[str, Any] = {}

    # 1) measurement 清单
    try:
        names = jac_ts.measurements()
        checks["measurements"] = names
        missing = [m for m in KNOWN_MEASUREMENTS if m not in names]
        if missing:
            problems.append(f"缺 measurement：{missing}")
    except Exception as exc:  # noqa: BLE001 —— 自检本身不能把整条命令打挂
        problems.append(f"measurements 查询失败：{type(exc).__name__}: {exc}")
        names = []

    # 2) param_code 数量
    try:
        codes = jac_ts.param_codes()
        checks["param_codes"] = {"count": len(codes), "values": codes}
        if len(codes) != 11:
            problems.append(f"param_code 应为 11 个，实际 {len(codes)} 个")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"param_code 查询失败：{exc}")

    # 3) P-TMP 双重语义：组均值比 >2 就必须按设备过滤
    try:
        start, stop, _ = _bounds("mes_tool_metric", 30)
        means = _equipment_means("mes_tool_metric", "P-TMP", start, stop)
        pt = [m["mean"] for m in means if str(m["equipment"]).startswith("PT")]
        tq = [m["mean"] for m in means if str(m["equipment"]).startswith("TQ")]
        ratio = (round((sum(pt) / len(pt)) / (sum(tq) / len(tq)), 3)
                 if pt and tq and sum(tq) else None)
        checks["ptmp_dual_semantic"] = {
            "n_equipment": len(means), "pt_mean": round(sum(pt) / len(pt), 3) if pt else None,
            "tq_mean": round(sum(tq) / len(tq), 3) if tq else None,
            "group_mean_ratio": ratio,
        }
        if ratio is None:
            problems.append("P-TMP 双重语义校验取不到 PT/TQ 两组均值")
        elif ratio < 2:
            problems.append(f"P-TMP 组均值比只有 {ratio}（应 >2），双重语义可能已消失")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"P-TMP 双语义校验失败：{exc}")

    # 4) tightening_result 的 tag/field（确认没有 record_id）
    try:
        bucket = _flux_str(_bucket())
        tag_rows = jac_ts.query(
            f'import "influxdata/influxdb/schema"\n'
            f'schema.tagKeys(bucket: "{bucket}", '
            f'predicate: (r) => r._measurement == "tightening_result", start: -400d)')
        tags = sorted({str(r["_value"]) for r in tag_rows if r.get("_value")})
        field_rows = jac_ts.query(
            f'import "influxdata/influxdb/schema"\n'
            f'schema.fieldKeys(bucket: "{bucket}", '
            f'predicate: (r) => r._measurement == "tightening_result", start: -400d)')
        fields = sorted({str(r["_value"]) for r in field_rows if r.get("_value")})
        checks["tightening_schema"] = {"tags": tags, "fields": fields}
        if "record_id" in tags:
            problems.append("tightening_result 出现了 record_id tag —— "
                            "请更新口径说明（原文档说它没有）")
        for must in ("point_id", "tool_id", "shift"):
            if must not in tags:
                problems.append(f"tightening_result 缺 tag {must}")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"tightening_result schema 查询失败：{exc}")

    # 5) 空转样本占比（以 mes_env_metric 为例，成本低）
    try:
        start, stop, _ = _bounds("mes_env_metric", 2)
        rows = jac_ts.query(
            f'from(bucket: "{_flux_str(_bucket())}")\n'
            f"  |> {jac_ts.window(start, stop)}\n"
            f'  |> filter(fn: (r) => r._measurement == "mes_env_metric" '
            f'and r._field == "value")')
        for r in rows:
            r["_time"] = _as_dt(r.get("_time"))
        rows = [r for r in rows if r["_time"]]
        kept = jac_prep.filter_production_samples(rows, "_time")
        share = round((len(rows) - len(kept)) / len(rows) * 100, 2) if rows else None
        checks["idle_share_pct_2d_env"] = share
        if share is not None and share <= 0:
            problems.append("近 2 天没有空转样本 —— 生产时段过滤可能失效，"
                            "请确认数据生成是否连续采集")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"空转占比校验失败：{exc}")

    return jac_cli.ok({"checks": checks, "problems": problems,
                       "status": "ok" if not problems else "warn"})


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _floats(values: Any) -> list[float]:
    out: list[float] = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != f:  # NaN
            continue
        out.append(f)
    return out


def _linfit(xs: list[float], ys: list[float]) -> tuple[float | None, float | None]:
    """最小二乘直线，返回 (斜率, R²)。

    不用 ``jac_stats.linear_fit``：它返回的 dict 里带 lambda，不能 JSON 序列化。
    """
    n = len(xs)
    if n < 2:
        return None, None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None, None
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r2 = 1 - ss_res / ss_tot if ss_tot else None
    return slope, r2


def _trend_verdict(slope: float | None, r2: float | None,
                   values: list[float]) -> str:
    """趋势结论必须带 R² 门槛，否则"看不出趋势"会被误读成"平稳"。"""
    if slope is None or r2 is None:
        return "趋势无法判定（样本不足）"
    if r2 < 0.3:
        return f"R²={r2:.2f} 过低，看不出趋势（不能据此说平稳）"
    total = values[-1] - values[0]
    if slope > 0:
        return f"上升趋势，{len(values)} 天累计 +{total:.4g}（R²={r2:.2f}）"
    if slope < 0:
        return f"下降趋势，{len(values)} 天累计 {total:.4g}（R²={r2:.2f}）"
    return "斜率≈0，平稳"


_HANDLERS = {
    "measurements": _measurements,
    "params": _params,
    "matrix": _matrix,
    "profile": _profile,
    "series": _series,
    "agg": _agg,
    "idle-check": _idle_check,
    "tightening": _tightening,
    "flux": _flux,
    "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    """子命令行解析器。"""
    ap = jac_cli.build_parser("江淮尊界 S800 时序库（InfluxDB poc_ts）探查与聚合")

    # ⚠ 不能复用同一个父 parser 实例：argparse.set_defaults() 会直接改写
    # **共享 action 对象**的 default，一旦复用，所有子命令的 --days 都会变成
    # 最后一个子命令设的值（实测：matrix 想要 90，实际拿到 30）。
    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    sub.add_parser("measurements", parents=[common()], help="measurement 清单")
    p = sub.add_parser("params", parents=[common()], help="11 个 param_code")
    p.add_argument("--measurement", default="mes_tool_metric")

    p = sub.add_parser("matrix", parents=[common()],
                       help="param → measurement/设备 归属矩阵（取数前必跑）")
    p.add_argument("--measurement", default="",
                   help="留空=遍历所有带 param_code 的 measurement")
    p.add_argument("--start", default="")
    p.add_argument("--end", default="")
    p.set_defaults(days=90)

    p = sub.add_parser("profile", parents=[common()], help="趋势画像（日均+斜率+R²）")
    p.add_argument("--param-code", required=True, help="如 P-TMP")
    p.add_argument("--equipment", default="", help="设备代码；P-TMP 必填")
    p.add_argument("--measurement", default="mes_tool_metric")
    p.add_argument("--start", default="", help="起始日期（默认按 --days 从数据末尾回溯）")
    p.add_argument("--end", default="")
    p.set_defaults(days=30)

    p = sub.add_parser("series", parents=[common()], help="原始/聚合序列")
    p.add_argument("--param-code", default="")
    p.add_argument("--equipment", default="")
    p.add_argument("--field", default="", help="默认按 measurement 取，如 final_torque")
    p.add_argument("--measurement", default="mes_tool_metric")
    p.add_argument("--every", default="", help="聚合窗口，如 1h / 1d；留空取原始点")
    p.add_argument("--start", default="")
    p.add_argument("--end", default="")
    p.set_defaults(days=7)

    p = sub.add_parser("agg", parents=[common()], help="极值/波动（默认剔除空转）")
    p.add_argument("--param-code", required=True)
    p.add_argument("--equipment", default="")
    p.add_argument("--measurement", default="mes_tool_metric")
    p.add_argument("--stat", default="min", choices=["min", "max", "mean", "all"])
    p.add_argument("--shift", default="", choices=["", "A", "B"])
    p.add_argument("--no-filter", action="store_true",
                   help="关闭生产时段过滤（仅用于对比空转污染）")
    p.add_argument("--start", default="")
    p.add_argument("--end", default="")
    p.set_defaults(days=30)

    p = sub.add_parser("idle-check", parents=[common()], help="量化空转污染")
    p.add_argument("--param-code", default="P-TMP")
    p.add_argument("--equipment", default="")
    p.add_argument("--measurement", default="mes_tool_metric")
    p.add_argument("--start", default="")
    p.add_argument("--end", default="")
    p.set_defaults(days=30)

    p = sub.add_parser("tightening", parents=[common()], help="拧紧结果时序点数")
    p.add_argument("--start", default="")
    p.add_argument("--end", default="")
    p.set_defaults(days=30)

    p = sub.add_parser("flux", parents=[common()], help="只读 Flux 直查")
    p.add_argument("query", help="完整 Flux 语句")

    sub.add_parser("check", parents=[common()], help="口径自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    """按子命令分派。"""
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
