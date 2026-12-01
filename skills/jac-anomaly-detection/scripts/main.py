# -*- coding: utf-8 -*-
"""jac-anomaly-detection :: scripts/main.py —— 拧紧过程异常检测。

职责边界
--------
只回答"**哪条记录、哪一段时间**偏离"，不回答"**为什么**"。原因归属是
``jac-rca`` 的事，这里越界就会让下游把"检测"当成"结论"。

方法
----
四条统计线 + 一条业务线：
* ``z``            经典 z 分数，|z| > 3（用整体 σ）
* ``robust_z``     MAD 稳健 z，|0.6745(x−中位)/MAD| > 3.5（抗重尾）
* ``iqr``          Tukey 围栏，Q1−1.5IQR / Q3+1.5IQR
* ``control_limit`` 组内 σ（移动极差）算的 3σ 控制限
* ``spec``         超规格限（业务口径，不投票，单列上报）

⚠ 本数据近正态带重尾，z / robust_z / iqr(3.0) 命中数完全相同（47/47/47）。
投票的价值在偏态与混批的边缘情形，**不能**把 4 票包装成 4 个独立证据。

子命令
------
    scan      --point-id [--metric] [--days] [--min-votes]
    episodes  [--point-id] [--days] [--gap-minutes] [--top]
    shift     --point-id [--metric] [--days] [--k]
    explain   --point-id --ts
    equipment [--equipment-id]
    check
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
from collections import Counter  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from typing import Any, Sequence  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_prep  # noqa: E402
import jac_specs  # noqa: E402
import jac_stats  # noqa: E402

TABLE = "mes_tightening_result"
COLUMNS = {"torque": "final_torque", "angle": "final_angle"}
MIN_SAMPLES = 30        # 少于这个数不判异（SKIP ≠ 正常）
Z_LIMIT = 3.0
ROBUST_Z_LIMIT = 3.5
IQR_MULT = 1.5
GAP_MINUTES = 60        # 默认把 60 分钟内的异常并成一段
DIM_COLS = ("tool_id", "bolt_lot", "operator_id", "shift", "error_code", "point_id")
# 事件归类的四个维度（顺序即优先级：批次 > 工具 > 人员 > 班次）
DIM_KEYS = ("bolt_lot", "tool_id", "operator_id", "shift")
MIN_LIFT = 3.0          # 同点基线占比的倍数，低于此不算有区分度
MIN_SHARE = 0.5         # 段内占比下限
MIN_BASE_N = 20         # 同点基线样本太少不做推断
# 批次按班次轮换 → 半小时段里 bolt_lot 占比恒为 1.0，lift 退化成 1/P(批次)。
# 只有"稀有批次"出现在事件里才有信息量，常用批次一律不给批次型标签。
LOT_INFORMATIVE_MAX_BASE = 0.10
# 小样本会给"集中度"送分：12 条里有 6 条同一个人，在 10 个操作工里 lift≈5，
# 纯属随机。所以 (a) 太小的段不归类，(b) 再用二项 z 卡一道。
MIN_EPISODE_FOR_LABEL = 20
Z_BINOM = 4.0           # 每段要试 ~4 批次/16 工具/10 人员/2 班次，阈值按多重比较抬高

CAVEATS_BASE = [
    "检测不等于判定：这里只说哪条记录/哪段时间偏离，原因归属走 jac-rca",
    "异常点 ≠ 缺陷件：超控制限是统计口径、超规格限是质量口径、NOK 还可能因角度/滑移",
    "四法同源：本数据上 z/稳健z/IQR 命中数相同，别把 4 票当 4 个独立证据",
    "MAD=0 时稳健 z 弃权（退化方法会列在 degenerate_methods 里）",
]

BOUNDARY = ("以下是并列事实，不是因果结论。要定原因请调 jac-rca，"
            "它会按六因子加权并给出置信等级 A/B/C。")


# --------------------------------------------------------------------------- #
# 取数与基线
# --------------------------------------------------------------------------- #
def _anchor() -> datetime:
    row = jac_db.query_one(f"SELECT MAX(ts) AS b FROM {TABLE}") or {}
    return row.get("b") or datetime.now()


def _window(days: int) -> tuple[datetime | None, datetime | None]:
    """窗口以数据最后一条为锚点；days<=0 表示不限。"""
    if days <= 0:
        return None, None
    end = _anchor()
    return end - timedelta(days=days), end + timedelta(seconds=1)


def _fetch(point_id: str | None, metric: str, days: int, *,
           extra_cols: Sequence[str] = ()) -> list[dict[str, Any]]:
    col = COLUMNS[metric]
    start, end = _window(days)
    cols = ", ".join(["ts", "point_id", f"{col} AS v", "status_code"]
                     + [c for c in extra_cols
                        if c not in ("ts", "point_id", "status_code")])
    sql = f"SELECT {cols} FROM {TABLE} WHERE {col} IS NOT NULL"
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
    """均值/σ + 中位/MAD/IQR 双套基线（重尾数据必须两套都有）。"""
    desc = jac_stats.describe(values)
    srt = sorted(values)
    n = len(srt)
    q1 = srt[n // 4]
    q3 = srt[(3 * n) // 4] if n else 0.0
    med = desc["median"]
    mad = statistics.median([abs(x - med) for x in values]) if values else 0.0
    return {
        "n": desc["n"], "mean": desc["mean"],
        "sigma_overall": desc["sigma_overall"],
        "sigma_within": desc["sigma"],   # describe() 的 sigma 是组内
        "median": med, "mad": round(mad, 6),
        "q1": q1, "q3": q3, "iqr": round(q3 - q1, 6),
        "min": desc["min"], "max": desc["max"],
    }


def _flags(x: float, base: dict[str, Any]) -> dict[str, bool | None]:
    """各法是否命中；None 表示该方法在本数据上弃权。"""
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


def _spec_of(point_id: str, metric: str) -> tuple[float | None, float | None]:
    lim = jac_specs.limits(point_id, metric=metric) or {}
    lsl, usl = lim.get("lsl"), lim.get("usl")
    return (float(lsl) if lsl is not None else None,
            float(usl) if usl is not None else None)


def _days(args: argparse.Namespace, default: int) -> int:
    raw = getattr(args, "days", None)
    return default if raw is None else int(raw)


def _limit(args: argparse.Namespace, default: int) -> int:
    raw = getattr(args, "limit", None)
    return default if raw in (None, 0) else int(raw)


def _caveats(metric: str, is_angle_tc: bool, pid: str) -> list[str]:
    out = list(CAVEATS_BASE)
    if is_angle_tc:
        out.append(f"{pid} 是 TC 策略（只控扭矩）：角度异常仅供参考")
    if metric == "angle":
        out.append("角度受工件公差与装配间隙影响，注意区分拧紧异常与来料公差")
    return out


# --------------------------------------------------------------------------- #
# scan
# --------------------------------------------------------------------------- #
def _scan(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    metric = args.metric
    days = _days(args, 30)
    pt = jac_dict.point(pid)
    if pt is None:
        return jac_cli.fail(f"点号 {args.point_id!r} 不存在", kind="bad_input",
                            hint="用 jac-point-catalog list 查有效点号",
                            valid_point_ids=jac_dict.point_ids()[:10])
    rows = _fetch(pid, metric, days, extra_cols=DIM_COLS)
    prod = jac_prep.filter_production_samples(rows, "ts")
    values = [float(r["v"]) for r in prod if r.get("v") is not None]
    if len(values) < MIN_SAMPLES:
        return jac_cli.ok({
            "status": "insufficient", "point_id": pid, "metric": metric,
            "window_days": days or "all", "n": len(values),
            "min_samples": MIN_SAMPLES,
            "reason": f"样本 {len(values)} < {MIN_SAMPLES}，统计阈值不可靠，不判异"
                      "（SKIP 不等于正常）",
            "anomalies": [],
        })

    base = _baseline(values)
    lsl, usl = _spec_of(pid, metric)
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
            "error_code": r.get("error_code"), "tool_id": r.get("tool_id"),
            "bolt_lot": r.get("bolt_lot"), "operator_id": r.get("operator_id"),
            "shift": jac_prep.shift_of(r["ts"]),
        })

    is_angle_tc = metric == "angle" and pt.get("strategy") == "TC"
    shown = anomalies[: _limit(args, 200)]
    out: dict[str, Any] = {
        "status": "ok", "point_id": pid, "label": jac_dict.label(pid),
        "criticality": pt.get("criticality"), "metric": metric,
        "window_days": days or "all", "n": len(values),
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
        "caveats": _caveats(metric, is_angle_tc, pid),
    }
    if len(anomalies) > len(shown):
        out["truncated"] = {"shown": len(shown), "total": len(anomalies),
                            "tip": "用 --limit 放大，或先跑 episodes 看片段"}
    return jac_cli.ok(out)


def _scan_verdict(n_flagged: int, n: int, beyond: int) -> str:
    if not n:
        return "insufficient"
    if beyond and beyond / n > 0.01:
        return "quality_issue"      # 超规格占比 >1%，是真质量问题
    if n_flagged / n > 0.02:
        return "many_outliers"      # 统计离群多但没超规格
    if n_flagged:
        return "few_outliers"
    return "clean"


# --------------------------------------------------------------------------- #
# episodes
# --------------------------------------------------------------------------- #
def _episodes(args: argparse.Namespace) -> dict[str, Any]:
    days = _days(args, 30)
    metric = args.metric
    pid = args.point_id.strip().upper() if args.point_id else None
    if pid and jac_dict.point(pid) is None:
        return jac_cli.fail(f"点号 {pid!r} 不存在", kind="bad_input")
    rows = _fetch(pid, metric, days, extra_cols=DIM_COLS)
    prod = jac_prep.filter_production_samples(rows, "ts")
    if not prod:
        return jac_cli.fail("窗口内没有数据", kind="bad_input", hint="放宽 --days")

    # 逐点算基线，再汇总成一条时间序列（跨点的事件才能聚到一起）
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
        lsl, usl = _spec_of(p, metric)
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
                "error_code": x.get("error_code"), "tool_id": x.get("tool_id"),
                "bolt_lot": x.get("bolt_lot"),
                "operator_id": x.get("operator_id"),
                "shift": jac_prep.shift_of(x["ts"]),
            })
    # 维度索引 dim -> point -> Counter：用来算"同点基线占比"，消掉点混合偏差
    # （一个工具固定服务某几个点，若按全厂比，它永远"过度代表"，那是错觉）
    dim_index: dict[str, dict[str, Counter[str]]] = {d: {} for d in DIM_KEYS}
    for r in prod:
        p = str(r["point_id"])
        for d in DIM_KEYS:
            v = _dim_value(r, d)
            if v:
                dim_index[d].setdefault(p, Counter())[v] += 1
    if not flagged:
        return jac_cli.ok({
            "status": "ok", "window_days": days or "all", "metric": metric,
            "n_points": len(baselines), "n_flagged": 0, "episodes": [],
            "note": "窗口内没有命中任何统计阈值；这不等于“过程一定正常”，"
                    "只说明没有超出现有阈值",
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
        "status": "ok", "window_days": days or "all", "metric": metric,
        "n_points": len(baselines), "n_flagged": len(flagged),
        "gap_minutes": int(args.gap_minutes),
        "n_episodes": len(episodes),
        "episodes": episodes[: max(1, int(args.top))],
        "how_to_read": [
            "按 n_records 排序，先看 n_beyond_spec / n_nok 判断是不是真质量问题",
            "dominant 里的 lift = 本段占比 ÷ 同点基线占比；只有 share≥0.5 且 lift>2 "
            "才算有区分度（qualifies=true）",
            "为什么用 lift：任何半小时段的 bolt_lot 占比永远是 100%，"
            "光看占比会把每段都叫“批次型”——那是分组别名，不是发现",
            "mean_z 已按各点自身基线归一，跨点可比；mean_value 跨点不可比",
        ],
        "boundary": BOUNDARY,
        "caveats": CAVEATS_BASE,
    })


def _dim_value(rec: dict[str, Any], dim: str) -> str:
    """取维度取值。shift 一律由时间戳现算，不用表里的列（口径统一）。"""
    if dim == "shift":
        return jac_prep.shift_of(rec["ts"]) or ""
    v = rec.get(dim)
    return "" if v is None else str(v)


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
        # 同点基线：只拿本段涉及的点做分母，才排除"工具/批次固定绑定点位"的假象
        base_c: Counter[str] = Counter()
        for p in pts:
            base_c.update(dim_index.get(dim, {}).get(p, Counter()))
        base_total = sum(base_c.values())
        value, n = c.most_common(1)[0]
        share = n / len(group)
        bshare = (base_c.get(value, 0) / base_total) if base_total else None
        lift = round(share / bshare, 2) if bshare else None
        # 二项 z：观测条数 n 相对"同点基线概率 bshare"的偏离（N=段内条数）
        z_binom = None
        if bshare and 0 < bshare < 1:
            n_rec = len(group)
            sd = (n_rec * bshare * (1 - bshare)) ** 0.5
            z_binom = round((n - n_rec * bshare) / sd, 2) if sd else None
        qualifies = bool(share >= MIN_SHARE and lift is not None
                         and lift > MIN_LIFT and base_total >= MIN_BASE_N
                         and len(group) >= MIN_EPISODE_FOR_LABEL
                         and z_binom is not None and z_binom >= Z_BINOM)
        if qualifies and dim == "bolt_lot" and bshare > LOT_INFORMATIVE_MAX_BASE:
            # 常用批次出现在事件里是常态（每班只用一批），不构成区分度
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
        "本段跨多个点，各点目标扭矩不同，mean_value 不可比；看 mean_z",
        "dominant": dominant,
        "label": _episode_label(dominant),
        "label_boundary": "label 是按 lift 最高维度起的别名，不是原因；"
                          "同一段往往多个维度都过度代表",
    }



def _episode_label(dominant: dict[str, Any]) -> str:
    """按 lift 最高的合格维度给事件起名。**命名 ≠ 归因**，只为方便引用。"""
    names = {"bolt_lot": "批次型事件", "tool_id": "工具/工位型事件",
             "operator_id": "人员型事件", "shift": "班次型事件"}
    best, best_lift = None, 0.0
    for dim in DIM_KEYS:            # 顺序即优先级，lift 相同时靠前的胜出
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
    metric = args.metric
    days = _days(args, 90)
    k = max(2, int(args.k))
    rows = _fetch(pid, metric, days)
    prod = jac_prep.filter_production_samples(rows, "ts")
    vals = [float(r["v"]) for r in prod if r.get("v") is not None]
    if len(vals) < max(MIN_SAMPLES, k * 2):
        return jac_cli.ok({
            "status": "insufficient", "point_id": pid, "metric": metric,
            "n": len(vals), "k": k,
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

    segments: list[dict[str, Any]] = []
    if hit:
        cur = [hit[0]]
        for prev, nxt in zip(hit, hit[1:]):
            if nxt[0] == prev[0] + 1:
                cur.append(nxt)
            else:
                segments.append(_summarize_segment(cur, prod, base, k, thr, metric))
                cur = [nxt]
        segments.append(_summarize_segment(cur, prod, base, k, thr, metric))
    segments.sort(key=lambda s: -abs(s["delta_sigma"]))
    return jac_cli.ok({
        "status": "ok", "point_id": pid, "label": jac_dict.label(pid),
        "metric": metric, "window_days": days or "all", "n": len(vals), "k": k,
        "baseline": base,
        "threshold": {"abs_delta": round(thr, 5),
                      "formula": f"{Z_LIMIT}×组内σ/√{k}"},
        "n_segments": len(segments),
        "segments": segments[: _limit(args, 20)],
        "none_note": None if segments else
        "没有滚动均值超阈值 → 没有持续水平偏移（不代表单点没异常，单点看 scan）",
        "caveats": CAVEATS_BASE,
    })


def _summarize_segment(cur: list[tuple[int, float]],
                       prod: list[dict[str, Any]], base: dict[str, Any],
                       k: int, thr: float, metric: str) -> dict[str, Any]:
    i0, i1 = cur[0][0], cur[-1][0]
    span = prod[i0:i1 + k]
    vals = [float(r["v"]) for r in span if r.get("v") is not None]
    mean_v = statistics.mean(vals) if vals else 0.0
    delta = mean_v - base["mean"]
    return {
        "start": span[0]["ts"].strftime("%Y-%m-%d %H:%M:%S"),
        "end": span[-1]["ts"].strftime("%Y-%m-%d %H:%M:%S"),
        "n": len(vals),
        "mean": round(mean_v, 4),
        "delta": round(delta, 4),
        "delta_sigma": round(abs(delta) / (thr / Z_LIMIT), 2) if thr else None,
        "direction": "偏低" if delta < 0 else "偏高",
        "n_nok": sum(1 for r in span if str(r.get("status_code")) == "NOK"),
        "n_beyond_spec": _count_beyond(span, metric),
    }


def _count_beyond(span: Sequence[dict[str, Any]], metric: str) -> int:
    if not span:
        return 0
    pid = str(span[0].get("point_id") or "")
    if not pid:
        return 0
    lsl, usl = _spec_of(pid, metric)
    if lsl is None or usl is None:
        return 0
    return sum(1 for r in span if r.get("v") is not None
               and (float(r["v"]) < lsl or float(r["v"]) > usl))


# --------------------------------------------------------------------------- #
# explain
# --------------------------------------------------------------------------- #
def _explain(args: argparse.Namespace) -> dict[str, Any]:
    pid = args.point_id.strip().upper()
    metric = args.metric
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
    rows = _fetch(pid, metric, days, extra_cols=DIM_COLS + ("vin",))
    prod = jac_prep.filter_production_samples(rows, "ts")
    if len(prod) < MIN_SAMPLES:
        return jac_cli.fail(f"{pid} 窗口内样本不足 {MIN_SAMPLES}", kind="bad_input")
    vals = [float(r["v"]) for r in prod if r.get("v") is not None]
    base = _baseline(vals)
    lsl, usl = _spec_of(pid, metric)
    idx = min(range(len(prod)), key=lambda i: abs(prod[i]["ts"] - target))
    rec = prod[idx]
    x = float(rec["v"])
    f = _flags(x, base)
    votes = _n_votes(f)

    dim_ctx = []
    for dim in ("bolt_lot", "tool_id", "operator_id", "shift"):
        key = str(rec.get(dim) or "")
        if not key:
            continue
        sub = [r for r in prod if str(r.get(dim) or "") == key
               and r.get("v") is not None]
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
            "z": round(z, 2) + 0.0 if z is not None else None,
            "status_code": r.get("status_code"),
            "error_code": r.get("error_code"),
        })
    lag = (rec["ts"] - target).total_seconds()
    warning = None
    if abs(lag) > 900:
        warning = (f"请求时刻前后 15 分钟内没有 {pid} 的记录（可能是班次间隔或停机），"
                   f"返回的是最近一条，偏差 {lag / 60:.0f} 分钟")
    same_minute = [r for r in prod
                   if abs((r["ts"] - rec["ts"]).total_seconds()) <= 120
                   and r is not rec][:5]
    return jac_cli.ok({
        "point_id": pid, "label": jac_dict.label(pid), "metric": metric,
        "requested_ts": args.ts,
        "warning": warning,
        "matched": {
            "ts": rec["ts"].strftime("%Y-%m-%d %H:%M:%S"),
            "value": round(x, 4),
            "lag_seconds": round(lag, 1),
            "votes": votes, "methods": [k for k, v in f.items() if v],
            "beyond_spec": bool(lsl is not None and usl is not None
                                and (x < lsl or x > usl)),
            "status_code": rec.get("status_code"),
            "error_code": rec.get("error_code"), "tool_id": rec.get("tool_id"),
            "bolt_lot": rec.get("bolt_lot"),
            "operator_id": rec.get("operator_id"), "vin": rec.get("vin"),
            "shift": jac_prep.shift_of(rec["ts"]),
        },
        "baseline": base, "spec": {"lsl": lsl, "usl": usl},
        "neighbors": neighbors,
        "dimension_context": dim_ctx,
        "same_window_other_records": [
            {"ts": r["ts"].strftime("%Y-%m-%d %H:%M:%S"),
             "value": round(float(r["v"]), 4),
             "status_code": r.get("status_code")} for r in same_minute],
        "boundary": BOUNDARY,
        "caveats": _caveats(metric,
                            (jac_dict.point(pid) or {}).get("strategy") == "TC"
                            and metric == "angle", pid),
    })


# --------------------------------------------------------------------------- #
# equipment
# --------------------------------------------------------------------------- #
def _equipment(args: argparse.Namespace) -> dict[str, Any]:
    rows = jac_db.query(
        "SELECT id, equipment_id, health_score, degrade_metric, current_value, "
        "threshold_value, failure_window, maintain_window, root_cause_cat, "
        "confidence, snapshot_date FROM mes_equipment_health ORDER BY id",
        limit=None)
    if not rows:
        return jac_cli.fail("mes_equipment_health 为空", kind="bad_input")
    # 该表无唯一键 → 同一 (equipment_id, snapshot_date) 会重复，后到者覆盖
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        latest[(str(r["equipment_id"]), str(r["snapshot_date"]))] = r
    series: dict[str, list[dict[str, Any]]] = {}
    for (eq, _d), r in latest.items():
        series.setdefault(eq, []).append(r)
    for eq in series:
        series[eq].sort(key=lambda r: str(r["snapshot_date"]))

    points_by_tool: dict[str, list[str]] = {}
    for pid, p in jac_dict.points().items():
        points_by_tool.setdefault(str(p.get("tool_id")), []).append(pid)

    want = (args.equipment_id or "").strip().upper() or None
    if want and want not in series:
        return jac_cli.fail(f"设备 {want!r} 不在 mes_equipment_health 里",
                            kind="bad_input", hint=f"可选：{sorted(series)}")
    targets = [want] if want else sorted(series)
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
            "serves_points": sorted(points_by_tool.get(eq, [])),
            "n_points_served": len(points_by_tool.get(eq, [])),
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
        "status_rule": "health_score 越低越差；threshold_breached 表示当前值已超阈值"
                       "（本表三个退化指标都是越大越差）",
        "boundary": "设备劣化能否解释拧紧异常，要用工具号把两边对起来看，本技能不替下结论",
    }
    if want:
        payload["series"] = [
            {"date": str(r["snapshot_date"]),
             "health_score": float(r["health_score"]),
             "current_value": (float(r["current_value"])
                               if r.get("current_value") is not None else None)}
            for r in series[want]]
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

    rows = _fetch("LH-09", "torque", 0)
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
    lsl, usl = _spec_of("LH-09", "torque")
    lh = [e for e in ev if e.get("point_id") == "LH-09"]
    same_as_spec = bool(lh) and all(
        float(e["lcl"]) == lsl and float(e["ucl"]) == usl for e in lh)

    d1103 = jac_db.scalar(
        "SELECT COUNT(*) FROM mes_spc_event WHERE DATE(trigger_time)='2026-11-03'")
    if int(d1103 or 0) != 15:
        add("spc_event_baseline_changed", date="2026-11-03", expect=15,
            actual=int(d1103 or 0))

    dup = jac_db.query_one(
        "SELECT COUNT(*) AS raw_, COUNT(DISTINCT equipment_id, snapshot_date) AS uniq_ "
        "FROM mes_equipment_health") or {}
    raw_n, uniq_n = int(dup.get("raw_") or 0), int(dup.get("uniq_") or 0)

    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "baseline_LH-09": base,
        "method_counts": dict(sorted(counts.items())),
        "spc_event": {
            "distinct_rows": len(ev),
            "lh09_limits_equal_spec": same_as_spec,
            "note": "mes_spc_event 的 lcl/cl/ucl 存的是规格限 7.2/8.0/8.8，不是控制限；"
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
    "scan": _scan, "episodes": _episodes, "shift": _shift,
    "explain": _explain, "equipment": _equipment, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser(
        "江淮尊界 S800 拧紧过程异常检测（多法投票 + 片段聚类 + 漂移分段）")

    # ⚠ 每个子命令独立取父 parser：复用同一实例会被 set_defaults 串改
    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    def metric_of(p: argparse.ArgumentParser) -> None:
        p.add_argument("--metric", default="torque", choices=["torque", "angle"])

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("scan", parents=[common()], help="单点异常扫描（多法投票）")
    p.set_defaults(days=30)
    p.add_argument("--point-id", dest="point_id", required=True)
    p.add_argument("--min-votes", dest="min_votes", type=int, default=1,
                   help="至少几法命中才报（1..4，默认 1）")
    metric_of(p)

    p = sub.add_parser("episodes", parents=[common()], help="异常片段聚类")
    p.set_defaults(days=30)
    p.add_argument("--point-id", dest="point_id", help="省略则全厂扫")
    p.add_argument("--gap-minutes", dest="gap_minutes", type=int,
                   default=GAP_MINUTES, help="相邻异常间隔小于该值并入同一段")
    p.add_argument("--top", type=int, default=10)
    metric_of(p)

    p = sub.add_parser("shift", parents=[common()], help="水平漂移分段")
    p.set_defaults(days=90)
    p.add_argument("--point-id", dest="point_id", required=True)
    p.add_argument("--k", type=int, default=13, help="滚动窗口点数（默认 13）")
    metric_of(p)

    p = sub.add_parser("explain", parents=[common()], help="单条异常的上下文")
    p.set_defaults(days=30)
    p.add_argument("--point-id", dest="point_id", required=True)
    p.add_argument("--ts", required=True, help='"YYYY-MM-DD HH:MM:SS"')
    metric_of(p)

    p = sub.add_parser("equipment", parents=[common()], help="设备健康退化扫描")
    p.add_argument("--equipment-id", dest="equipment_id")
    p.add_argument("--top", type=int, default=10)

    sub.add_parser("check", parents=[common()], help="口径与基线自检")
    return ap


def run(args: argparse.Namespace) -> dict[str, Any]:
    handler = _HANDLERS.get(getattr(args, "cmd", ""))
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input", hint=f"可选：{sorted(_HANDLERS)}")
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(jac_cli.main(run, parser=build_parser()))
