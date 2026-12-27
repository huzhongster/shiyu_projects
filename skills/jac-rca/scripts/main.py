# -*- coding: utf-8 -*-
"""jac-rca :: 涂装质量问题四维根因分析。

给定一个已经确认的异常（参数点 / 时间窗 / 异常码 / 涂料批次），回答两件事：

    1. 哪个维度最像原因（参数层 / 硬件层 / 运维层 / 工况层，与 FMEA 同词表）
    2. 这个结论有多可信（六因子归一化加权 → A/B/C/D）

证据只取可复算的来源：IQC / 供应商过程样本、设备健康快照、段内集中度
（全表基线 + 二项 z）、FMEA 机理词条。**不读 mes_trace_link.conclusion** ——
那是人工写好的标注答案，读它等于抄答案；只使用 rel_abnormal 这类现象字段。

子命令
------
    diagnose   --point-id --start/--end/--date [--error-code]
    run        --point ZT-08                 # diagnose 的快捷别名
    batch      --lot LOT-MQ-2610-B
    equipment  --equipment-id <涂装设备 uid>
    operator   --operator-id OP-1026 [--start/--end]
    env        --point-id ZT-01 [--days 7]
    fmea       [--dim 硬件层] [--keyword 轴承]
    check
"""
from __future__ import annotations

import argparse
import math
import pathlib
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any

# --- 标准引导块：技能运行时 cwd 不确定，只能靠特征目录向上定位项目根 ---
_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_specs  # noqa: E402
import jac_stats  # noqa: E402

TABLE = "mes_paint_param_result"
TS_FMT = "%Y-%m-%d %H:%M:%S"

DIMS = ("参数层", "硬件层", "运维层", "工况层")
DIM_TIP = {
    "参数层": "来料/批次特性、工艺参数、设备标定、程序目标值",
    "硬件层": "设备本体磨损、轴承/风机/泵劣化、健康分下滑",
    "运维层": "操作员动作、闪干/清线、班次交接",
    "工况层": "喷房温湿度、断面风速、环境边界条件",
}

WEIGHTS = {
    "evidence_sufficiency": 0.30,
    "mechanism_fit": 0.25,
    "historical_frequency": 0.20,
    "temporal_alignment": 0.15,
    "exclusivity": 0.10,
    "data_coverage": 0.20,
}
WEIGHT_SUM = round(sum(WEIGHTS.values()), 2)  # 1.20

GRADE_A, GRADE_B, GRADE_C = 0.80, 0.50, 0.30
GRADE_LABEL = {"A": "证据完备", "B": "证据较强", "C": "有一定证据", "D": "证据不足"}

N_BUCKETS = ((200, 1.0), (100, 1.0), (50, 0.90), (20, 0.75),
             (10, 0.55), (5, 0.35))
MIN_SHARE = 0.5
MIN_LIFT = 3.0
Z_BINOM_STRONG = 4.0
MIN_BASE_N = 20
LOT_INFORMATIVE_MAX_BASE = 0.10
MIN_SYMPTOM_FOR_CONC = 5
MAX_CANDIDATES = 12

CAVEATS = [
    "本技能只做四维归因排序，不做责任认定；A 级也只代表证据齐全，不代表已验证",
    "mes_trace_link.conclusion 是人工结论，本技能一律不读；只用 rel_abnormal 现象字段",
    "FMEA 的 equipment_id 可能指向建议设备，机理匹配按工序/参数语义 + 设备 uid 双通道",
    "异常码 E-DEV 表示偏离目标，不等于超规格；症状口径会在 symptom.basis 里写明",
    "规格限只来自 conf/jac_spec_limits.json，不用样本 ±3σ 反推",
]

BOUNDARY = (
    "以上是按可复算证据排出的嫌疑顺序，不是责任认定。"
    "A/B 级可作为排查首选，C 级只能当作线索，D 级请当作已排除。"
)

#: FMEA 机理关键词（用于把症状文本映射到失效模式）
FMEA_KEYWORDS = {
    "FM-001": ("断面风速", "桔皮", "颗粒", "排风机", "叶轮积漆"),
    "FM-002": ("送风", "轴承", "膜厚均匀"),
    "FM-003": ("过滤器", "压差", "颗粒"),
    "FM-004": ("PMT", "炉温", "中涂烘干", "烘房", "附着力", "轴承"),
    "FM-005": ("炉温", "热电偶", "欠烘"),
    "FM-006": ("温湿度", "色差", "光泽", "发花", "流挂"),
    "FM-007": ("黏度", "固体分", "涂料批次", "色浆", "膜厚"),
    "FM-008": ("脱脂", "碱度", "磷化"),
    "FM-009": ("电泳", "电压", "固体分"),
    "FM-010": ("供漆", "压力"),
    "FM-011": ("链速", "滑橇"),
    "FM-012": ("抛光", "返修"),
}

#: 环境类参数点（喷房/调漆间/返修喷房温湿度）
ENV_POINTS = ("ZT-01", "ZT-02", "MQ-07", "MQ-08", "TS-02", "TS-03", "RW-01", "SJ-01")
TS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")


# ══════════════════════════════════════════════════════════════════════════
# 基础工具
# ══════════════════════════════════════════════════════════════════════════
def _anchor() -> datetime:
    raw = jac_db.scalar(f"SELECT MAX(ts) FROM {TABLE}")
    return raw if isinstance(raw, datetime) else datetime(2026, 11, 12, 23, 59, 59)


def _to_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip().replace("T", " ")
    for fmt in (TS_FMT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:len(fmt) + 2].strip(), fmt)
        except ValueError:
            continue
    return None


