# -*- coding: utf-8 -*-
"""jac-spc :: 涂装车间工艺参数 SPC 与能力分析。

真源
----
MySQL ``jac_paint_mes.mes_paint_param_result``（230,048 条 = 4,108 台车 × 56 点）。
实测值列是 ``measure_value``，时间列是 ``ts``，状态是 ``status_code``。

设计要点
--------
* 规格限只来自 ``conf/jac_spec_limits.json``（origin: mes_paint_process_spec），
  永不从数据反推；
* Cpk（组内 σ）与 Ppk（整体 σ）成对输出，差距 >0.3 视为组间偏移；
* 控制限描述过程自身波动，与规格限不是一回事；
* ``spc_rules`` 的 ``status="insufficient"`` 一律翻译成"不判定"；
* 窗口以**数据最后一条**为锚点，不用 now()，否则历史数据会查出空集。

子命令
------
    capability [--point-id] [--days] [--shift] [--by shift|batch|equipment|operator]
    point      POINT_ID
    chart      --point-id [--days] [--subgroup]
    rules      [--point-id] [--days] [--top]
    trend      --point-id [--days] [--bucket day|shift]
    histogram  --point-id [--days] [--bins]
    check
"""
from __future__ import annotations

import pathlib
import statistics
import sys
from datetime import datetime, timedelta
from typing import Any, Sequence

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_prep  # noqa: E402
import jac_specs  # noqa: E402
import jac_stats  # noqa: E402

TABLE = "mes_paint_param_result"
MIN_POINTS = 8  # 少于这个数不判异
# Xbar-R 的 D3/D4 常数（n=2..10）
_D3D4 = {2: (0.0, 3.267), 3: (0.0, 2.574), 4: (0.0, 2.282), 5: (0.0, 2.114),
         6: (0.0, 2.004), 7: (0.076, 1.924), 8: (0.136, 1.864),
         9: (0.184, 1.816), 10: (0.223, 1.777)}

CAVEATS_BASE = [
    "规格限来源 = conf/jac_spec_limits.json（origin: mes_paint_process_spec），"
    "不是从数据 ±3σ 反推",
    "Cpk 用组内 σ（移动极差），Ppk 用整体 σ；差距 >0.3 说明存在组间偏移",
    "控制限描述过程自身波动，与规格限不是一回事，不能互相替代",
    "时间窗口以数据末条为锚点，避免历史数据被 now() 截成空集",
]


# --------------------------------------------------------------------------- #
# 取数
# --------------------------------------------------------------------------- #
def _anchor() -> datetime:
    row = jac_db.query_one(f"SELECT MAX(ts) AS b FROM {TABLE}") or {}
    return row.get("b") or datetime.now()


def _window(days: int) -> tuple[datetime | None, datetime | None]:
    if days <= 0:
        return None, None
    end = _anchor()
    return end - timedelta(days=days), end + timedelta(seconds=1)


def _days(args: argparse.Namespace, default: int = 30) -> int:
    raw = getattr(args, "days", None)
    return default if raw is None else int(raw)


def _fetch(point_id: str | None, days: int, *, shift: str | None = None,
           extra_cols: Sequence[str] = ()) -> list[dict[str, Any]]:
    start, end = _window(days)
    cols = ", ".join(["ts", "point_id", "measure_value AS v", "status_code"]
                     + list(extra_cols))
    sql = f"SELECT {cols} FROM {TABLE} WHERE measure_value IS NOT NULL"
    params: list[Any] = []
    if start is not None and end is not None:
        sql += " AND ts >= %s AND ts < %s"
        params += [start, end]
    if point_id:
        sql += " AND point_id = %s"
        params.append(point_id)
    if shift:
        sql += " AND shift = %s"
        params.append(shift.upper())
    sql += " ORDER BY ts"
    return jac_db.query(sql, params, limit=None)


def _prod_rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return jac_prep.filter_production_samples(rows, "ts")


def _values(rows: Sequence[dict[str, Any]]) -> list[float]:
    return [float(r["v"]) for r in _prod_rows(rows) if r.get("v") is not None]


def _caveats(point_id: str | None = None) -> list[str]:
    out = list(CAVEATS_BASE)
    out.append("生产日/样本过滤使用统一生产日历（手动覆盖优先于 MES 排产日历；默认种子基线为 79 生产日）")
    if point_id:
        p = jac_dict.point(point_id) or {}
        if p.get("nature") == "建议":
            out.append(f"{point_id} 的限值性质是【建议】，未经标定，不得直接作停机判据")
    return out


