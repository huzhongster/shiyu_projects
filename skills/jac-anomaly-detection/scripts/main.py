# -*- coding: utf-8 -*-
"""jac-anomaly-detection :: 涂装工艺参数异常检测。

职责边界
--------
只回答"**哪条记录、哪一段时间**偏离"，不回答"为什么"。原因归属是
``jac-rca`` 的事，这里越界会让下游把"检测"当成"结论"。

方法
----
四条统计线 + 两条业务线：
* ``z``             经典 z 分数，|z| > 3（整体 σ）
* ``robust_z``      MAD 稳健 z，|0.6745(x−中位)/MAD| > 3.5
* ``iqr``           Tukey 围栏，Q1−1.5IQR / Q3+1.5IQR
* ``control_limit`` 组内 σ（移动极差）算的 3σ 控制限
* ``spec``          超规格限（业务口径，不投票，单列上报）
* ``nok``           status_code=NOK 的原始记录清单（业务口径）

子命令
------
    scan      --point-id [--days] [--min-votes]
    nok       [--point-id] [--days] [--error-code]
    episodes  [--point-id] [--days] [--gap-minutes] [--top]
    shift     --point-id [--days] [--k]
    explain   --point-id --ts
    equipment [--equipment-id]
    check
"""
from __future__ import annotations

import pathlib
import statistics
import sys
from collections import Counter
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
MIN_SAMPLES = 30
Z_LIMIT = 3.0
ROBUST_Z_LIMIT = 3.5
IQR_MULT = 1.5
GAP_MINUTES = 60
DIM_COLS = ("batch_no", "equipment_id", "operator_id", "shift",
            "error_code", "point_id", "vin", "param_name")
DIM_KEYS = ("batch_no", "equipment_id", "operator_id", "shift")
MIN_LIFT = 3.0
MIN_SHARE = 0.5
MIN_BASE_N = 20
LOT_INFORMATIVE_MAX_BASE = 0.10
MIN_EPISODE_FOR_LABEL = 20
Z_BINOM = 4.0

CAVEATS_BASE = [
    "生产日/样本过滤使用统一生产日历（手动覆盖优先于 MES 排产日历；默认种子基线为 79 生产日）",
    "检测不等于判定：这里只说哪条记录/哪段时间偏离，原因归属走 jac-rca",
    "异常点 ≠ 缺陷件：超控制限是统计口径、超规格限是质量口径、NOK 还可能是 E-DEV",
    "四法同源：本数据上 z/稳健z/IQR 命中数接近，别把 4 票当 4 个独立证据",
    "MAD=0 时稳健 z 弃权（退化方法会列在 degenerate_methods 里）",
    "规格限只来自 conf/jac_spec_limits.json，控制限才由组内 σ 现算",
]

BOUNDARY = ("以下是并列事实，不是因果结论。要定原因请调 jac-rca，"
            "它会按四维证据加权并给出 A/B/C/D 可信等级。")


# --------------------------------------------------------------------------- #
# 取数与基线
# --------------------------------------------------------------------------- #
def _anchor() -> datetime:
    row = jac_db.query_one(f"SELECT MAX(ts) AS b FROM {TABLE}") or {}
    return row.get("b") or datetime.now()


def _window(days: int) -> tuple[datetime | None, datetime | None]:
    if days <= 0:
        return None, None
    end = _anchor()
    return end - timedelta(days=days), end + timedelta(seconds=1)


def _days(args: argparse.Namespace, default: int) -> int:
    raw = getattr(args, "days", None)
    return default if raw is None else int(raw)


def _limit(args: argparse.Namespace, default: int) -> int:
    raw = getattr(args, "limit", None)
    return default if raw in (None, 0) else int(raw)


def _fetch(point_id: str | None, days: int, *,
           extra_cols: Sequence[str] = ()) -> list[dict[str, Any]]:
    start, end = _window(days)
    cols = ", ".join(["ts", "point_id", "measure_value AS v", "status_code"]
                     + [c for c in extra_cols
                        if c not in ("ts", "point_id", "status_code")])
    sql = f"SELECT {cols} FROM {TABLE} WHERE measure_value IS NOT NULL"
    params: list[Any] = []
    if start is not None and end is not None:
        sql += " AND ts >= %s AND ts < %s"
        params += [start, end]
    if point_id:
        sql += " AND point_id = %s"
        params.append(point_id)
    sql += " ORDER BY ts"
    return jac_db.query(sql, params, limit=None)