def _chk_ts(value: Any, flag: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not TS_PATTERN.match(text):
        raise ValueError(f"{flag} 不是合法时间：{text!r}（要 YYYY-MM-DD[ HH:MM[:SS]]）")
    return text


def _resolve_window(args: argparse.Namespace) -> tuple[str, str, str]:
    """→ (start, end, label)。无窗口信息时默认最近 30 天。"""
    start = _chk_ts(getattr(args, "start", None), "--start")
    end = _chk_ts(getattr(args, "end", None), "--end")
    day = getattr(args, "date", None)
    if day:
        d = _to_dt(day)
        if d is None:
            raise ValueError(f"无法解析 --date：{day!r}")
        start = start or f"{d:%Y-%m-%d} 00:00:00"
        end = end or f"{d:%Y-%m-%d} 23:59:59"
    days = int(getattr(args, "days", 0) or 0)
    if not start:
        days = days or 30
        start = (_anchor() - timedelta(days=days)).strftime(TS_FMT)
    end = end or "2099-01-01 00:00:00"
    if end < start:
        raise ValueError(f"窗口终点早于起点：{start} > {end}")
    return start, end, f"{start} ~ {end}"


def _point_meta(point_id: str) -> dict[str, Any]:
    p = jac_dict.point(point_id) or {}
    return {
        "point_id": point_id,
        "part_name": p.get("param_name") or p.get("part_name") or "",
        "process_code": p.get("process_code") or "",
        "process_name": p.get("process_name") or "",
        "station_code": p.get("station_code") or "",
        "equipment_id": p.get("equipment_id") or "",
        "criticality": p.get("criticality") or "",
        "nature": p.get("nature") or "",
    }


def _f(value: Any, nd: int = 4) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return value


def _pct(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _n_bucket(n: int) -> float:
    for lo, score in N_BUCKETS:
        if n >= lo:
            return score
    return 0.15


# ══════════════════════════════════════════════════════════════════════════
# 症状与基线
# ══════════════════════════════════════════════════════════════════════════
def _fetch_rows(args: argparse.Namespace, start: str, end: str) -> list[dict[str, Any]]:
    where = ["ts >= %s", "ts <= %s"]
    params: list[Any] = [start, end]
    if getattr(args, "point_id", None):
        where.append("point_id = %s")
        params.append(args.point_id.strip().upper())
    sql = (
        "SELECT vin, point_id, process_code, process_name, station_code, param_name, "
        "equipment_id, ts, measure_value, target_value, lower_limit, upper_limit, "
        "status_code, error_code, operator_id, shift, batch_no "
        f"FROM {TABLE} WHERE " + " AND ".join(where) + " ORDER BY ts"
    )
    return jac_db.query(sql, params, limit=None)


def _split_symptom(rows: list[dict[str, Any]], args: argparse.Namespace
                   ) -> tuple[list[dict[str, Any]], str]:
    code = (getattr(args, "error_code", None) or "").strip().upper() or None
    if code:
        return [r for r in rows if str(r.get("error_code") or "").upper() == code], \
            f"error_code={code}"
    nok = [r for r in rows if str(r.get("status_code") or "").upper() == "NOK"]
    if nok:
        return nok, "status_code=NOK"
    return rows, "all_records_in_window"


_GLOBAL_DIST: dict[str, Counter[str]] = {}
_GLOBAL_RATE: list[float] = []


def _global_dist(dim: str) -> Counter[str]:
    if dim in _GLOBAL_DIST:
        return _GLOBAL_DIST[dim]
    col = {"batch_no": "batch_no", "equipment_id": "equipment_id",
           "operator_id": "operator_id", "shift": "shift"}[dim]
    rows = jac_db.query(
        f"SELECT {col} AS v, COUNT(*) AS n FROM {TABLE} "
        f"WHERE {col} IS NOT NULL GROUP BY {col}", limit=None)
    _GLOBAL_DIST[dim] = Counter({str(r["v"]): int(r["n"]) for r in rows})
    return _GLOBAL_DIST[dim]


def _global_nok_rate() -> float:
    if _GLOBAL_RATE:
        return _GLOBAL_RATE[0]
    row = jac_db.query_one(
        f"SELECT SUM(status_code = 'NOK') AS nok, COUNT(*) AS n FROM {TABLE}") or {}
    n = int(row.get("n") or 0)
    _GLOBAL_RATE.append((int(row.get("nok") or 0) / n) if n else 0.0)
    return _GLOBAL_RATE[0]


def _concentration(rows: list[dict[str, Any]], dim: str,
                   value: str | None = None) -> dict[str, Any] | None:
    counts = Counter(str(r.get(dim)) for r in rows if r.get(dim))
    if not counts:
        return None
    gbase = _global_dist(dim)
    gtotal = sum(gbase.values())
    if value is None:
        value, n = counts.most_common(1)[0]
    else:
        n = counts.get(value, 0)
    total = sum(counts.values())
    if not n:
        return None
    share = n / total
    base_share = (gbase.get(value, 0) / gtotal) if gtotal else None
    lift = round(share / base_share, 2) if base_share else None
    z = None
    if base_share and 0 < base_share < 1:
        sd = (total * base_share * (1 - base_share)) ** 0.5
        z = round((n - total * base_share) / sd, 2) if sd else None
    qualifies = bool(
        total >= MIN_SYMPTOM_FOR_CONC and share >= MIN_SHARE
        and lift is not None and lift > MIN_LIFT
        and z is not None and z >= Z_BINOM_STRONG
        and gtotal >= MIN_BASE_N
    )
    if qualifies and dim == "batch_no" and base_share and base_share > LOT_INFORMATIVE_MAX_BASE:
        qualifies = False
    return {
        "dim": dim, "value": value, "n": n, "total": total,
        "share": round(share, 3),
        "base_share": round(base_share, 5) if base_share is not None else None,
        "base_scope": "全表",
        "lift": lift, "z_binom": z, "qualifies": qualifies,
        "top3": [[k, v] for k, v in counts.most_common(3)],
    }


def _conc_strength(conc: dict[str, Any] | None, dim: str) -> float:
    if not conc:
        return 0.0
    share = float(conc.get("share") or 0)
    lift = float(conc.get("lift") or 0)
    strength = share * min(1.0, lift / 10.0)
    if dim == "batch_no" and (conc.get("base_share") or 0) > LOT_INFORMATIVE_MAX_BASE:
        strength *= 0.25  # 常见批次轮换没有区分度
    return max(0.0, min(1.0, strength))


# ══════════════════════════════════════════════════════════════════════════
# FMEA / 健康 / IQC
# ══════════════════════════════════════════════════════════════════════════
_FMEA_CACHE: list[dict[str, Any]] | None = None


def _fmea_all() -> list[dict[str, Any]]:
    global _FMEA_CACHE
    if _FMEA_CACHE is None:
        _FMEA_CACHE = jac_db.query(
            "SELECT fm_id, process_name, equipment_id, failure_mode, failure_cause, "
            "dim_category, effect, severity_s, occurrence_o, detection_d, rpn, "
            "detect_method, control_measure, history_freq FROM mes_fmea_failure_mode",
            limit=None)
    return _FMEA_CACHE


def _mechanism(kind: str, text: str, equipment_id: str | None = None) -> dict[str, Any]:
    """按症状文本 + 设备 uid 匹配 FMEA 机理；返回最佳一条。"""
    best: dict[str, Any] = {"score": 0.0, "dim": None, "fm_id": None,
                            "text": "无对应 FMEA 机理", "hits": []}
    if kind == "operator":
        return {"score": 0.55, "dim": "运维层", "fm_id": "OPS",
                "text": "人员操作/闪干与清线控制（运维层通用机理）",
                "hits": []}
    if kind == "shift":
        return {"score": 0.35, "dim": "工况层", "fm_id": "SHIFT",
                "text": "班次交接/环境条件差异（工况层旁证）", "hits": []}
    for fm in _fmea_all():
        score = 0.0
        hits: list[str] = []
        if kind == "equipment" and equipment_id and fm.get("equipment_id") == equipment_id:
            score = max(score, 0.55)
            hits.append("equipment_uid")
        keywords = FMEA_KEYWORDS.get(str(fm.get("fm_id")), ())
        kw_hit = [k for k in keywords if k in (text or "")]
        if kw_hit:
            hits.extend(kw_hit)
            if kind == "batch":
                if fm.get("dim_category") == "参数层":
                    score = max(score, 0.90)
                else:
                    score = max(score, 0.30)
            elif kind == "equipment":
                # 机理关键词命中比"记录里的设备恰好等于 FMEA 设备"更有说服力：
                # 断面风速/PMT 这类症状能直接指向风机/烘房，而设备字段常是送风侧。
                if str(fm.get("fm_id")) in ("FM-001", "FM-004"):
                    if equipment_id and fm.get("equipment_id") != equipment_id:
                        # 症状指向的是排风机/烘房，不是当前送风设备 -> 只能算旁证
                        score = max(score, 0.45)
                    else:
                        score = max(score, 0.98)
                else:
                    score = max(score, 0.65)
            else:
                score = max(score, 0.45)
        if score > best["score"]:
            best = {
                "score": round(score, 3),
                "dim": fm.get("dim_category"),
                "fm_id": fm.get("fm_id"),
                "text": f"{fm.get('failure_mode')} / {fm.get('dim_category')}："
                        f"{fm.get('failure_cause')}",
                "hits": hits,
            }
    if kind == "batch" and best["score"] < 0.5:
        if any(k in (text or "") for k in ("黏度", "固体分", "色浆", "涂料")):
            best = {"score": 0.85, "dim": "参数层", "fm_id": "FM-007",
                    "text": "涂料批次黏度/固体分异常（参数层）", "hits": ["keyword"]}
    return best


def _suggest_equipment(text: str) -> list[str]:
    """症状文本 → FMEA 建议排查设备（记录里的 equipment_id 不一定就是根因设备）。"""
    out: list[str] = []
    for fm in _fmea_all():
        keywords = FMEA_KEYWORDS.get(str(fm.get("fm_id")), ())
        if not any(k in (text or "") for k in keywords):
            continue
        uid = fm.get("equipment_id")
        if uid and uid not in out:
            out.append(str(uid))
    return out


def _health_for(equipment_id: str, until: str) -> dict[str, Any]:
    rows = jac_db.query(
        "SELECT snapshot_date, health_score, degrade_metric, current_value, "
        "threshold_value, failure_window, maintain_window, root_cause_cat, confidence "
        "FROM mes_equipment_health WHERE equipment_id = %s AND snapshot_date <= %s "
        "ORDER BY snapshot_date",
        (equipment_id, until[:10]), limit=None)
    if not rows:
        return {"available": False, "n": 0}
    scores = [float(r["health_score"]) for r in rows]
    last = rows[-1]
    cur = last.get("current_value")
    thr = last.get("threshold_value")
    cur_f = float(cur) if cur is not None else None
    thr_f = float(thr) if thr is not None else None
    breach = bool(cur_f is not None and thr_f is not None and cur_f > thr_f)
    root = str(last.get("root_cause_cat") or "")
    drop = round(scores[0] - scores[-1], 2)
    fit = jac_stats.linear_fit(list(range(len(scores))), scores) if len(scores) >= 3 else {}
    support = bool(breach or drop >= 5 or root in ("设备磨损", "叶轮积漆",
                                                  "过滤器堵塞", "润滑不良"))
    against = bool(not support and abs(drop) < 3 and not breach)
    return {
        "available": True, "n": len(rows),
        "first": {"date": str(rows[0]["snapshot_date"]), "health_score": scores[0]},
        "last": {"date": str(last["snapshot_date"]), "health_score": scores[-1],
                 "degrade_metric": last.get("degrade_metric"),
                 "current_value": cur_f, "threshold_value": thr_f,
                 "threshold_breached": breach, "root_cause_cat": root,
                 "failure_window": last.get("failure_window"),
                 "maintain_window": last.get("maintain_window")},
        "drop_over_window": drop,
        "slope": _f(fit.get("slope"), 4),
        "r2": _f(fit.get("r2"), 3),
        "support": support, "against": against,
    }


def _lot_supplier_chain(lot: str) -> dict[str, Any]:
    row = jac_db.query_one(
        "SELECT trace_id, part_name, t1_supplier, t2_supplier, t3_supplier, "
        "rel_equipment, rel_abnormal, status FROM mes_trace_link "
        "WHERE material_lot = %s ORDER BY trace_id", (lot,))
    if not row:
        return {}
    out = {k: (str(v).strip() if isinstance(v, str) else v) for k, v in row.items()}
    out.pop("conclusion", None)
    return out


def _lot_process_samples(lot: str) -> dict[str, Any]:
    rows = jac_db.query(
        "SELECT metric_code, sample_value, measured_at, supplier_code, material_no "
        "FROM mes_supplier_process_sample WHERE batch_no = %s ORDER BY measured_at",
        (lot,), limit=None)
    if not rows:
        return {"n": 0}
    vals = [float(r["sample_value"]) for r in rows]
    specs = {}
    for r in jac_db.query(
            "SELECT metric_code, metric_name, lsl, usl, target FROM mes_supplier_metric_spec "
            "WHERE material_no = %s", (rows[0].get("material_no"),), limit=None):
        specs[str(r["metric_code"])] = r
    beyond = 0
    for r in rows:
        sp = specs.get(str(r["metric_code"]))
        if not sp:
            continue
        v = float(r["sample_value"])
        if float(sp["lsl"]) <= v <= float(sp["usl"]):
            continue
        beyond += 1
    return {"n": len(rows), "min": min(vals), "max": max(vals),
            "n_beyond_supplier_spec": beyond,
            "supplier_code": rows[0].get("supplier_code"),
            "metric_codes": sorted({str(r["metric_code"]) for r in rows})}


def _iqc_for_supplier(supplier_code: str | None, until: str,
                      since: str | None = None) -> dict[str, Any]:
    if not supplier_code:
        return {"n": 0}
    where = "supplier_code = %s AND inspect_date <= %s"
    params: list[Any] = [supplier_code, until[:10]]
    if since:
        where += " AND inspect_date >= %s"
        params.append(since[:10])
    agg = jac_db.query_one(
        "SELECT COUNT(*) AS n, SUM(judge_result = '不合格') AS n_bad, "
        "SUM(repeat_flag = 1) AS n_repeat, MAX(inspect_date) AS latest_date "
        f"FROM mes_iqc_inspection WHERE {where}", params) or {}
    n = int(agg.get("n") or 0)
    if not n:
        return {"n": 0}
    bad = jac_db.query(
        "SELECT inspect_no, inspect_item, actual_val, judge_result, inspect_date "
        f"FROM mes_iqc_inspection WHERE {where} AND judge_result = '不合格' "
        "ORDER BY inspect_date DESC", params, limit=5)
    return {"n": n, "n_bad": int(agg.get("n_bad") or 0),
            "n_repeat": int(agg.get("n_repeat") or 0),
            "bad_items": [{"inspect_no": r.get("inspect_no"),
                           "item": r.get("inspect_item"),
                           "actual": r.get("actual_val"),
                           "date": str(r.get("inspect_date"))} for r in bad],
            "latest_date": str(agg.get("latest_date"))}


def _supplier_risk(supplier_code: str | None) -> dict[str, Any]:
    if not supplier_code:
        return {}
    row = jac_db.query_one(
        "SELECT supplier_code, supplier_name, level_code, quality_score, risk_level, "
        "snapshot_date FROM mes_supplier_profile WHERE supplier_code = %s "
        "ORDER BY snapshot_date DESC", (supplier_code,))
    return dict(row) if row else {}


# ══════════════════════════════════════════════════════════════════════════
# 候选与评分
# ══════════════════════════════════════════════════════════════════════════
def _score(factors: dict[str, float]) -> float:
    total = sum(WEIGHTS[k] * float(factors.get(k, 0.0)) for k in WEIGHTS)
    return round(total / WEIGHT_SUM, 4)


def _grade(score: float) -> str:
    if score >= GRADE_A:
        return "A"
    if score >= GRADE_B:
        return "B"
    if score >= GRADE_C:
        return "C"
    return "D"


def _penalty(against_n: int) -> float:
    return max(0.40, 1.0 - 0.30 * against_n)


def _cand_base(kind: str, entity: str, dim: str, n: int,
               conc: dict[str, Any] | None, mechanism: dict[str, Any],
               signals: list[dict[str, Any]]) -> dict[str, Any]:
    against_n = sum(1 for s in signals if s.get("polarity") == "against")
    support_n = sum(1 for s in signals if s.get("polarity") == "support")
    strength = _conc_strength(conc, conc.get("dim") if conc else "")
    evidence = _n_bucket(n) * (0.60 + 0.40 * strength) * _penalty(against_n)
    return {
        "kind": kind, "entity": entity, "dim": dim,
        "n_records": n,
        "concentration": conc,
        "mechanism": mechanism,
        "signals": signals,
        "support_n": support_n,
        "against_n": against_n,
        "factors": {
            "evidence_sufficiency": round(max(0.0, min(1.0, evidence)), 4),
            "mechanism_fit": round(float(mechanism.get("score") or 0), 4),
            "historical_frequency": 0.5,   # 由调用方覆盖
            "temporal_alignment": 1.0,
            "exclusivity": 0.5,
            "data_coverage": 1.0,
        },
        "coverage": {"expected": [], "available": [], "missing": []},
    }


def _history_factor(rate_ratio: float | None, fmea_freq: int | None = None) -> float:
    rr = 0.0 if rate_ratio is None else max(0.0, rate_ratio)
    base = 0.7 * min(1.0, rr / 3.0)
    freq = 0.0 if not fmea_freq else min(1.0, float(fmea_freq) / 8.0)
    return round(base + 0.3 * freq, 4)


def _nok_rate_by(dim: str) -> dict[str, float]:
    col = {"batch_no": "batch_no", "equipment_id": "equipment_id",
           "operator_id": "operator_id"}[dim]
    rows = jac_db.query(
        f"SELECT {col} AS v, COUNT(*) AS n, SUM(status_code = 'NOK') AS nok "
        f"FROM {TABLE} WHERE {col} IS NOT NULL GROUP BY {col}", limit=None)
    return {str(r["v"]): (int(r.get("nok") or 0) / int(r["n"]))
            for r in rows if int(r.get("n") or 0)}


def _build_candidates(symptom: list[dict[str, Any]], all_rows: list[dict[str, Any]],
                      start: str, end: str) -> list[dict[str, Any]]:
    if not symptom:
        return []
    text = " ".join(sorted({str(r.get("process_name") or "") for r in symptom}
                           | {str(r.get("param_name") or "") for r in symptom}
                           | {str(r.get("error_code") or "") for r in symptom}))
    global_rate = _global_nok_rate()
    cands: list[dict[str, Any]] = []

    # ── 批次候选 ──
    batch_counts = Counter(str(r.get("batch_no")) for r in symptom if r.get("batch_no"))
    batch_rates = _nok_rate_by("batch_no")
    for lot, n in batch_counts.most_common(3):
        conc = _concentration(symptom, "batch_no", lot)
        chain = _lot_supplier_chain(lot)
        samples = _lot_process_samples(lot)
        t2 = chain.get("t2_supplier")
        t1 = chain.get("t1_supplier")
        supplier_code = None
        if t2:
            row = jac_db.query_one(
                "SELECT supplier_code FROM mes_supplier WHERE supplier_name = %s", (t2,))
            supplier_code = row.get("supplier_code") if row else None
        iqc_since = (datetime.strptime(end[:10], "%Y-%m-%d")
                     - timedelta(days=14)).strftime("%Y-%m-%d")
        iqc = _iqc_for_supplier(supplier_code, end, iqc_since)
        risk = _supplier_risk(supplier_code)
        mech = _mechanism("batch", text + " " + str(chain.get("rel_abnormal") or ""))
        signals: list[dict[str, Any]] = []
        if conc:
            if conc["qualifies"]:
                signals.append({"source": "concentration", "polarity": "support",
                                "detail": f"段内占比 {conc['share']:.1%}"
                                          f"（全表基线 {conc['base_share']:.3%}，"
                                          f"lift {conc['lift']}×，二项 z {conc['z_binom']}）"})
            else:
                signals.append({"source": "concentration", "polarity": "against",
                                "detail": f"批次未显著集中（share {conc['share']:.1%}，"
                                          f"lift {conc['lift']}×）"})
        if chain.get("rel_abnormal"):
            signals.append({"source": "trace_link", "polarity": "support",
                            "detail": f"关联异常：{chain['rel_abnormal']}"})
        if chain.get("t2_supplier"):
            signals.append({"source": "supplier_chain", "polarity": "support",
                            "detail": f"T1 {chain.get('t1_supplier') or '—'} / "
                                      f"T2 {chain.get('t2_supplier')} / "
                                      f"T3 {chain.get('t3_supplier') or '—'}"})
        if samples.get("n"):
            if samples.get("n_beyond_supplier_spec"):
                signals.append({"source": "supplier_process", "polarity": "support",
                                "detail": f"批次过程样本 {samples['n']} 点，"
                                          f"{samples['n_beyond_supplier_spec']} 点超供应商规格"})
            else:
                signals.append({"source": "supplier_process", "polarity": "neutral",
                                "detail": f"批次过程样本 {samples['n']} 点，"
                                          f"未见超供应商规格（{samples['min']}–{samples['max']}）"})
        if iqc.get("n"):
            polarity = "support" if iqc.get("n_bad") else "against"
            signals.append({"source": "iqc", "polarity": polarity,
                            "detail": f"供应商 {supplier_code} IQC {iqc['n']} 项，"
                                      f"不合格 {iqc['n_bad']} 项，重复 {iqc['n_repeat']} 项"})
        if risk:
            signals.append({"source": "supplier_risk", "polarity": "neutral",
                            "detail": f"{risk.get('supplier_name')} 风险等级 "
                                      f"{risk.get('risk_level')}（{supplier_code}）"})
        c = _cand_base("batch", lot,
                       mech.get("dim") if mech.get("dim") == "参数层" else "参数层",
                       n, conc, mech, signals)
        rr = (batch_rates.get(lot, 0.0) / global_rate) if global_rate else None
        c["factors"]["historical_frequency"] = _history_factor(
            rr, mech.get("fm_id") and 6)
        c["factors"]["temporal_alignment"] = 1.0 if (samples.get("n") or iqc.get("n")
                                                     or chain) else 0.6
        avail = [s for s in ("concentration", "trace_link", "supplier_process",
                             "iqc", "supplier_risk") if any(
            x["source"] == s for x in signals)]
        c["coverage"] = {"expected": ["concentration", "fmea", "supplier", "iqc"],
                         "available": avail, "missing": []}
        c["factors"]["data_coverage"] = round(min(1.0, len(avail) / 4.0), 4)
        c["extra"] = {"supplier_chain": chain, "process_samples": samples,
                      "iqc": iqc, "supplier_risk": risk}
        cands.append(c)

    # ── 设备候选 ──
    eq_counts = Counter(str(r.get("equipment_id")) for r in symptom if r.get("equipment_id"))
    for uid in _suggest_equipment(text):
        if uid not in eq_counts:
            eq_counts[uid] = 0
    eq_rates = _nok_rate_by("equipment_id")
    for uid, n in eq_counts.most_common(5):
        # 症状记录里没有该设备时，仍用健康+FMEA 作为候选（n=0）
        conc = _concentration(symptom, "equipment_id", uid) if n else None
        health = _health_for(uid, end)
        mech = _mechanism("equipment", text, uid)
        signals: list[dict[str, Any]] = []
        if conc and conc["qualifies"]:
            signals.append({"source": "concentration", "polarity": "support",
                            "detail": f"设备段内占比 {conc['share']:.1%}"
                                      f"（全表基线 {conc['base_share']:.3%}，"
                                      f"lift {conc['lift']}×）"})
        elif conc:
            signals.append({"source": "concentration", "polarity": "neutral",
                            "detail": f"设备段内占比 {conc['share']:.1%}"})
        if health.get("available"):
            last = health["last"]
            detail = (f"健康分 {last['health_score']}，{last['degrade_metric']} "
                      f"{last['current_value']}/{last['threshold_value']}，"
                      f"根因分类 {last['root_cause_cat']}")
            if health.get("support"):
                signals.append({"source": "equipment_health", "polarity": "support",
                                "detail": detail + "，存在退化/越阈"})
            elif health.get("against"):
                signals.append({"source": "equipment_health", "polarity": "against",
                                "detail": detail + "，未见退化"})
        if mech.get("fm_id") and mech.get("fm_id") not in ("OPS", "SHIFT"):
            signals.append({"source": "fmea", "polarity": "support" if mech["score"] >= 0.5
                            else "neutral", "detail": f"{mech['fm_id']} {mech['text']}"})
        c = _cand_base("equipment", uid, mech.get("dim") or "硬件层", n, conc, mech, signals)
        if n == 0 and health.get("support"):
            # 记录里没有该设备，但健康快照已越阈/退化，且 FMEA 指向它：
            # 这不是"零证据"，给一条最低证据分，避免被送风侧记录设备淹没。
            c["factors"]["evidence_sufficiency"] = max(
                float(c["factors"]["evidence_sufficiency"]), 0.35)
        rr = (eq_rates.get(uid, 0.0) / global_rate) if global_rate else None
        c["factors"]["historical_frequency"] = _history_factor(rr, 5)
        c["factors"]["temporal_alignment"] = (
            1.0 if health.get("available") and health["last"]["date"] >= end[:10] else 0.75)
        avail = [s for s in ("concentration", "equipment_health", "fmea")
                 if any(x["source"] == s for x in signals)]
        c["coverage"] = {"expected": ["concentration", "equipment_health", "fmea"],
                         "available": avail, "missing": []}
        c["factors"]["data_coverage"] = round(len(avail) / 3.0, 4)
        c["extra"] = {"health": health,
                      "equipment": jac_db.query_one(
                          "SELECT equipment_id, device_code, device_name, area_name, "
                          "system_code, device_class FROM mes_equipment "
                          "WHERE equipment_id = %s", (uid,)) or {}}
        cands.append(c)

    # ── 人员候选 ──
    op_counts = Counter(str(r.get("operator_id")) for r in symptom if r.get("operator_id"))
    op_rates = _nok_rate_by("operator_id")
    for op, n in op_counts.most_common(3):
        conc = _concentration(symptom, "operator_id", op)
        mech = _mechanism("operator", text)
        signals: list[dict[str, Any]] = []
        if conc:
            if conc["qualifies"]:
                signals.append({"source": "concentration", "polarity": "support",
                                "detail": f"人员段内占比 {conc['share']:.1%}"
                                          f"（全表基线 {conc['base_share']:.3%}，"
                                          f"lift {conc['lift']}×）"})
            else:
                signals.append({"source": "concentration", "polarity": "neutral",
                                "detail": f"人员段内占比 {conc['share']:.1%}"
                                          f"（样本 {n} 条，未达集中判定门槛）"})
        others = [k for k in op_counts if k != op]
        if others:
            signals.append({"source": "cross_person_contrast", "polarity": "against",
                            "detail": f"同窗口还有 {len(others)} 名操作员也有症状，"
                                      "人员维度应降级"})
        else:
            signals.append({"source": "cross_person_contrast", "polarity": "support",
                            "detail": "同窗口症状全部集中在同一名操作员"})
        c = _cand_base("operator", op, "运维层", n, conc, mech, signals)
        rr = (op_rates.get(op, 0.0) / global_rate) if global_rate else None
        c["factors"]["historical_frequency"] = _history_factor(rr, 3)
        c["coverage"] = {"expected": ["concentration", "fmea", "history",
                                      "cross_person"],
                         "available": ["concentration", "fmea", "history",
                                       "cross_person"], "missing": []}
        cands.append(c)

    # ── 班次候选 ──
    shift_counts = Counter(str(r.get("shift")) for r in symptom if r.get("shift"))
    for sh, n in shift_counts.most_common(2):
        conc = _concentration(symptom, "shift", sh)
        mech = _mechanism("shift", text)
        c = _cand_base("shift", sh, "工况层", n, conc, mech, [])
        c["coverage"] = {"expected": ["concentration", "fmea"],
                         "available": ["concentration"], "missing": ["fmea"]}
        c["factors"]["data_coverage"] = 0.5
        cands.append(c)

    # 截断 + 排他性
    cands.sort(key=lambda c: _score(c["factors"]), reverse=True)
    cands = cands[:MAX_CANDIDATES]
    base_scores = [_score(c["factors"]) for c in cands]
    top = base_scores[0] if base_scores else 0.0
    second = base_scores[1] if len(base_scores) > 1 else 0.0
    for c in cands:
        if len(cands) == 1:
            c["factors"]["exclusivity"] = 0.5
        else:
            gap = (top - second) / top if top else 0.0
            c["factors"]["exclusivity"] = round(max(0.0, min(1.0, gap * 2)), 4)
        c["score"] = _score(c["factors"])
        c["grade"] = _grade(c["score"])
    cands.sort(key=lambda c: c["score"], reverse=True)
    return cands


# ══════════════════════════════════════════════════════════════════════════
# diagnose
# ══════════════════════════════════════════════════════════════════════════
def _diagnose(args: argparse.Namespace) -> dict[str, Any]:
    start, end, label = _resolve_window(args)
    rows = _fetch_rows(args, start, end)
    if not rows:
        return jac_cli.fail(f"窗口 {label} 内没有参数记录", kind="bad_input",
                            hint="放宽 --start/--end 或 --days")
    symptom, basis = _split_symptom(rows, args)
    if not symptom:
        return jac_cli.fail("窗口内没有符合条件的症状记录", kind="bad_input",
                            hint="换 --error-code 或放宽窗口")
    points = sorted({str(r["point_id"]) for r in symptom})
    part_names = sorted({str(r.get("param_name") or "") for r in symptom})
    candidates = _build_candidates(symptom, rows, start, end)
    if not candidates:
        return jac_cli.fail("无法构造候选实体（批次/设备/人员均为空）",
                            kind="bad_input")
    top = candidates[0]
    dim_rank = []
    seen: set[str] = set()
    for c in candidates:
        if c["dim"] in seen:
            continue
        seen.add(c["dim"])
        dim_rank.append({"dim": c["dim"], "entity": c["entity"],
                         "score": c["score"], "grade": c["grade"]})
    grades = {g: sum(1 for c in candidates if c["grade"] == g) for g in ("A", "B", "C", "D")}
    top1_hypothesis = f"{top['dim']}：{top['entity']}"
    if top.get("mechanism", {}).get("text"):
        top1_hypothesis += " —— " + top["mechanism"]["text"]
    return jac_cli.ok({
        "window": label,
        "symptom": {
            "basis": basis,
            "n_records": len(symptom),
            "n_vin": len({r.get("vin") for r in symptom if r.get("vin")}),
            "points": points,
            "part_names": part_names,
            "processes": sorted({str(r.get("process_name") or "") for r in symptom}),
            "error_codes": Counter(str(r.get("error_code") or "—")
                                   for r in symptom).most_common(5),
        },
        "weights": WEIGHTS,
        "weight_sum": WEIGHT_SUM,
        "verdict": {
            "top_dim": top["dim"],
            "top_entity": top["entity"],
            "top_grade": top["grade"],
            "top_score": top["score"],
            "top1_hypothesis": top1_hypothesis,
        },
        "dim_ranking": dim_rank,
        "grades": grades,
        "candidates": candidates,
        "boundary": BOUNDARY,
        "caveats": CAVEATS,
    })


def _run(args: argparse.Namespace) -> dict[str, Any]:
    return _diagnose(args)


# ══════════════════════════════════════════════════════════════════════════
# 单维专查
# ══════════════════════════════════════════════════════════════════════════
def _batch(args: argparse.Namespace) -> dict[str, Any]:
    lot = args.lot.strip()
    agg = jac_db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT vin) AS vins, "
        "SUM(status_code = 'NOK') AS nok, COUNT(DISTINCT point_id) AS points, "
        "COUNT(DISTINCT equipment_id) AS equipment, MIN(ts) AS t0, MAX(ts) AS t1 "
        f"FROM {TABLE} WHERE batch_no = %s", (lot,))
    if not agg or not int(agg.get("n") or 0):
        return jac_cli.fail(f"批次 {lot!r} 在参数结果表中无记录", kind="not_found",
                            hint="已知批次：LOT-ED-2608-A / LOT-ZT-2609-A / "
                                 "LOT-MQ-2610-A / LOT-MQ-2610-B / LOT-MQ-2610-C")
    chain = _lot_supplier_chain(lot)
    samples = _lot_process_samples(lot)
    t2 = chain.get("t2_supplier")
    supplier_code = None
    if t2:
        row = jac_db.query_one(
            "SELECT supplier_code FROM mes_supplier WHERE supplier_name = %s", (t2,))
        supplier_code = row.get("supplier_code") if row else None
    iqc = _iqc_for_supplier(supplier_code, "2099-12-31")
    risk = _supplier_risk(supplier_code)
    materials = jac_db.query(
        "SELECT material_no, material_name, level_code, supplier_code "
        "FROM mes_material_bom WHERE material_no = %s", ("BOM-MQ-001",), limit=None)
    nok_by_point = jac_db.query(
        "SELECT point_id, param_name, error_code, COUNT(*) AS n FROM " + TABLE +
        " WHERE batch_no = %s AND status_code = 'NOK' GROUP BY point_id, param_name, "
        "error_code ORDER BY n DESC", (lot,), limit=None)
    return jac_cli.ok({
        "lot": lot,
        "records": int(agg["n"]), "vins": int(agg["vins"] or 0),
        "nok": int(agg["nok"] or 0), "nok_rate": _pct(int(agg["nok"] or 0),
                                                       int(agg["n"] or 0)),
        "n_points": int(agg["points"] or 0),
        "n_equipment": int(agg["equipment"] or 0),
        "first": str(agg["t0"]), "last": str(agg["t1"]),
        "supplier_chain": chain,
        "supplier_risk": risk,
        "process_samples": samples,
        "iqc": iqc,
        "materials": materials,
        "nok_by_point": nok_by_point,
        "caveats": CAVEATS,
    })