def _sigma_note(cap: dict[str, Any]) -> dict[str, Any]:
    cpk, ppk = cap.get("cpk"), cap.get("ppk")
    if cpk is None or ppk is None:
        return {}
    gap = round(cpk - ppk, 3)
    if gap > 0.3:
        verdict = "组间偏移明显：过程本身很稳，但班次/批次/设备之间存在系统性差异"
    elif gap > 0.15:
        verdict = "存在一定组间偏移，建议按 shift 或 batch 拆分复核"
    else:
        verdict = "组内与整体一致，波动主要来自随机因素"
    return {"cpk_minus_ppk": gap, "between_group_diagnosis": verdict}


# --------------------------------------------------------------------------- #
# capability
# --------------------------------------------------------------------------- #
def _cap_one(point_id: str, values: list[float],
             extra: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        cap = jac_specs.capability(point_id, values)
    except (KeyError, ValueError) as exc:
        return {"point_id": point_id, "error": f"{type(exc).__name__}: {exc}"}
    out = dict(cap)
    out.update(_sigma_note(cap))
    if extra:
        out.update(extra)
    return out


def _capability(args: argparse.Namespace) -> dict[str, Any]:
    days = _days(args)
    if args.point_id:
        pid = args.point_id.strip().upper()
        if jac_dict.point(pid) is None:
            return jac_cli.fail(
                f"点号 {args.point_id!r} 不存在", kind="bad_input",
                hint="用 jac-point-catalog 的 list 子命令查有效点号",
                valid_point_ids=jac_dict.point_ids(),
            )
        group_col = {"shift": "shift", "batch": "batch_no",
                     "equipment": "equipment_id", "operator": "operator_id"}.get(args.by or "")
        rows = _fetch(pid, days, shift=args.shift,
                      extra_cols=(group_col,) if group_col else ())
        values = _values(rows)
        if not values:
            return jac_cli.fail(
                f"{pid} 在最近 {days} 天内没有数据", kind="bad_input",
                hint="放宽 --days，或确认该点是否有测量记录",
            )
        payload: dict[str, Any] = {
            "point_id": pid, "label": jac_dict.label(pid),
            "window_days": days, "shift": args.shift,
            "capability": _cap_one(pid, values),
            "caveats": _caveats(pid),
        }
        if group_col:
            groups: dict[str, list[float]] = {}
            for r in _prod_rows(rows):
                if r.get("v") is None:
                    continue
                key = str(r.get(group_col) or "—")
                groups.setdefault(key, []).append(float(r["v"]))
            payload["by"] = args.by
            payload["group_field"] = group_col
            payload["groups"] = [
                _cap_one(pid, vals, {"group": g, "group_field": group_col})
                for g, vals in sorted(groups.items())
            ]
            payload["groups_note"] = (
                "每组各自算 Cpk/Ppk；若各组 Cpk 都高而总体 Ppk 低，"
                "偏移就来自这个维度"
            )
        return jac_cli.ok(payload)

    # 全 56 点能力看板：一次取数，按点分组
    rows = _fetch(None, days, shift=args.shift)
    grouped: dict[str, list[float]] = {}
    for r in _prod_rows(rows):
        if r.get("v") is None:
            continue
        grouped.setdefault(str(r["point_id"]), []).append(float(r["v"]))
    table = [_cap_one(pid, vals) for pid, vals in sorted(grouped.items())]
    ok_rows = [t for t in table if "error" not in t and t.get("cpk") is not None]
    cpks = sorted(t["cpk"] for t in ok_rows)
    below = [t["point_id"] for t in ok_rows if t["cpk"] < 1.33]
    worst = sorted(ok_rows, key=lambda t: t["cpk"])[:5]
    return jac_cli.ok({
        "window_days": days, "shift": args.shift,
        "n_points": len(table), "n_evaluated": len(ok_rows),
        "errors": [t for t in table if "error" in t][:5],
        "cpk_min": cpks[0] if cpks else None,
        "cpk_median": round(statistics.median(cpks), 3) if cpks else None,
        "cpk_max": cpks[-1] if cpks else None,
        "n_below_133": len(below),
        "below_133_point_ids": below[:12],
        "worst_5": [{"point_id": t["point_id"], "cpk": t["cpk"], "ppk": t["ppk"],
                     "grade": t["grade"]} for t in worst],
        "points": table,
        "threshold_note": "Cpk<1.33 视为能力不足（IATF 16949 常用门槛）",
        "caveats": _caveats(),
    })


def _point(args: argparse.Namespace) -> dict[str, Any]:
    """``point MQ-03``：单点能力快捷入口。"""
    if not getattr(args, "point_id", None):
        return jac_cli.fail("缺少点号", kind="bad_input",
                            hint="用法：point MQ-03 或 point --point-id MQ-03")
    args.by = None
    return _capability(args)


# --------------------------------------------------------------------------- #
# chart
# --------------------------------------------------------------------------- #
R1_ALPHA = 0.0027
R1_EXCESS_FLAG = 2.0

READING_GUIDE = [
    "R1（超 3σ）无滑动窗口，可与正态期望 0.27% 直接比较，是主判据",
    "R2–R8 都用滑动窗口，每滑动一步就可能再记一次事件，事件数会膨胀，"
    "只能做描述性参考",
    "单值数据上跑 R4/R7/R8 容易命中，不要当异常证据",
    "verdict 只看 R1 的超额比例；信号多但 R1 不超标 → signals_present，不是失控",
]


def _chart(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    days = _days(args)
    rows = _fetch(pid, days)
    values = _values(rows)
    if not values:
        return jac_cli.fail(f"{pid} 在最近 {days} 天内没有数据",
                            kind="bad_input", hint="放宽 --days 或确认点号")
    desc = jac_stats.describe(values)
    sigma = desc.get("sigma") or desc.get("sigma_overall")
    lim = jac_specs.limits(pid) or {}
    spec_ok = lim.get("lsl") is not None and lim.get("usl") is not None

    n_sub = max(1, int(args.subgroup))
    payload: dict[str, Any] = {
        "point_id": pid, "label": jac_dict.label(pid),
        "window_days": days, "n": desc["n"], "mean": desc["mean"],
        "sigma_used": sigma,
        "sigma_semantics": "组内(移动极差)" if desc.get("sigma") else "整体(降级)",
        "min": desc["min"], "max": desc["max"], "median": desc["median"],
        "spec": {"lsl": lim.get("lsl"), "usl": lim.get("usl"),
                 "target": lim.get("target"), "defined": bool(spec_ok),
                 "source": "conf/jac_spec_limits.json (origin: mes_paint_process_spec)"},
    }
    if spec_ok:
        payload["beyond_spec"] = jac_specs.beyond_limits(
            values, float(lim["lsl"]), float(lim["usl"]))
    prod = _prod_rows(rows)
    n_status: dict[str, int] = {}
    for r in prod:
        n_status[str(r.get("status_code"))] = n_status.get(str(r.get("status_code")), 0) + 1
    payload["status_code"] = n_status
    beyond_n = (payload.get("beyond_spec") or {}).get("n_beyond")
    nok = n_status.get("NOK", 0)
    if beyond_n is not None and nok != beyond_n:
        payload["nok_vs_beyond_spec"] = {
            "nok": nok, "beyond_spec": beyond_n, "diff": nok - beyond_n,
            "why": "status_code=NOK 的判定依据不止超规格（还有 E-DEV 等），"
                   "两个口径都要报，别互相替代",
        }

    if n_sub == 1:
        cl = desc["mean"]
        payload.update({
            "chart_type": "I-MR",
            "cl": cl,
            "ucl": round(cl + 3 * sigma, 4) if sigma else None,
            "lcl": round(cl - 3 * sigma, 4) if sigma else None,
            "mr_bar": None,
        })
        chart_values = values
        sigma_for_rules = sigma
    else:
        if n_sub not in _D3D4:
            raise ValueError(f"--subgroup 只支持 2..10，收到 {n_sub}")
        groups = [values[i:i + n_sub] for i in range(0, len(values) - n_sub + 1, n_sub)]
        xbars = [sum(g) / len(g) for g in groups]
        ranges = [max(g) - min(g) for g in groups]
        cl = sum(xbars) / len(xbars)
        r_bar = sum(ranges) / len(ranges)
        d3, d4 = _D3D4[n_sub]
        sigma_xbar = (sigma / (n_sub ** 0.5)) if sigma else None
        payload.update({
            "chart_type": f"Xbar-R(n={n_sub})",
            "n_subgroups": len(groups),
            "cl": round(cl, 4),
            "ucl": round(cl + 3 * sigma_xbar, 4) if sigma_xbar else None,
            "lcl": round(cl - 3 * sigma_xbar, 4) if sigma_xbar else None,
            "r_bar": round(r_bar, 4),
            "r_ucl": round(d4 * r_bar, 4),
            "r_lcl": round(d3 * r_bar, 4),
            "out_of_control_subgroups": [
                i for i, x in enumerate(xbars)
                if sigma_xbar and abs(x - cl) > 3 * sigma_xbar],
        })
        chart_values = xbars
        sigma_for_rules = sigma_xbar

    rules = jac_stats.spc_rules(chart_values, cl=payload["cl"], sigma=sigma_for_rules)
    agg = _aggregate_rules(rules)
    payload["rules"] = agg
    payload["r1_check"] = _r1_check(agg, len(chart_values))
    payload["verdict"] = _verdict(agg, len(chart_values))
    payload["reading_guide"] = READING_GUIDE
    payload["caveats"] = _caveats(pid)
    return jac_cli.ok(payload)


def _r1_check(agg: dict[str, Any], n: int) -> dict[str, Any]:
    r1 = agg.get("by_rule", {}).get("R1", {}).get("n_points", 0)
    expected = round(n * R1_ALPHA, 2)
    ratio = round(r1 / expected, 2) if expected else None
    if r1 == 0:
        note = "无超 3σ 点，I 图主判据正常"
    elif ratio is not None and ratio > R1_EXCESS_FLAG:
        note = (f"超 3σ 点数 {r1} 是正态期望 {expected} 的 {ratio} 倍，"
                "尾部超出随机波动，存在真实异常点")
    else:
        note = f"超 3σ 点数 {r1}，与正态期望 {expected} 同一量级，属正常尾量"
    return {"n_points": r1, "expected_by_chance": expected,
            "excess_ratio": ratio, "alpha": R1_ALPHA, "note": note}


def _verdict(agg: dict[str, Any], n: int) -> str:
    if agg.get("status") != "ok":
        return "insufficient"  # SKIP ≠ 受控
    r1 = agg.get("by_rule", {}).get("R1", {}).get("n_points", 0)
    expected = max(n * R1_ALPHA, 1e-9)
    if r1 >= 3 and r1 / expected > R1_EXCESS_FLAG:
        return "out_of_control"
    if agg.get("n_events", 0) == 0:
        return "in_control"
    return "signals_present"


def _aggregate_rules(rules: dict[str, Any]) -> dict[str, Any]:
    by_rule: dict[str, dict[str, Any]] = {}
    all_idx: set[int] = set()
    for v in rules.get("violations", []):
        rid = v["rule"]
        idxs = v.get("indices") or []
        entry = by_rule.setdefault(rid, {"count": 0, "n_points": 0,
                                         "text": v.get("text"),
                                         "first_index": None, "last_index": None})
        entry["count"] += 1
        entry["n_points"] += len(idxs)
        if idxs:
            entry["first_index"] = idxs[0] if entry["first_index"] is None \
                else min(entry["first_index"], idxs[0])
            entry["last_index"] = idxs[-1] if entry["last_index"] is None \
                else max(entry["last_index"], idxs[-1])
        all_idx.update(idxs)
    return {
        "status": rules.get("status"),
        "reason": rules.get("reason"),
        "n_events": len(rules.get("violations", [])),
        "n_points_involved": len(all_idx),
        "by_rule": by_rule,
        "cl": rules.get("cl"), "sigma": rules.get("sigma"),
        "ucl": rules.get("ucl"), "lcl": rules.get("lcl"),
    }


# --------------------------------------------------------------------------- #
# rules
# --------------------------------------------------------------------------- #
def _rules(args: argparse.Namespace) -> dict[str, Any]:
    days = _days(args)
    if args.point_id:
        pid = args.point_id.strip().upper()
        values = _values(_fetch(pid, days))
        if not values:
            return jac_cli.fail(f"{pid} 在最近 {days} 天内没有数据", kind="bad_input")
        lim = jac_specs.limits(pid) or {}
        agg = _aggregate_rules(jac_stats.spc_rules(values))
        return jac_cli.ok({
            "point_id": pid, "label": jac_dict.label(pid),
            "window_days": days, "n": len(values),
            "rules": agg,
            "r1_check": _r1_check(agg, len(values)),
            "verdict": _verdict(agg, len(values)),
            "spec": {"lsl": lim.get("lsl"), "usl": lim.get("usl")},
            "reading_guide": READING_GUIDE,
            "caveats": _caveats(pid),
        })

    rows = _fetch(None, days)
    grouped: dict[str, list[float]] = {}
    for r in _prod_rows(rows):
        if r.get("v") is None:
            continue
        grouped.setdefault(str(r["point_id"]), []).append(float(r["v"]))
    scan = []
    for pid, vals in grouped.items():
        agg = _aggregate_rules(jac_stats.spc_rules(vals))
        r1 = agg["by_rule"].get("R1", {}).get("n_points", 0)
        point = jac_dict.point(pid) or {}
        scan.append({
            "point_id": pid, "process_code": point.get("process_code"),
            "param_name": point.get("param_name"),
            "n": len(vals), "status": agg["status"],
            "n_r1_points": r1,
            "r1_excess_ratio": round(r1 / (len(vals) * R1_ALPHA), 2) if vals else None,
            "n_events": agg["n_events"],
            "rules_hit": sorted(agg["by_rule"]),
            "verdict": _verdict(agg, len(vals)),
        })
    scan.sort(key=lambda r: (-r["n_r1_points"], -r["n_events"]))
    by_rule: dict[str, int] = {}
    for r in scan:
        for rule in r["rules_hit"]:
            by_rule[rule] = by_rule.get(rule, 0) + 1
    return jac_cli.ok({
        "window_days": days,
        "n_points": len(scan),
        "n_out_of_control": sum(1 for r in scan if r["verdict"] == "out_of_control"),
        "points_hit_per_rule": dict(sorted(by_rule.items())),
        "worst": scan[: max(1, int(args.top))],
        "all": scan,
        "how_to_read": "按 n_r1_points（超 3σ 点数）排序；n_events 会被 R5–R8 "
                       "的滑动窗口虚胀，只当描述",
        "reading_guide": READING_GUIDE,
        "caveats": _caveats(),
    })


# --------------------------------------------------------------------------- #
# trend
# --------------------------------------------------------------------------- #
def _trend(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    days = _days(args)
    rows = _fetch(pid, days, extra_cols=("shift",))
    prod = _prod_rows(rows)
    if not prod:
        return jac_cli.fail(f"{pid} 在最近 {days} 天内没有数据", kind="bad_input")
    buckets: dict[str, list[float]] = {}
    for r in prod:
        if r.get("v") is None:
            continue
        ts: datetime = r["ts"]
        key = (ts.strftime("%Y-%m-%d") if args.bucket == "day"
               else f"{ts.strftime('%Y-%m-%d')}-{r.get('shift') or jac_prep.shift_of(ts)}")
        buckets.setdefault(key, []).append(float(r["v"]))
    keys = sorted(buckets)
    if len(keys) < 3:
        return jac_cli.fail(f"只有 {len(keys)} 个{args.bucket}桶，不足以拟合趋势",
                            kind="bad_input", hint="把 --days 放宽")
    means = [round(sum(buckets[k]) / len(buckets[k]), 4) for k in keys]
    fit = jac_stats.linear_fit(list(range(len(means))), means)
    direction = jac_stats.trend_direction(means)
    delta = round(means[-1] - means[0], 4)
    lim = jac_specs.limits(pid) or {}
    return jac_cli.ok({
        "point_id": pid, "label": jac_dict.label(pid),
        "window_days": days, "bucket": args.bucket, "n_buckets": len(keys),
        "n_samples": sum(len(v) for v in buckets.values()),
        "slope_per_bucket": fit.get("slope"),
        "r2": fit.get("r2"),
        "direction": direction,
        "first_bucket": {"key": keys[0], "mean": means[0]},
        "last_bucket": {"key": keys[-1], "mean": means[-1]},
        "delta_over_window": delta,
        "target": lim.get("target"),
        "buckets": [{"key": k, "mean": m, "n": len(buckets[k])}
                    for k, m in zip(keys, means)],
        "verdict": _trend_verdict(direction, fit.get("r2"), delta),
        "caveats": _caveats(pid),
    })


def _trend_verdict(direction: str, r2: float | None, delta: float) -> str:
    if direction == "unknown":
        return "数据不足，不判定趋势"
    if r2 is None or r2 < 0.3:
        return (f"无明显趋势（R²={r2}，拟合解释力不足）：不能据此说过程平稳，"
                "只能说均值无单调规律")
    arrow = {"rising": "上升", "falling": "下降", "flat": "基本持平"}.get(direction, direction)
    return (f"均值呈{arrow}趋势（R²={r2}），区间累计变化 {delta:+}；"
            "注意这是均值漂移，不是单件波动")


# --------------------------------------------------------------------------- #
# histogram
# --------------------------------------------------------------------------- #
def _histogram(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    days = _days(args)
    values = _values(_fetch(pid, days))
    if not values:
        return jac_cli.fail(f"{pid} 在最近 {days} 天内没有数据", kind="bad_input")
    hist = jac_stats.histogram(values, bins=max(2, int(args.bins)))
    lim = jac_specs.limits(pid) or {}
    lsl, usl = lim.get("lsl"), lim.get("usl")
    if lsl is not None and usl is not None:
        for b in hist["bins"]:
            b["below_lsl"] = b["hi"] <= float(lsl)
            b["above_usl"] = b["lo"] >= float(usl)
        hist["beyond_spec"] = jac_specs.beyond_limits(values, float(lsl), float(usl))
    desc = jac_stats.describe(values)
    return jac_cli.ok({
        "point_id": pid, "label": jac_dict.label(pid),
        "window_days": days,
        "spec": {"lsl": lsl, "usl": usl, "target": lim.get("target")},
        "describe": {k: desc.get(k) for k in
                     ("n", "mean", "sigma", "sigma_overall", "min", "max",
                      "median", "p95", "cv")},
        "histogram": hist,
        "shape_hint": _shape_hint(desc),
        "caveats": _caveats(pid),
    })


def _shape_hint(desc: dict[str, Any]) -> str:
    mean, med = desc.get("mean"), desc.get("median")
    if mean is None or med is None:
        return "样本不足，无法判断分布形态"
    skew = mean - med
    if abs(skew) < 0.02:
        return "均值≈中位数，分布基本对称"
    tail = "右偏（存在少量高值拖尾）" if skew > 0 else "左偏（存在少量低值拖尾）"
    return (f"均值-中位数={skew:+.4f}，分布{tail}；"
            "偏移侧就是超差高发侧，与 error_code 分布对照看")


# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #
def _check(args: argparse.Namespace) -> dict[str, Any]:
    problems: list[dict[str, Any]] = []
    pts = jac_dict.point_ids()

    def add(kind: str, **kw: Any) -> None:
        problems.append({"kind": kind, **kw})

    # 1) 每个点都要有合法规格限
    for pid in pts:
        try:
            jac_specs.require_limits(pid)
        except (KeyError, ValueError) as exc:
            add("limits", point_id=pid, error=str(exc))

    # 2) 数据覆盖：230,048 = 56 点 × 4,108 台车；79 个生产日
    cov = jac_db.query_one(
        f"SELECT COUNT(*) AS n, COUNT(DISTINCT point_id) AS np_, "
        f"COUNT(DISTINCT DATE(ts)) AS nd, MIN(ts) AS a, MAX(ts) AS b FROM {TABLE}") or {}
    n, np_, nd = int(cov.get("n") or 0), int(cov.get("np_") or 0), int(cov.get("nd") or 0)
    if np_ != len(pts):
        add("point_coverage", expected=len(pts), actual=np_)
    if n != np_ * nd * 52 and np_:
        add("rows_per_day", total=n, points=np_, days=nd,
            per_point_per_day=round(n / np_ / nd, 3), expected=52)

    # 3) 生产样本过滤不应剔掉任何数据（涂装记录都落在班次窗口内）
    sample = _fetch(None, 400)
    off = [r for r in sample if jac_prep.shift_of(r["ts"]) == "off"]
    nonprod = [r for r in sample if not jac_prep.is_production_day(r["ts"])]
    if off or nonprod:
        add("unexpected_off_shift_samples", off_shift=len(off), nonproduction=len(nonprod))

    # 4) 状态码只允许 OK/NOK；实测值不应整点全空
    st = {str(r["s"]): int(r["n"]) for r in jac_db.query(
        f"SELECT status_code AS s, COUNT(*) AS n FROM {TABLE} GROUP BY status_code")}
    if set(st) - {"OK", "NOK"}:
        add("status_domain", status_code=st)
    nulls = jac_db.query_one(
        f"SELECT SUM(measure_value IS NULL) AS m FROM {TABLE}") or {}
    if int(nulls.get("m") or 0):
        add("null_measure", count=int(nulls.get("m") or 0))

    # 5) 库内限值必须与 conf 完全一致
    rows = jac_db.query(
        f"SELECT point_id, MIN(lower_limit) AS l0, MAX(lower_limit) AS l1, "
        f"MIN(upper_limit) AS u0, MAX(upper_limit) AS u1, "
        f"MIN(target_value) AS t0, MAX(target_value) AS t1 "
        f"FROM {TABLE} GROUP BY point_id", limit=None)
    by_pid = {str(r["point_id"]): r for r in rows}
    for pid in pts:
        spec = jac_dict.spec(pid) or {}
        row = by_pid.get(pid)
        if row is None:
            add("db_point_missing", point_id=pid)
            continue
        try:
            ok = (abs(float(row["l0"]) - float(spec["lsl"])) < 1e-6
                  and abs(float(row["l1"]) - float(spec["lsl"])) < 1e-6
                  and abs(float(row["u0"]) - float(spec["usl"])) < 1e-6
                  and abs(float(row["u1"]) - float(spec["usl"])) < 1e-6
                  and abs(float(row["t0"]) - float(spec["target"])) < 1e-6
                  and abs(float(row["t1"]) - float(spec["target"])) < 1e-6)
            if not ok:
                add("db_limits_drift", point_id=pid,
                    lsl=[row.get("l0"), row.get("l1")],
                    usl=[row.get("u0"), row.get("u1")],
                    target=[row.get("t0"), row.get("t1")])
        except (KeyError, TypeError, ValueError):
            add("db_limits_unparsable", point_id=pid)

    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "coverage": {"rows": n, "points": np_, "production_days": nd,
                     "first": cov.get("a"), "last": cov.get("b"),
                     "rows_per_point_per_day": round(n / np_ / nd, 3)
                     if np_ and nd else None},
        "status_code": st,
        "n_problems": len(problems),
        "problems": problems[:30],
        "rule": "problems 非空时，SPC 结论需标注数据缺陷，不能直接对外",
    })


_HANDLERS = {
    "capability": _capability, "point": _point, "chart": _chart,
    "rules": _rules, "trend": _trend, "histogram": _histogram, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser(
        "江淮涂装车间工艺参数 SPC（Cpk/Ppk + 控制图 + 判异）", with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("capability", parents=[common()], help="能力指数（单点或 56 点看板）")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id",
                   help="点号；省略则输出 56 点看板")
    p.add_argument("--shift", choices=["A", "B"], help="只算某个班次")
    p.add_argument("--by", choices=["shift", "batch", "equipment", "operator"],
                   help="按维度拆分后分别算能力（仅单点）")

    p = sub.add_parser("point", parents=[common()], help="单点能力快捷入口")
    p.set_defaults(days=30)
    p.add_argument("point_id", nargs="?", help="点号，如 MQ-03")
    p.add_argument("--point-id", "--point", dest="point_id_opt", help="点号（可选写法）")
    p.add_argument("--shift", choices=["A", "B"], help="只算某个班次")

    p = sub.add_parser("chart", parents=[common()], help="控制图 + 判异")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", required=True)
    p.add_argument("--subgroup", type=int, default=1,
                   help="1=I-MR（默认）；2..10=Xbar-R 子组大小")

    p = sub.add_parser("rules", parents=[common()], help="Nelson R1–R8 判异扫描")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", help="省略则扫描全部点")
    p.add_argument("--top", type=int, default=8, help="返回前 N 个最差点")

    p = sub.add_parser("trend", parents=[common()], help="趋势拟合")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", required=True)
    p.add_argument("--bucket", default="day", choices=["day", "shift"])

    p = sub.add_parser("histogram", parents=[common()], help="分布形态")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", required=True)
    p.add_argument("--bins", type=int, default=10)

    sub.add_parser("check", parents=[common()], help="数据与限值自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    # point 子命令同时支持位置参数与 --point-id
    if getattr(args, "cmd", "") == "point" and not getattr(args, "point_id", None):
        args.point_id = getattr(args, "point_id_opt", None)
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input", hint=f"可选子命令：{sorted(_HANDLERS)}")
    return handler(args)


def _main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    return jac_cli.main(run, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(_main())