def _baseline(values: Sequence[float]) -> dict[str, Any]:
    desc = jac_stats.describe(values)
    srt = sorted(values)
    n = len(srt)
    q1 = srt[n // 4] if n else 0.0
    q3 = srt[(3 * n) // 4] if n else 0.0
    med = desc.get("median") or 0.0
    mad = statistics.median([abs(x - med) for x in values]) if values else 0.0
    return {
        "n": desc["n"], "mean": desc["mean"],
        "sigma_overall": desc["sigma_overall"],
        "sigma_within": desc["sigma"],
        "median": med, "mad": round(mad, 6),
        "q1": q1, "q3": q3, "iqr": round(q3 - q1, 6),
        "min": desc["min"], "max": desc["max"],
    }


def _flags(x: float, base: dict[str, Any]) -> dict[str, bool | None]:
    out: dict[str, bool | None] = {}
    so = base.get("sigma_overall")
    out["z"] = abs((x - base["mean"]) / so) > Z_LIMIT if so else None
    mad = base.get("mad")
    out["robust_z"] = (abs(0.6745 * (x - base["median"]) / mad) > ROBUST_Z_LIMIT
                       if mad else None)
    lo = base["q1"] - IQR_MULT * base["iqr"]
    hi = base["q3"] + IQR_MULT * base["iqr"]
    out["iqr"] = bool(x < lo or x > hi)
    sw = base.get("sigma_within")
    out["control_limit"] = abs((x - base["mean"]) / sw) > Z_LIMIT if sw else None
    return out


def _n_votes(flags: dict[str, bool | None]) -> int:
    return sum(1 for v in flags.values() if v)


def _consensus(votes: int) -> str:
    if votes >= 3:
        return "strong"
    if votes == 2:
        return "moderate"
    if votes == 1:
        return "single"
    return "none"


def _spec_of(point_id: str) -> tuple[float | None, float | None]:
    lim = jac_specs.limits(point_id) or {}
    lsl, usl = lim.get("lsl"), lim.get("usl")
    return (float(lsl) if lsl is not None else None,
            float(usl) if usl is not None else None)


def _dim_value(rec: dict[str, Any], dim: str) -> str:
    if dim == "shift":
        return jac_prep.shift_of(rec["ts"]) or ""
    v = rec.get(dim)
    return "" if v is None else str(v)


# --------------------------------------------------------------------------- #
# scan
# --------------------------------------------------------------------------- #
def _scan(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    days = _days(args, 30)
    pt = jac_dict.point(pid)
    if pt is None:
        return jac_cli.fail(
            f"点号 {args.point_id!r} 不存在", kind="bad_input",
            hint="用 jac-point-catalog list 查有效点号",
            valid_point_ids=jac_dict.point_ids()[:12],
        )
    rows = _fetch(pid, days, extra_cols=DIM_COLS)
    prod = jac_prep.filter_production_samples(rows, "ts")
    values = [float(r["v"]) for r in prod if r.get("v") is not None]
    if len(values) < MIN_SAMPLES:
        return jac_cli.ok({
            "status": "insufficient", "point_id": pid,
            "window_days": days or "all", "n": len(values),
            "min_samples": MIN_SAMPLES,
            "reason": f"样本 {len(values)} < {MIN_SAMPLES}，统计阈值不可靠，不判异"
                      "（SKIP 不等于正常）",
            "anomalies": [],
        })

    base = _baseline(values)
    lsl, usl = _spec_of(pid)
    min_votes = max(1, int(args.min_votes))
    anomalies: list[dict[str, Any]] = []
    method_counts: Counter[str] = Counter()
    degenerate: list[str] = []
    beyond_n = 0
    nok_n = 0
    for r in prod:
        if r.get("v") is None:
            continue
        x = float(r["v"])
        f = _flags(x, base)
        for name, hit in f.items():
            if hit is None:
                if name not in degenerate:
                    degenerate.append(name)
            elif hit:
                method_counts[name] += 1
        beyond = bool(lsl is not None and usl is not None and (x < lsl or x > usl))
        beyond_n += 1 if beyond else 0
        nok_n += 1 if str(r.get("status_code")) == "NOK" else 0
        votes = _n_votes(f)
        if votes < min_votes:
            continue
        anomalies.append({
            "ts": r["ts"], "value": round(x, 4), "votes": votes,
            "consensus": _consensus(votes),
            "methods": [k for k, v in f.items() if v],
            "beyond_spec": beyond, "status_code": r.get("status_code"),
            "error_code": r.get("error_code"),
            "batch_no": r.get("batch_no"),
            "equipment_id": r.get("equipment_id"),
            "operator_id": r.get("operator_id"),
            "shift": r.get("shift") or jac_prep.shift_of(r["ts"]),
        })

    shown = anomalies[: _limit(args, 200)]
    out: dict[str, Any] = {
        "status": "ok", "point_id": pid, "label": jac_dict.label(pid),
        "criticality": pt.get("criticality"), "window_days": days or "all",
        "n": len(values),
        "baseline": base,
        "thresholds": {
            "z": f"|z| > {Z_LIMIT}（整体 σ）",
            "robust_z": f"|0.6745(x−中位)/MAD| > {ROBUST_Z_LIMIT}",
            "iqr": f"x < Q1−{IQR_MULT}IQR 或 x > Q3+{IQR_MULT}IQR",
            "control_limit": f"|x−均值| > {Z_LIMIT}×组内 σ",
            "spec": f"[{lsl}, {usl}]" if lsl is not None else "未定义",
        },
        "method_counts": dict(sorted(method_counts.items())),
        "degenerate_methods": degenerate,
        "n_flagged": len(anomalies),
        "n_strong": sum(1 for a in anomalies if a["votes"] >= 3),
        "n_moderate": sum(1 for a in anomalies if a["votes"] == 2),
        "n_beyond_spec": beyond_n,
        "n_nok": nok_n,
        "rate_flagged": round(len(anomalies) / len(values), 5),
        "verdict": _scan_verdict(len(anomalies), len(values), beyond_n),
        "anomalies": [{**a, "ts": a["ts"].strftime("%Y-%m-%d %H:%M:%S")}
                      for a in shown],
        "caveats": CAVEATS_BASE,
    }
    if len(anomalies) > len(shown):
        out["truncated"] = {"shown": len(shown), "total": len(anomalies),
                            "tip": "用 --limit 放大，或先跑 episodes 看片段"}
    return jac_cli.ok(out)


def _scan_verdict(n_flagged: int, n: int, beyond: int) -> str:
    if not n:
        return "insufficient"
    if beyond and beyond / n > 0.01:
        return "quality_issue"
    if n_flagged / n > 0.02:
        return "many_outliers"
    if n_flagged:
        return "few_outliers"
    return "clean"


# --------------------------------------------------------------------------- #
# nok（业务口径原始记录）
# --------------------------------------------------------------------------- #
def _nok(args: argparse.Namespace) -> dict[str, Any]:
    days = _days(args, 30)
    start, end = _window(days)
    where = ["status_code = %s"]
    params: list[Any] = ["NOK"]
    if start is not None and end is not None:
        where.append("ts >= %s AND ts < %s")
        params += [start, end]
    if args.point_id:
        where.append("point_id = %s")
        params.append(args.point_id.strip().upper())
    if args.error_code:
        where.append("error_code = %s")
        params.append(args.error_code.strip().upper())
    clause = " WHERE " + " AND ".join(where)
    agg = jac_db.query(
        "SELECT point_id, process_code, param_name, error_code, "
        "COUNT(*) AS n, COUNT(DISTINCT vin) AS vins, "
        "MIN(measure_value) AS vmin, MAX(measure_value) AS vmax, "
        "MIN(ts) AS t0, MAX(ts) AS t1 "
        f"FROM {TABLE}{clause} GROUP BY point_id, process_code, param_name, error_code "
        "ORDER BY n DESC", params, limit=None)
    by_error = jac_db.query(
        f"SELECT error_code, COUNT(*) AS n FROM {TABLE}{clause} "
        "GROUP BY error_code ORDER BY n DESC", params, limit=None)
    by_batch = jac_db.query(
        f"SELECT batch_no, COUNT(*) AS n FROM {TABLE}{clause} "
        "GROUP BY batch_no ORDER BY n DESC", params, limit=None)
    by_equipment = jac_db.query(
        f"SELECT equipment_id, COUNT(*) AS n FROM {TABLE}{clause} "
        "GROUP BY equipment_id ORDER BY n DESC", params, limit=None)
    by_shift = jac_db.query(
        f"SELECT shift, COUNT(*) AS n FROM {TABLE}{clause} "
        "GROUP BY shift ORDER BY n DESC", params, limit=None)
    rows = jac_db.query(
        "SELECT record_id, vin, point_id, process_code, param_name, equipment_id, "
        "ts, measure_value, target_value, lower_limit, upper_limit, unit, "
        f"status_code, error_code, batch_no, shift, operator_id FROM {TABLE}{clause} "
        "ORDER BY ts", params, limit=_limit(args, 200))
    total = sum(int(r["n"]) for r in agg)
    return jac_cli.ok({
        "status": "ok", "window_days": days or "all",
        "filters": {"point_id": args.point_id, "error_code": args.error_code},
        "n_records": total,
        "by_point": agg,
        "by_error_code": by_error,
        "by_batch": by_batch,
        "by_equipment": by_equipment,
        "by_shift": by_shift,
        "records": [{**r, "ts": r["ts"].strftime("%Y-%m-%d %H:%M:%S")
                     if isinstance(r.get("ts"), datetime) else r.get("ts")}
                    for r in rows],
        "truncated": total > len(rows),
        "how_to_read": "这是 status_code=NOK 的业务口径清单，不等于统计离群点；"
                       "统计离群看 scan/episodes",
        "caveats": CAVEATS_BASE,
    })


# --------------------------------------------------------------------------- #
# episodes
# --------------------------------------------------------------------------- #
def _episodes(args: argparse.Namespace) -> dict[str, Any]:
    days = _days(args, 30)
    pid = args.point_id.strip().upper() if args.point_id else None
    if pid and jac_dict.point(pid) is None:
        return jac_cli.fail(f"点号 {pid!r} 不存在", kind="bad_input")
    rows = _fetch(pid, days, extra_cols=DIM_COLS)
    prod = jac_prep.filter_production_samples(rows, "ts")
    if not prod:
        return jac_cli.fail("窗口内没有数据", kind="bad_input", hint="放宽 --days")

    by_point: dict[str, list[dict[str, Any]]] = {}
    for r in prod:
        if r.get("v") is not None:
            by_point.setdefault(str(r["point_id"]), []).append(r)
    flagged: list[dict[str, Any]] = []
    baselines: dict[str, dict[str, Any]] = {}
    for p, rs in by_point.items():
        vals = [float(x["v"]) for x in rs]
        if len(vals) < MIN_SAMPLES:
            continue
        b = _baseline(vals)
        baselines[p] = b
        lsl, usl = _spec_of(p)
        for x in rs:
            v = float(x["v"])
            f = _flags(v, b)
            votes = _n_votes(f)
            if votes == 0:
                continue
            flagged.append({
                "ts": x["ts"], "point_id": p, "value": v, "votes": votes,
                "methods": [k for k, hit in f.items() if hit],
                "beyond_spec": bool(lsl is not None and usl is not None
                                    and (v < lsl or v > usl)),
                "status_code": x.get("status_code"),
                "error_code": x.get("error_code"),
                "batch_no": x.get("batch_no"),
                "equipment_id": x.get("equipment_id"),
                "operator_id": x.get("operator_id"),
                "shift": x.get("shift") or jac_prep.shift_of(x["ts"]),
            })
    dim_index: dict[str, dict[str, Counter[str]]] = {d: {} for d in DIM_KEYS}
    for r in prod:
        p = str(r["point_id"])
        for d in DIM_KEYS:
            v = _dim_value(r, d)
            if v:
                dim_index[d].setdefault(p, Counter())[v] += 1
    if not flagged:
        return jac_cli.ok({
            "status": "ok", "window_days": days or "all",
            "n_points": len(baselines), "n_flagged": 0, "episodes": [],
            "note": "窗口内没有命中任何统计阈值；这不等于过程一定正常",
            "caveats": CAVEATS_BASE,
        })

    flagged.sort(key=lambda x: x["ts"])
    gap = max(1, int(args.gap_minutes)) * 60
    groups: list[list[dict[str, Any]]] = [[flagged[0]]]
    for prev, cur in zip(flagged, flagged[1:]):
        if (cur["ts"] - prev["ts"]).total_seconds() <= gap:
            groups[-1].append(cur)
        else:
            groups.append([cur])

    episodes = [_summarize_episode(g, baselines, dim_index) for g in groups]
    episodes.sort(key=lambda e: (-e["n_records"], -e["n_votes"]))
    return jac_cli.ok({
        "status": "ok", "window_days": days or "all",
        "n_points": len(baselines), "n_flagged": len(flagged),
        "gap_minutes": int(args.gap_minutes),
        "n_episodes": len(episodes),
        "episodes": episodes[: max(1, int(args.top))],
        "how_to_read": [
            "按 n_records 排序，先看 n_beyond_spec / n_nok 判断是不是真质量问题",
            "dominant 里的 lift = 本段占比 ÷ 同点基线占比；share≥0.5 且 lift>3 才算有区分度",
            "批次按班次轮换，只有稀有批次出现在事件里才有信息量",
            "mean_z 已按各点自身基线归一，跨点可比；mean_value 跨点不可比",
        ],
        "boundary": BOUNDARY,
        "caveats": CAVEATS_BASE,
    })


def _summarize_episode(group: list[dict[str, Any]],
                       baselines: dict[str, dict[str, Any]],
                       dim_index: dict[str, dict[str, Counter[str]]]
                       ) -> dict[str, Any]:
    start, end = group[0]["ts"], group[-1]["ts"]
    pts = sorted({str(g["point_id"]) for g in group})
    zs = []
    for g in group:
        b = baselines.get(str(g["point_id"]))
        if b and b.get("sigma_overall"):
            zs.append((g["value"] - b["mean"]) / b["sigma_overall"])
    mean_z = statistics.mean(zs) if zs else 0.0
    vals = [g["value"] for g in group]

    dominant: dict[str, Any] = {}
    for dim in DIM_KEYS:
        c = Counter(_dim_value(g, dim) for g in group if _dim_value(g, dim))
        if not c:
            continue
        base_c: Counter[str] = Counter()
        for p in pts:
            base_c.update(dim_index.get(dim, {}).get(p, Counter()))
        base_total = sum(base_c.values())
        value, n = c.most_common(1)[0]
        share = n / len(group)
        bshare = (base_c.get(value, 0) / base_total) if base_total else None
        lift = round(share / bshare, 2) if bshare else None
        z_binom = None
        if bshare and 0 < bshare < 1:
            n_rec = len(group)
            sd = (n_rec * bshare * (1 - bshare)) ** 0.5
            z_binom = round((n - n_rec * bshare) / sd, 2) if sd else None
        qualifies = bool(share >= MIN_SHARE and lift is not None
                         and lift > MIN_LIFT and base_total >= MIN_BASE_N
                         and len(group) >= MIN_EPISODE_FOR_LABEL
                         and z_binom is not None and z_binom >= Z_BINOM)
        if qualifies and dim == "batch_no" and bshare > LOT_INFORMATIVE_MAX_BASE:
            qualifies = False
        dominant[dim] = {
            "value": value, "share": round(share, 3),
            "same_point_baseline_share": round(bshare, 3) if bshare is not None else None,
            "lift": lift, "z_binom": z_binom,
            "qualifies": qualifies,
            "top3": c.most_common(3),
        }
    return {
        "start": start.strftime("%Y-%m-%d %H:%M:%S"),
        "end": end.strftime("%Y-%m-%d %H:%M:%S"),
        "minutes": round((end - start).total_seconds() / 60, 1),
        "n_records": len(group),
        "n_points": len(pts), "point_ids": pts[:12],
        "n_votes": round(statistics.mean(g["votes"] for g in group), 2),
        "n_beyond_spec": sum(1 for g in group if g["beyond_spec"]),
        "n_nok": sum(1 for g in group if str(g.get("status_code")) == "NOK"),
        "mean_z": round(mean_z, 2),
        "direction": ("偏低" if mean_z < 0 else "偏高") if zs else None,
        "mean_value": round(statistics.mean(vals), 4),
        "mean_value_comparable": len(pts) == 1,
        "mean_value_note": None if len(pts) == 1 else
        "本段跨多个点，各点目标值不同，mean_value 不可比；看 mean_z",
        "dominant": dominant,
        "label": _episode_label(dominant),
        "label_boundary": "label 是按 lift 最高维度起的别名，不是原因",
    }


def _episode_label(dominant: dict[str, Any]) -> str:
    names = {"batch_no": "批次型事件", "equipment_id": "设备/工位型事件",
             "operator_id": "人员型事件", "shift": "班次型事件"}
    best, best_lift = None, 0.0
    for dim in DIM_KEYS:
        d = dominant.get(dim) or {}
        if not d.get("qualifies"):
            continue
        lift = float(d.get("lift") or 0)
        if lift > best_lift:
            best, best_lift = (dim, d["value"]), lift
    if best is None:
        return "散点型事件（四个维度都没有显著过度代表）"
    dim, value = best
    suffix = f"{value} 班" if dim == "shift" else value
    return f"{names[dim]}（{suffix}，lift {best_lift:g}×）"


# --------------------------------------------------------------------------- #
# shift（水平漂移分段）
# --------------------------------------------------------------------------- #
def _shift(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    days = _days(args, 90)
    k = max(2, int(args.k))
    vals = [float(r["v"]) for r in
            jac_prep.filter_production_samples(_fetch(pid, days), "ts")
            if r.get("v") is not None]
    if len(vals) < max(MIN_SAMPLES, k * 2):
        return jac_cli.ok({
            "status": "insufficient", "point_id": pid, "n": len(vals), "k": k,
            "reason": f"样本 {len(vals)} 不足以做 k={k} 的滚动分段",
        })
    base = _baseline(vals)
    sw = base["sigma_within"]
    if not sw:
        return jac_cli.fail("组内 σ 为 0，无法定阈值", kind="bad_input")
    thr = Z_LIMIT * sw / (k ** 0.5)
    rolls = [(i, statistics.mean(vals[i:i + k]))
             for i in range(0, len(vals) - k + 1)]
    hit = [(i, m) for i, m in rolls if abs(m - base["mean"]) > thr]

    prod = jac_prep.filter_production_samples(_fetch(pid, days), "ts")
    segments: list[dict[str, Any]] = []
    if hit:
        cur = [hit[0]]
        for prev, nxt in zip(hit, hit[1:]):
            if nxt[0] == prev[0] + 1:
                cur.append(nxt)
            else:
                segments.append(_summarize_segment(cur, prod, base, k, thr))
                cur = [nxt]
        segments.append(_summarize_segment(cur, prod, base, k, thr))
    segments.sort(key=lambda s: -abs(s["delta_sigma"]))
    return jac_cli.ok({
        "status": "ok", "point_id": pid, "label": jac_dict.label(pid),
        "window_days": days or "all", "n": len(vals), "k": k,
        "baseline": base,
        "threshold": {"abs_delta": round(thr, 5),
                      "formula": f"{Z_LIMIT}×组内σ/√{k}"},
        "n_segments": len(segments),
        "segments": segments[: _limit(args, 20)],
        "none_note": None if segments else
        "没有滚动均值超阈值 → 没有持续水平偏移（单点异常看 scan）",
        "caveats": CAVEATS_BASE,
    })


def _summarize_segment(cur: list[tuple[int, float]],
                       prod: list[dict[str, Any]], base: dict[str, Any],
                       k: int, thr: float) -> dict[str, Any]:
    i0, i1 = cur[0][0], cur[-1][0]
    span = prod[i0:i1 + k]
    vals = [float(r["v"]) for r in span if r.get("v") is not None]
    mean_v = statistics.mean(vals) if vals else 0.0
    delta = mean_v - base["mean"]
    pid = str(span[0].get("point_id") or "") if span else ""
    lsl, usl = _spec_of(pid) if pid else (None, None)
    return {
        "start": span[0]["ts"].strftime("%Y-%m-%d %H:%M:%S"),
        "end": span[-1]["ts"].strftime("%Y-%m-%d %H:%M:%S"),
        "n": len(vals),
        "mean": round(mean_v, 4),
        "delta": round(delta, 4),
        "delta_sigma": round(abs(delta) / (thr / Z_LIMIT), 2) if thr else None,
        "direction": "偏低" if delta < 0 else "偏高",
        "n_nok": sum(1 for r in span if str(r.get("status_code")) == "NOK"),
        "n_beyond_spec": sum(
            1 for r in span if r.get("v") is not None and lsl is not None
            and usl is not None and (float(r["v"]) < lsl or float(r["v"]) > usl)),
    }


# --------------------------------------------------------------------------- #
# explain
# --------------------------------------------------------------------------- #
def _explain(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    days = _days(args, 30)
    target = None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            target = datetime.strptime(args.ts, fmt)
            break
        except ValueError:
            continue
    if target is None:
        return jac_cli.fail(f"时间格式不对：{args.ts!r}", kind="bad_input",
                            hint='用 "YYYY-MM-DD HH:MM:SS"')
    rows = _fetch(pid, days, extra_cols=DIM_COLS)
    prod = jac_prep.filter_production_samples(rows, "ts")
    if len(prod) < MIN_SAMPLES:
        return jac_cli.fail(f"{pid} 窗口内样本不足 {MIN_SAMPLES}", kind="bad_input")
    vals = [float(r["v"]) for r in prod if r.get("v") is not None]
    base = _baseline(vals)
    lsl, usl = _spec_of(pid)
    idx = min(range(len(prod)), key=lambda i: abs(prod[i]["ts"] - target))
    rec = prod[idx]
    x = float(rec["v"])
    f = _flags(x, base)
    votes = _n_votes(f)

    dim_ctx = []
    for dim in DIM_KEYS:
        key = _dim_value(rec, dim)
        if not key:
            continue
        sub = [r for r in prod if _dim_value(r, dim) == key and r.get("v") is not None]
        if len(sub) < 3:
            continue
        sub_vals = [float(r["v"]) for r in sub]
        dim_ctx.append({
            "dim": dim, "value": key, "n": len(sub),
            "mean": round(statistics.mean(sub_vals), 4),
            "delta_vs_baseline": round(statistics.mean(sub_vals) - base["mean"], 4),
            "n_beyond_spec": sum(1 for v in sub_vals
                                 if lsl is not None and (v < lsl or v > usl)),
            "nok_rate": round(sum(1 for r in sub
                                  if str(r.get("status_code")) == "NOK") / len(sub), 4),
        })
    neighbors = []
    for r in prod[max(0, idx - 5): idx + 6]:
        z = ((float(r["v"]) - base["mean"]) / base["sigma_overall"]
             if base["sigma_overall"] else None)
        neighbors.append({
            "ts": r["ts"].strftime("%Y-%m-%d %H:%M:%S"),
            "value": round(float(r["v"]), 4),
            "z": round(z, 2) if z is not None else None,
            "status_code": r.get("status_code"),
            "error_code": r.get("error_code"),
        })
    lag = (rec["ts"] - target).total_seconds()
    warning = None
    if abs(lag) > 900:
        warning = (f"请求时刻前后 15 分钟内没有 {pid} 的记录，返回最近一条，"
                   f"偏差 {lag / 60:.0f} 分钟")
    same_minute = [r for r in prod
                   if abs((r["ts"] - rec["ts"]).total_seconds()) <= 120
                   and r is not rec][:5]
    return jac_cli.ok({
        "point_id": pid, "label": jac_dict.label(pid),
        "requested_ts": args.ts, "warning": warning,
        "matched": {
            "ts": rec["ts"].strftime("%Y-%m-%d %H:%M:%S"),
            "value": round(x, 4), "lag_seconds": round(lag, 1),
            "votes": votes, "methods": [k for k, v in f.items() if v],
            "beyond_spec": bool(lsl is not None and usl is not None
                                and (x < lsl or x > usl)),
            "status_code": rec.get("status_code"),
            "error_code": rec.get("error_code"),
            "batch_no": rec.get("batch_no"),
            "equipment_id": rec.get("equipment_id"),
            "operator_id": rec.get("operator_id"),
            "vin": rec.get("vin"),
            "shift": rec.get("shift") or jac_prep.shift_of(rec["ts"]),
        },
        "baseline": base, "spec": {"lsl": lsl, "usl": usl},
        "neighbors": neighbors,
        "dimension_context": dim_ctx,
        "same_window_other_records": [
            {"ts": r["ts"].strftime("%Y-%m-%d %H:%M:%S"),
             "value": round(float(r["v"]), 4),
             "status_code": r.get("status_code")} for r in same_minute],
        "boundary": BOUNDARY,
        "caveats": CAVEATS_BASE,
    })


# --------------------------------------------------------------------------- #
# equipment
# --------------------------------------------------------------------------- #
def _resolve_equipment(want: str, series: dict[str, list[dict[str, Any]]]) -> tuple[str | None, list[str]]:
    if want in series:
        return want, []
    rows = jac_db.query(
        "SELECT DISTINCT equipment_id FROM mes_equipment "
        "WHERE device_code = %s OR equipment_id LIKE %s",
        (want, f"%{want}%"), limit=20)
    candidates = sorted({str(r["equipment_id"]) for r in rows} & set(series))
    if len(candidates) == 1:
        return candidates[0], candidates
    return None, candidates


def _equipment(args: argparse.Namespace) -> dict[str, Any]:
    rows = jac_db.query(
        "SELECT equipment_id, health_score, degrade_metric, current_value, "
        "threshold_value, failure_window, maintain_window, root_cause_cat, "
        "confidence, snapshot_date FROM mes_equipment_health ORDER BY snapshot_date",
        limit=None)
    if not rows:
        return jac_cli.fail("mes_equipment_health 为空", kind="bad_input")
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        latest[(str(r["equipment_id"]), str(r["snapshot_date"]))] = r
    series: dict[str, list[dict[str, Any]]] = {}
    for (_eq, _d), r in latest.items():
        series.setdefault(str(r["equipment_id"]), []).append(r)
    for eq in series:
        series[eq].sort(key=lambda r: str(r["snapshot_date"]))

    points_by_equipment: dict[str, list[str]] = {}
    for pid, p in jac_dict.points().items():
        points_by_equipment.setdefault(str(p.get("equipment_id")), []).append(pid)

    want = (args.equipment_id or "").strip() or None
    resolved_uid = None
    if want:
        resolved_uid, candidates = _resolve_equipment(want, series)
        if not resolved_uid:
            return jac_cli.fail(
                f"设备 {want!r} 无法唯一定位", kind="bad_input",
                hint="给区域/系统/设备 uid，或唯一 device_code",
                candidates=candidates[:20],
            )
        targets = [resolved_uid]
    else:
        targets = sorted(series)

    out = []
    for eq in targets:
        s = series[eq]
        scores = [float(r["health_score"]) for r in s]
        last = s[-1]
        cur = last.get("current_value")
        thr = last.get("threshold_value")
        cur_f = float(cur) if cur is not None else None
        thr_f = float(thr) if thr is not None else None
        breach = bool(cur_f is not None and thr_f is not None and cur_f > thr_f)
        fit = (jac_stats.linear_fit(list(range(len(scores))), scores)
               if len(scores) >= 3 else {})
        out.append({
            "equipment_id": eq,
            "serves_points": sorted(points_by_equipment.get(eq, [])),
            "n_points_served": len(points_by_equipment.get(eq, [])),
            "n_snapshots": len(s),
            "first": {"date": str(s[0]["snapshot_date"]),
                      "health_score": round(scores[0], 1)},
            "last": {"date": str(last["snapshot_date"]),
                     "health_score": round(scores[-1], 1),
                     "degrade_metric": last.get("degrade_metric"),
                     "current_value": cur_f, "threshold_value": thr_f,
                     "threshold_breached": breach,
                     "root_cause_cat": last.get("root_cause_cat"),
                     "confidence": float(last["confidence"])
                     if last.get("confidence") is not None else None,
                     "failure_window": last.get("failure_window"),
                     "maintain_window": last.get("maintain_window")},
            "min": {"date": str(s[scores.index(min(scores))]["snapshot_date"]),
                    "health_score": round(min(scores), 1)},
            "drop_over_window": round(scores[0] - scores[-1], 1),
            "slope_per_snapshot": (round(fit.get("slope"), 4)
                                   if fit.get("slope") is not None else None),
            "r2": round(fit.get("r2"), 3) if fit.get("r2") is not None else None,
            "status": _eq_status(scores[-1], breach),
        })
    out.sort(key=lambda e: e["last"]["health_score"])
    payload: dict[str, Any] = {
        "n_equipment": len(out),
        "n_breached": sum(1 for e in out if e["last"]["threshold_breached"]),
        "worst": out if want else out[: max(1, int(args.top))],
        "dedupe": {"raw_rows": len(rows), "unique_snapshots": len(latest),
                   "note": "mes_equipment_health 无唯一键，按 "
                           "(equipment_id, snapshot_date) 去重"},
        "status_rule": "health_score 越低越差；threshold_breached 表示当前值已超阈值",
        "boundary": "设备劣化能否解释参数异常，要用设备 uid 把两边对起来看，本技能不替下结论",
    }
    if want:
        payload["resolved_equipment_id"] = resolved_uid
        payload["series"] = [
            {"date": str(r["snapshot_date"]),
             "health_score": float(r["health_score"]),
             "current_value": (float(r["current_value"])
                               if r.get("current_value") is not None else None)}
            for r in series[resolved_uid]]
    return jac_cli.ok(payload)


def _eq_status(score: float, breach: bool) -> str:
    if breach or score < 70:
        return "critical"
    if score < 85:
        return "warning"
    return "ok"


# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #
def _check(args: argparse.Namespace) -> dict[str, Any]:
    problems: list[dict[str, Any]] = []

    def add(kind: str, **kw: Any) -> None:
        problems.append({"kind": kind, **kw})

    rows = _fetch("MQ-03", 0)
    vals = [float(r["v"]) for r in rows if r.get("v") is not None]
    base = _baseline(vals)
    if not vals or base["mad"] <= 0:
        add("mad_degenerate", mad=base["mad"])
    if base["q1"] >= base["q3"]:
        add("iqr_degenerate", q1=base["q1"], q3=base["q3"])
    counts: Counter[str] = Counter()
    for v in vals:
        for k, hit in _flags(v, base).items():
            if hit:
                counts[k] += 1
    if vals and counts.get("z", 0) and \
            abs(counts["z"] - counts.get("robust_z", 0)) > len(vals) * 0.05:
        add("method_divergence", z=counts["z"], robust_z=counts["robust_z"],
            note="两法差异 >5% 说明分布明显偏态，投票口径要重看")

    ev = jac_db.query(
        "SELECT DISTINCT point_id, lcl, cl, ucl FROM mes_spc_event", limit=None)
    lim = jac_specs.limits("MQ-03") or {}
    lsl, usl = lim.get("lsl"), lim.get("usl")
    mq = [e for e in ev if e.get("point_id") == "MQ-03"]
    same_as_spec = bool(mq) and all(
        float(e["lcl"]) == float(lsl) and float(e["ucl"]) == float(usl) for e in mq)

    d1103 = jac_db.scalar(
        "SELECT COUNT(*) FROM mes_spc_event WHERE DATE(trigger_time) = %s",
        ("2026-11-03",))
    if int(d1103 or 0) != 15:
        add("spc_event_baseline_changed", date="2026-11-03", expect=15,
            actual=int(d1103 or 0))

    dup = jac_db.query_one(
        # ``COUNT(DISTINCT a, b)`` 是 MySQL 专有扩展（PG 系只允许单列 DISTINCT），
        # 拼成一个表达式再 DISTINCT 三种方言都能跑；分隔符用 '|' 是因为
        # equipment_id 与 ISO 日期都不会含它，拼接不会撞车。
        "SELECT COUNT(*) AS raw_, "
        "COUNT(DISTINCT CONCAT(equipment_id, '|', snapshot_date)) AS uniq_ "
        "FROM mes_equipment_health") or {}
    raw_n, uniq_n = int(dup.get("raw_") or 0), int(dup.get("uniq_") or 0)

    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "baseline_MQ-03": base,
        "method_counts": dict(sorted(counts.items())),
        "spc_event": {
            "distinct_rows": len(ev),
            "mq03_limits_equal_spec": same_as_spec,
            "note": "mes_spc_event 的 lcl/cl/ucl 存的是规格限，不是控制限；"
                    "复算判异必须用组内 σ 现算",
        },
        "spc_event_2026_11_03": int(d1103 or 0),
        "equipment_health": {"raw_rows": raw_n, "unique": uniq_n,
                             "duplicate_factor": round(raw_n / uniq_n, 3)
                             if uniq_n else None},
        "n_problems": len(problems),
        "problems": problems,
        "rule": "problems 非空时，异常结论要标注数据口径缺陷",
    })


_HANDLERS = {
    "scan": _scan, "nok": _nok, "episodes": _episodes, "shift": _shift,
    "explain": _explain, "equipment": _equipment, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser(
        "江淮涂装车间工艺参数异常检测（多法投票 + 片段聚类 + 漂移分段）",
        with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("scan", parents=[common()], help="单点异常扫描（多法投票）")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", required=True)
    p.add_argument("--min-votes", dest="min_votes", type=int, default=1,
                   help="至少几法命中才报（1..4，默认 1）")

    p = sub.add_parser("nok", parents=[common()], help="NOK 原始记录与分布")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", help="只看一个点")
    p.add_argument("--error-code", dest="error_code",
                   choices=["E-LOW", "E-HIGH", "E-DEV", "E-MISS"],
                   help="只看某个异常码")

    p = sub.add_parser("episodes", parents=[common()], help="异常片段聚类")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", help="省略则全厂扫")
    p.add_argument("--gap-minutes", dest="gap_minutes", type=int,
                   default=GAP_MINUTES, help="相邻异常间隔小于该值并入同一段")
    p.add_argument("--top", type=int, default=10)

    p = sub.add_parser("shift", parents=[common()], help="水平漂移分段")
    p.set_defaults(days=90)
    p.add_argument("--point-id", "--point", dest="point_id", required=True)
    p.add_argument("--k", type=int, default=13, help="滚动窗口点数（默认 13）")

    p = sub.add_parser("explain", parents=[common()], help="单条异常的上下文")
    p.set_defaults(days=30)
    p.add_argument("--point-id", "--point", dest="point_id", required=True)
    p.add_argument("--ts", required=True, help='"YYYY-MM-DD HH:MM:SS"')

    p = sub.add_parser("equipment", parents=[common()], help="设备健康退化扫描")
    p.add_argument("--equipment-id", "--equipment", dest="equipment_id",
                   help="设备 uid 或唯一 device_code，如 EAU102")
    p.add_argument("--top", type=int, default=10)

    sub.add_parser("check", parents=[common()], help="口径与基线自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input", hint=f"可选：{sorted(_HANDLERS)}")
    return handler(args)


def _main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] in ("-h", "--help"):
        build_parser().print_help()
        return 0
    return jac_cli.main(run, parser=build_parser())


if __name__ == "__main__":
    raise SystemExit(_main())