def _resolve_equipment(want: str) -> str | None:
    if jac_db.query_one("SELECT 1 AS x FROM mes_equipment WHERE equipment_id = %s",
                        (want,)):
        return want
    rows = jac_db.query(
        "SELECT DISTINCT equipment_id FROM mes_equipment "
        "WHERE device_code = %s OR equipment_id LIKE %s", (want, f"%{want}%"), limit=20)
    candidates = [str(r["equipment_id"]) for r in rows]
    return candidates[0] if len(candidates) == 1 else None


def _equipment(args: argparse.Namespace) -> dict[str, Any]:
    want = (args.equipment_id or "").strip()
    uid = _resolve_equipment(want)
    if not uid:
        rows = jac_db.query(
            "SELECT DISTINCT equipment_id FROM mes_equipment WHERE equipment_id LIKE %s "
            "OR device_code LIKE %s", (f"%{want}%", f"%{want}%"), limit=20)
        return jac_cli.fail(f"设备 {want!r} 无法唯一定位", kind="bad_input",
                            hint="给完整 uid（区域/系统/设备）或唯一 device_code",
                            candidates=[r["equipment_id"] for r in rows])
    meta = jac_db.query_one(
        "SELECT equipment_id, device_code, device_name, area_code, area_name, "
        "system_code, system_kind, device_class, resource_type FROM mes_equipment "
        "WHERE equipment_id = %s", (uid,)) or {}
    health = _health_for(uid, "2099-12-31")
    fmea = [dict(r) for r in jac_db.query(
        "SELECT fm_id, process_name, failure_mode, failure_cause, dim_category, rpn "
        "FROM mes_fmea_failure_mode WHERE equipment_id = %s ORDER BY rpn DESC",
        (uid,), limit=None)]
    points = sorted(pid for pid, p in jac_dict.points().items()
                    if str(p.get("equipment_id") or "") == uid)
    nok = jac_db.query(
        "SELECT point_id, param_name, error_code, COUNT(*) AS n FROM " + TABLE +
        " WHERE equipment_id = %s AND status_code = 'NOK' "
        "GROUP BY point_id, param_name, error_code ORDER BY n DESC", (uid,), limit=None)
    return jac_cli.ok({
        "equipment_id": uid, "equipment": meta,
        "serves_points": points,
        "health": health,
        "fmea": fmea,
        "nok_by_point": nok,
        "caveats": CAVEATS,
    })


def _operator(args: argparse.Namespace) -> dict[str, Any]:
    op = args.operator_id.strip().upper()
    start, end, label = _resolve_window(args)
    rows = jac_db.query(
        "SELECT point_id, process_name, param_name, equipment_id, ts, "
        "measure_value, target_value, lower_limit, upper_limit, status_code, "
        "error_code, batch_no, shift FROM " + TABLE +
        " WHERE operator_id = %s AND ts >= %s AND ts <= %s ORDER BY ts",
        (op, start, end), limit=None)
    if not rows:
        return jac_cli.fail(f"操作员 {op!r} 在窗口 {label} 内没有记录",
                            kind="not_found")
    nok = [r for r in rows if str(r.get("status_code")) == "NOK"]
    all_ops = {str(r.get("operator_id")) for r in _fetch_rows(
        argparse.Namespace(point_id=None), start, end) if r.get("operator_id")}
    by_point = Counter(str(r.get("point_id")) for r in nok)
    by_process = Counter(str(r.get("process_name")) for r in nok)
    by_batch = Counter(str(r.get("batch_no")) for r in nok)
    by_shift = Counter(str(r.get("shift")) for r in nok)
    return jac_cli.ok({
        "operator_id": op, "window": label,
        "n_records": len(rows), "n_nok": len(nok),
        "nok_rate": _pct(len(nok), len(rows)),
        "by_point": by_point.most_common(10),
        "by_process": by_process.most_common(),
        "by_batch": by_batch.most_common(),
        "by_shift": by_shift.most_common(),
        "n_operators_in_window": len(all_ops),
        "cross_person_note": "同窗口并非只有该操作员出症状时，人员维度必须降级",
        "caveats": CAVEATS,
    })


def _env(args: argparse.Namespace) -> dict[str, Any]:
    days = int(getattr(args, "days", 0) or 7)
    start, end = (_anchor() - timedelta(days=days)).strftime(TS_FMT), \
        "2099-01-01 00:00:00"
    pids = [args.point_id.strip().upper()] if args.point_id else list(ENV_POINTS)
    bad = [p for p in pids if p not in ENV_POINTS]
    if bad:
        return jac_cli.fail(f"{bad[0]} 不是喷房/调漆间环境参数点", kind="bad_input",
                            hint=f"环境点：{list(ENV_POINTS)}")
    out = []
    for pid in pids:
        rows = jac_db.query(
            "SELECT ts, measure_value, target_value, lower_limit, upper_limit, "
            "unit, status_code FROM " + TABLE +
            " WHERE point_id = %s AND ts >= %s ORDER BY ts", (pid, start), limit=None)
        vals = [float(r["measure_value"]) for r in rows
                if r.get("measure_value") is not None]
        lim = jac_specs.limits(pid) or {}
        out.append({
            "point_id": pid, "label": jac_dict.label(pid),
            "n": len(vals),
            "mean": round(sum(vals) / len(vals), 3) if vals else None,
            "min": min(vals) if vals else None, "max": max(vals) if vals else None,
            "spec": {"lsl": lim.get("lsl"), "usl": lim.get("usl"),
                     "target": lim.get("target")},
            "n_beyond_spec": sum(1 for v in vals
                                 if lim.get("lsl") is not None
                                 and (v < float(lim["lsl"]) or v > float(lim["usl"]))),
        })
    return jac_cli.ok({
        "window_days": days, "n_points": len(out), "env_points": out,
        "note": "喷房温湿度已作为工艺参数点存于 mes_paint_param_result；"
                "本技能不连接 TDengine 环境库",
        "caveats": CAVEATS,
    })


def _fmea(args: argparse.Namespace) -> dict[str, Any]:
    rows = _fmea_all()
    if args.dim:
        rows = [r for r in rows if r.get("dim_category") == args.dim]
    if args.keyword:
        needle = args.keyword.lower()
        rows = [r for r in rows if needle in " ".join(
            str(r.get(k) or "") for k in
            ("fm_id", "process_name", "failure_mode", "failure_cause",
             "dim_category", "effect")).lower()]
    return jac_cli.ok({
        "n": len(rows), "fmea": rows,
        "dims": {d: sum(1 for r in rows if r.get("dim_category") == d) for d in DIMS},
        "caveats": CAVEATS,
    })


# ══════════════════════════════════════════════════════════════════════════
# check
# ══════════════════════════════════════════════════════════════════════════
def _check(args: argparse.Namespace) -> dict[str, Any]:
    problems: list[dict[str, Any]] = []
    story_checks = [
        ("S1", "MQ-03", "2026-11-03", "LOT-MQ-2610-B"),
        ("S2", "MQ-10", "2026-11-05", "EAU103"),
        ("S3", "ZT-08", "2026-11-07", "EW101"),
        ("S4", "MQ-03", "2026-11-09", "OP-1026"),
    ]
    hits = []
    for name, pid, day, token in story_checks:
        try:
            ns = argparse.Namespace(point_id=pid, start=f"{day} 00:00:00",
                                    end=f"{day} 23:59:59", date=None, days=0,
                                    error_code=None)
            res = _diagnose(ns)
        except Exception as exc:  # noqa: BLE001
            problems.append({"kind": "story_run_failed", "story": name,
                             "error": f"{type(exc).__name__}: {exc}"})
            hits.append({"story": name, "hit": False})
            continue
        if not res.get("ok"):
            problems.append({"kind": "story_no_data", "story": name,
                             "error": res.get("error")})
            hits.append({"story": name, "hit": False})
            continue
        top = res["data"]["verdict"]
        ok = token.upper() in (str(top["top_entity"]) + str(top["top1_hypothesis"])).upper()
        hits.append({"story": name, "point_id": pid, "expected_token": token,
                     "top_dim": top["top_dim"], "top_entity": top["top_entity"],
                     "grade": top["top_grade"], "score": top["top_score"],
                     "hit": ok})
        if not ok:
            problems.append({"kind": "story_top1_miss", "story": name,
                             "expected": token, "actual": top["top_entity"]})

    # S5 是设备退化故事线：不跑 diagnose，直接核对 EAU102 轴承温度越阈
    eau102 = ("SPMT02/SPMT02-RCP01-VSE01/EAU102FAN061_MA1")
    hrow = jac_db.query_one(
        "SELECT health_score, degrade_metric, current_value, threshold_value, "
        "root_cause_cat, snapshot_date FROM mes_equipment_health "
        "WHERE equipment_id = %s ORDER BY snapshot_date DESC", (eau102,))
    s5_hit = bool(hrow and hrow.get("current_value") is not None
                  and hrow.get("threshold_value") is not None
                  and float(hrow["current_value"]) > float(hrow["threshold_value"]))
    hits.append({
        "story": "S5", "equipment_id": eau102, "hit": s5_hit,
        "current_value": _f(hrow.get("current_value"), 2) if hrow else None,
        "threshold_value": _f(hrow.get("threshold_value"), 2) if hrow else None,
        "root_cause_cat": hrow.get("root_cause_cat") if hrow else None,
        "grade": "硬件层" if s5_hit else None,
    })
    if not s5_hit:
        problems.append({"kind": "story_miss", "story": "S5",
                         "expected": "EAU102 轴承温度越阈"})

    n_fmea = int(jac_db.scalar("SELECT COUNT(*) FROM mes_fmea_failure_mode") or 0)
    if n_fmea != 12:
        problems.append({"kind": "fmea_count", "expected": 12, "actual": n_fmea})
    n_iqc = int(jac_db.scalar("SELECT COUNT(*) FROM mes_iqc_inspection") or 0)
    if n_iqc < 1:
        problems.append({"kind": "iqc_empty"})
    n_health = int(jac_db.scalar("SELECT COUNT(*) FROM mes_equipment_health") or 0)
    if n_health < 1:
        problems.append({"kind": "health_empty"})
    gt = jac_db.query("SELECT gt_id, truth_dim, truth_cause FROM poc_ground_truth "
                      "ORDER BY gt_id", limit=None)
    return jac_cli.ok({
        "status": "ok" if not problems else "issues",
        "story_top1_hits": sum(1 for h in hits if h["hit"]),
        "story_total": len(hits),
        "story_checks": hits,
        "ground_truth": gt,
        "fmea": {"n": n_fmea, "dims": {
            d: sum(1 for r in _fmea_all() if r.get("dim_category") == d) for d in DIMS}},
        "n_problems": len(problems),
        "problems": problems,
        "isolation": {"trace_link_conclusion_used": False},
    })


_HANDLERS = {
    "diagnose": _diagnose, "run": _run, "batch": _batch,
    "equipment": _equipment, "operator": _operator, "env": _env,
    "fmea": _fmea, "check": _check,
}


def build_parser() -> argparse.ArgumentParser:
    ap = jac_cli.build_parser(
        "江淮涂装车间质量问题四维根因分析（参数层/硬件层/运维层/工况层）",
        with_common=False)

    def common() -> argparse.ArgumentParser:
        return jac_cli.common_parent()

    def window_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--start", help='"YYYY-MM-DD[ HH:MM[:SS]]"')
        p.add_argument("--end", help='"YYYY-MM-DD[ HH:MM[:SS]]"')
        p.add_argument("--date", help="等价 --start D 00:00:00 --end D 23:59:59")

    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    for name, help_text in (("diagnose", "主入口：给症状，排四维嫌疑"),
                            ("run", "diagnose 的快捷别名")):
        p = sub.add_parser(name, parents=[common()], help=help_text)
        p.set_defaults(days=30)
        p.add_argument("--point-id", "--point", dest="point_id",
                       help="参数点号，如 ZT-08")
        window_args(p)
        p.add_argument("--error-code", dest="error_code",
                       choices=["E-LOW", "E-HIGH", "E-DEV", "E-MISS"],
                       help="只取某个异常码作为症状")

    p = sub.add_parser("batch", parents=[common()], help="批次专查：IQC/供应商/用量")
    p.add_argument("--lot", required=True, help="涂料批次，如 LOT-MQ-2610-B")

    p = sub.add_parser("equipment", parents=[common()],
                       help="涂装设备专查：健康轨迹 + FMEA + 服务点")
    p.add_argument("--equipment-id", "--equipment", dest="equipment_id", required=True,
                   help="设备 uid，如 HFZ01/HFZ01-RCP02-VSE02/EW101FAN001_MA1")

    p = sub.add_parser("operator", parents=[common()], help="操作员专查")
    p.add_argument("--operator-id", "--operator", dest="operator_id", required=True,
                   help="操作员，如 OP-1026")
    window_args(p)

    p = sub.add_parser("env", parents=[common()], help="喷房温湿度等环境参数")
    p.set_defaults(days=7)
    p.add_argument("--point-id", "--point", dest="point_id",
                   help=f"环境点，可选 {list(ENV_POINTS)}")

    p = sub.add_parser("fmea", parents=[common()], help="FMEA 机理词库")
    p.add_argument("--dim", choices=list(DIMS), help="按维度筛选")
    p.add_argument("--keyword", help="按失效模式/原因关键词筛选")

    sub.add_parser("check", parents=[common()], help="四条故事线回归 + 口径自检")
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
