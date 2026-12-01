# -*- coding: utf-8 -*-
"""services.supplier_spc —— 供应商过程/来料的 SPC 控制图与判异落库。

设计要点
--------
1. **一套算法**：控制限与判异全部走 ``skills/_shared/jac_supplier_spc.py``，
   生成器埋的故事线与平台算出的判异用的是同一份代码，不会出现"数据里明明有
   偏移、平台却说受控"。
2. **控制限冻结**：基线期（默认 8 周）算出 ``cl/ucl/lcl/sigma`` 后写进
   ``jac_supplier_spc_limit`` 并 ``is_locked=1``；之后每期只做**比对**，
   不重算限值。否则异常点会把自己的控制限撑大，越报越少。
3. **两路数据**：IQC 批次（计数型 p 图，变样本量）与过程参数测量点
   （计量型 I-MR）。两者都按「供应商 × 物料 × 指标」分册。
4. **判异去重**：``evaluate`` 已把滚动窗口并成连续区段，一次异常只落一条。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Sequence

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from dao import base as dao
from routes.api_v1.envelope import as_float, fmt_time, now, round_or_none
from skills._shared import jac_db
from skills._shared import jac_supplier_spc as spc

logger = logging.getLogger("jac_s800.services.supplier_spc")

__all__ = [
    "BASELINE_WEEKS",
    "EVAL_DAYS",
    "MIN_POINTS",
    "build_supplier",
    "recompute",
    "report",
    "series",
    "violations",
]

#: 基线期（周）与判异期（天）：基线算限、判异期只比对
BASELINE_WEEKS = 8
EVAL_DAYS = 7
#: 少于该点数不判异（Nelson 规则 R2 本身就要 9 点，8 点是下限）
MIN_POINTS = 8

_RED = "红灯"


# ── 取数 ────────────────────────────────────────────────────
@ttl_cache(600, name="services.supplier_spc.specs")
def _spec_map() -> dict[tuple[str, str], dict[str, Any]]:
    """``(material_no, metric_code) → {lsl, usl, target, name, unit, chart, subgroupN}``。

    规格表本身带 ``chart_type``（p / u / imr / xbar_r），优先用它；
    缺失时按 ``imr`` 兜底——过程参数默认单值测量。
    """
    try:
        rows = jac_db.query(
            "SELECT material_no, metric_code, metric_name, unit, chart_type, "
            "       lsl, usl, target, criticality, subgroup_n "
            "FROM mes_supplier_metric_spec",
            limit=5000,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取指标规格失败：%s", exc)
        return {}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        key = (str(r.get("material_no") or "").strip(),
               str(r.get("metric_code") or "").strip())
        chart = (r.get("chart_type") or "").strip().lower()
        out[key] = {
            "name": (r.get("metric_name") or "").strip(),
            "unit": (r.get("unit") or "").strip(),
            "chart": chart if chart in spc.CHARTS else "",
            "subgroupN": int(r.get("subgroup_n") or 1),
            "lsl": round_or_none(as_float(r.get("lsl")), 6),
            "usl": round_or_none(as_float(r.get("usl")), 6),
            "target": round_or_none(as_float(r.get("target")), 6),
            "critical": (r.get("criticality") or "").strip() in ("A", "B"),
        }
    return out


def _lf(material_no: str) -> str:
    """左右门同零件同规格：规格表按左门登记（BOM-LF-），右门靠命名归一。"""
    return (material_no or "").replace("BOM-RF-", "BOM-LF-")


def _sample_points(code: str, lo: date, hi: date) -> list[dict[str, Any]]:
    try:
        return jac_db.query(
            "SELECT material_no, metric_code, batch_no, sample_seq, measured_at, "
            "       sample_value "
            "FROM mes_supplier_process_sample "
            "WHERE supplier_code=%s AND DATE(measured_at) BETWEEN %s AND %s "
            "ORDER BY measured_at, sample_seq",
            (code, lo, hi), limit=20000,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取过程测量点失败 %s: %s", code, exc)
        return []


def _iqc_lots(code: str, lo: date, hi: date) -> list[dict[str, Any]]:
    """按批次聚合：``p = 不合格数 / 批量``。

    同一批次有多条检验项记录，``judge_result`` 任一为不合格则整批不合格，
    不良数取各检验项之和（一次交检发现的不良件）。
    """
    try:
        return jac_db.query(
            "SELECT batch_no, material_no, MAX(inspect_date) AS inspect_date, "
            "       MAX(lot_size) AS lot_size, SUM(defect_qty) AS defects, "
            "       MIN(judge_result) AS judge_result "
            "FROM mes_iqc_inspection "
            "WHERE supplier_code=%s AND inspect_date BETWEEN %s AND %s "
            "GROUP BY batch_no, material_no ORDER BY batch_no",
            (code, lo, hi), limit=5000,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 IQC 批次失败 %s: %s", code, exc)
        return []


def _day(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _stamp(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    d = _day(value)
    return d.isoformat() if d else None


def _group(points: Iterable[dict[str, Any]], *keys: str) -> dict[tuple, list]:
    out: dict[tuple, list] = {}
    for p in points:
        key = tuple((p.get(k) or "") for k in keys)
        out.setdefault(key, []).append(p)
    return out


# ── 单个供应商 ──────────────────────────────────────────────
def build_supplier(code: str, snap: date,
                   *, baseline_weeks: int = BASELINE_WEEKS,
                   eval_days: int = EVAL_DAYS) -> list[dict[str, Any]]:
    """算某供应商在 ``snap`` 这一期的全部控制图（不落库）。

    返回每册一项：``{materialNo, metricCode, chartType, limits, evaluation}``。
    基线期 = 判异期之前的 ``baseline_weeks`` 周；判异期 = ``snap`` 前 ``eval_days`` 天。
    """
    base_hi = snap - timedelta(days=eval_days)
    base_lo = base_hi - timedelta(days=baseline_weeks * 7 - 1)
    eval_lo = base_hi + timedelta(days=1)
    specs = _spec_map()
    books: list[dict[str, Any]] = []

    # ① 过程参数：计量型，逐 (物料, 指标) 成册
    #    规格表若声明了 chart_type（如 xbar_r）就按子组聚合，否则单值 I-MR。
    points = _sample_points(code, base_lo, snap)
    for (material, metric), rows in _group(points, "material_no", "metric_code").items():
        if not material or not metric:
            continue
        spec = specs.get((_lf(material), metric)) or {}
        chart = spec.get("chart") or "imr"
        rows.sort(key=lambda r: (str(r.get("measured_at")), int(r.get("sample_seq") or 0)))

        def _series(rows: Sequence[dict[str, Any]]) -> list[Any]:
            if chart != "xbar_r":
                return [r.get("sample_value") for r in rows]
            subs: list[list[float]] = []
            for r in rows:
                v = as_float(r.get("sample_value"))
                if v is None:
                    continue
                seq = int(r.get("sample_seq") or 0)
                if seq <= 1 or not subs:      # sample_seq=1 开新子组
                    subs.append([v])
                else:
                    subs[-1].append(v)
            return subs

        base = [r for r in rows if (_day(r.get("measured_at")) or snap) <= base_hi]
        evals = [r for r in rows if (_day(r.get("measured_at")) or snap) > base_hi]
        if len(base) < MIN_POINTS or not evals:
            continue
        limits = spc.build_limits(chart, _series(base))
        if limits.get("status") != "ok":
            continue
        for p, r in zip(limits["points"], base):
            p["x"] = _stamp(r.get("measured_at"))
        limits.update({
            "lsl": spec.get("lsl"), "usl": spec.get("usl"),
            "target": spec.get("target"),
            "metricName": spec.get("name") or metric,
            "unit": spec.get("unit") or "",
            "materialNo": material,
            "metricCode": metric,
            "baselineStart": base_lo.isoformat(),
            "baselineEnd": base_hi.isoformat(),
            "sampleN": len(base),
            "evidence": [{"x": _stamp(r.get("measured_at")),
                          "value": round_or_none(as_float(r.get("sample_value")), 6)}
                         for r in evals],
        })
        # 判异期只用冻结的基线限值比对（见 apply_limits 的说明）
        judge = spc.apply_limits(limits, _series(evals))
        for p, r in zip(judge["points"], evals):
            p["x"] = _stamp(r.get("measured_at"))
            p["batchNo"] = (r.get("batch_no") or "").strip()
        limits["judgement"] = judge
        limits["evaluation"] = spc.evaluate(judge, min_points=MIN_POINTS)
        books.append(limits)

    # ② 来料批次：计数型 p 图（变样本量），逐物料成册
    lots = _iqc_lots(code, base_lo, snap)
    for (material,), rows in _group(lots, "material_no").items():
        if not material:
            continue
        rows.sort(key=lambda r: str(r.get("batch_no")))
        base = [r for r in rows if (_day(r.get("inspect_date")) or snap) <= base_hi]
        evals = [r for r in rows if (_day(r.get("inspect_date")) or snap) > base_hi]
        if len(base) < MIN_POINTS or not evals:
            continue
        limits = spc.build_limits(
            "p", [(as_float(r.get("lot_size")) or 0, as_float(r.get("defects")) or 0)
                  for r in base]
        )
        if limits.get("status") != "ok":
            continue
        for p, r in zip(limits["points"], base):
            p["x"] = _stamp(r.get("inspect_date"))
            p["batchNo"] = (r.get("batch_no") or "").strip()
        # 不合格率没有天然上规格限；只有规格表显式登记了 iqc_defect_rate 才带 USL，
        # 不给一个拍脑袋的 5% —— 控制限是统计出来的，不是承诺出来的。
        spec = specs.get((_lf(material), "iqc_defect_rate")) or {}
        limits.update({
            "lsl": spec.get("lsl"),
            "usl": spec.get("usl"),
            "target": spec.get("target"),
            "metricName": "批次不合格率",
            "unit": "%",
            "materialNo": material,
            "metricCode": "iqc_defect_rate",
            "baselineStart": base_lo.isoformat(),
            "baselineEnd": base_hi.isoformat(),
            "sampleN": len(base),
            "evidence": [{"x": _stamp(r.get("inspect_date")),
                          "batchNo": (r.get("batch_no") or "").strip(),
                          "value": round_or_none(as_float(r.get("defects")), 6)}
                         for r in evals],
        })
        judge = spc.apply_limits(
            limits,
            [(as_float(r.get("lot_size")) or 0, as_float(r.get("defects")) or 0)
             for r in evals],
        )
        for p, r in zip(judge["points"], evals):
            p["x"] = _stamp(r.get("inspect_date"))
            p["batchNo"] = (r.get("batch_no") or "").strip()
        limits["judgement"] = judge
        limits["evaluation"] = spc.evaluate(judge, min_points=MIN_POINTS)
        books.append(limits)
    return books


# ── 落库 ────────────────────────────────────────────────────
def _violation_id(code: str, material: str, metric: str, rule: str,
                  start: str) -> str:
    import hashlib

    raw = f"{code}|{material}|{metric}|{rule}|{start}"
    return "SV-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _upsert_limit(code: str, book: dict[str, Any], snap: date) -> None:
    row = {
        "supplier_code": code,
        "material_no": book.get("materialNo"),
        "metric_code": book.get("metricCode"),
        "chart_type": book.get("chartType"),
        "lsl": book.get("lsl"),
        "usl": book.get("usl"),
        "target": book.get("target"),
        "cl": book.get("cl"),
        "ucl": book.get("ucl"),
        "lcl": book.get("lcl"),
        "sigma": book.get("sigma"),
        "sigma_method": book.get("sigmaMethod"),
        "subgroup_n": book.get("subgroupSize") or 1,
        "baseline_start": book.get("baselineStart"),
        "baseline_end": book.get("baselineEnd"),
        "sample_n": book.get("sampleN"),
        "is_locked": 1,
        "locked_at": fmt_time(now()),
        "updated_at": fmt_time(now()),
    }
    dao.upsert("jac_supplier_spc_limit", row,
               update_columns=[k for k in row if k not in
                               ("supplier_code", "material_no", "metric_code")])


def _persist_violations(code: str, book: dict[str, Any]) -> int:
    ev = book.get("evaluation") or {}
    points = (book.get("judgement") or {}).get("points") or []
    written = 0
    for v in ev.get("violations") or []:
        idx = v.get("indices") or []
        if not idx:
            continue
        first = points[idx[0]] if idx[0] < len(points) else {}
        occurred = first.get("x") or book.get("baselineEnd")
        vid = _violation_id(code, book.get("materialNo") or "",
                            book.get("metricCode") or "", v.get("rule") or "",
                            str(occurred))
        row = {
            "violation_id": vid,
            "supplier_code": code,
            "material_no": book.get("materialNo") or "",
            "metric_code": book.get("metricCode") or "",
            # batch_no 在表上是 NOT NULL：过程参数点可能没有批次，用空串占位
            "batch_no": first.get("batchNo") or "",
            "chart_type": book.get("chartType"),
            "rule_code": v.get("rule"),
            "rule_name": (v.get("ruleName") or "")[:64],
            "occurred_at": occurred,
            "actual_value": round_or_none(as_float(first.get("value")), 8),
            "cl": round_or_none(as_float(first.get("cl")), 8),
            "ucl": round_or_none(as_float(first.get("ucl")), 8),
            "lcl": round_or_none(as_float(first.get("lcl")), 8),
            "alarm_level": v.get("alarmLevel") or "判异",
            "status": "open",
        }
        try:
            dao.upsert("jac_supplier_spc_violation", row,
                       update_columns=["rule_name", "alarm_level", "actual_value",
                                       "cl", "ucl", "lcl", "batch_no",
                                       "occurred_at"])
            written += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("写入判异失败 %s %s: %s", code, vid, exc)
    return written


def recompute(snap: Any = None, *, supplier_code: str | None = None) -> dict[str, Any]:
    """重算控制限并落判异（幂等：``violation_id`` 去重）。"""
    target = _day(snap) or date.today()
    codes = [supplier_code] if supplier_code else _supplier_codes()
    books = 0
    violations = 0
    failed: list[str] = []
    for code in codes:
        try:
            for book in build_supplier(code, target):
                _upsert_limit(code, book, target)
                books += 1
                violations += _persist_violations(code, book)
        except Exception as exc:  # noqa: BLE001 - 单个供应商失败不拖垮整批
            logger.warning("SPC 重算失败 %s: %s", code, exc)
            failed.append(code)
    return {
        "snapshot": target.isoformat(),
        "suppliers": len(codes),
        "books": books,
        "violations": violations,
        "failed": failed,
        "computedAt": fmt_time(now()),
    }


def _supplier_codes() -> list[str]:
    try:
        rows = jac_db.query("SELECT supplier_code FROM mes_supplier ORDER BY supplier_code",
                            limit=2000)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取供应商清单失败：%s", exc)
        return []
    return [str(r.get("supplier_code") or "").strip() for r in rows
            if str(r.get("supplier_code") or "").strip()]


# ── 查询 ────────────────────────────────────────────────────
def _limits_of(code: str) -> list[dict[str, Any]]:
    return dao.query(
        "SELECT supplier_code, material_no, metric_code, chart_type, lsl, usl, target, "
        "       cl, ucl, lcl, sigma, sigma_method, subgroup_n, baseline_start, "
        "       baseline_end, sample_n, is_locked, locked_at "
        "FROM jac_supplier_spc_limit WHERE supplier_code=%s "
        "ORDER BY material_no, metric_code",
        (code,), limit=500,
    )


def _book_out(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "materialNo": (raw.get("material_no") or "").strip(),
        "metricCode": (raw.get("metric_code") or "").strip(),
        "chartType": (raw.get("chart_type") or "").strip(),
        "chartName": spc.CHARTS.get((raw.get("chart_type") or "").strip(), ""),
        "lsl": round_or_none(as_float(raw.get("lsl")), 6),
        "usl": round_or_none(as_float(raw.get("usl")), 6),
        "target": round_or_none(as_float(raw.get("target")), 6),
        "cl": round_or_none(as_float(raw.get("cl")), 6),
        "ucl": round_or_none(as_float(raw.get("ucl")), 6),
        "lcl": round_or_none(as_float(raw.get("lcl")), 6),
        "sigma": round_or_none(as_float(raw.get("sigma")), 6),
        "sigmaMethod": (raw.get("sigma_method") or "").strip(),
        "subgroupN": int(raw.get("subgroup_n") or 1),
        "baselineStart": str(raw.get("baseline_start") or "")[:10],
        "baselineEnd": str(raw.get("baseline_end") or "")[:10],
        "sampleN": int(raw.get("sample_n") or 0),
        "locked": bool(raw.get("is_locked")),
        "lockedAt": str(raw.get("locked_at") or "")[:19],
    }


def _rule_code(raw: Any) -> str:
    """库内 ``R1`` → 对外 ``SUP-SPC-R1``（``rule_code`` 列只有 8 字符，存不下前缀）。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    return text if text.startswith("SUP-") else f"SUP-SPC-{text}"


def _violation_items(*, code: str, material_no: str | None = None,
                     metric_code: str | None = None) -> list[dict[str, Any]]:
    """判异清单（可按物料/指标收窄到单册），字段对前端稳定。"""
    sql = ("SELECT violation_id, supplier_code, material_no, metric_code, batch_no, "
           "       chart_type, rule_code, rule_name, occurred_at, actual_value, "
           "       cl, ucl, lcl, alarm_level, status "
           "FROM jac_supplier_spc_violation WHERE supplier_code=%s")
    params: list[Any] = [code]
    if material_no:
        sql += " AND material_no=%s"
        params.append(material_no)
    if metric_code:
        sql += " AND metric_code=%s"
        params.append(metric_code)
    sql += " ORDER BY occurred_at DESC"
    try:
        raw_v = dao.query(sql, tuple(params), limit=200)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取判异失败 %s: %s", code, exc)
        raw_v = []
    return [{
        "violationId": (r.get("violation_id") or "").strip(),
        "materialNo": (r.get("material_no") or "").strip(),
        "metricCode": (r.get("metric_code") or "").strip(),
        "batchNo": (r.get("batch_no") or "").strip() or None,
        "chartType": (r.get("chart_type") or "").strip(),
        "ruleCode": _rule_code(r.get("rule_code")),
        "ruleName": (r.get("rule_name") or "").strip(),
        "occurredAt": str(r.get("occurred_at") or "")[:19],
        "actualValue": round_or_none(as_float(r.get("actual_value")), 6),
        "cl": round_or_none(as_float(r.get("cl")), 6),
        "ucl": round_or_none(as_float(r.get("ucl")), 6),
        "lcl": round_or_none(as_float(r.get("lcl")), 6),
        "alarmLevel": (r.get("alarm_level") or "").strip() or "判异",
        "status": (r.get("status") or "").strip() or "open",
    } for r in raw_v]


def _point_out(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "value": round_or_none(as_float(p.get("value")), 6),
        "cl": round_or_none(as_float(p.get("cl")), 6),
        "ucl": round_or_none(as_float(p.get("ucl")), 6),
        "lcl": round_or_none(as_float(p.get("lcl")), 6),
        "n": int(p.get("n") or 0) or None,
    }


def series(code: str, *, material_no: str = "", metric_code: str = "",
           snapshot_date: Any = None) -> dict[str, Any]:
    """``GET /api/v1/supplier/{code}/spc/series``：单册控制图的绘图数据。

    控制限取**已冻结**的那一份（``jac_supplier_spc_limit``），基线点与判异期点
    都只在它上面比对 —— 与 :func:`report` / 判异落库用的是同一套限值，前端画出来
    的图和平台给出的判异不会互相矛盾。
    """
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    material = (material_no or "").strip()
    metric = (metric_code or "").strip()
    if not material or not metric:
        raise bad_param("必须同时指定 material_no 与 metric_code")

    frozen = [
        b for b in _limits_of(key)
        if (b.get("material_no") or "") == material
        and (b.get("metric_code") or "") == metric
    ]
    if not frozen:
        raise not_found(f"供应商 {key} 无 {material} / {metric} 的控制图")
    book = _book_out(frozen[0])

    # 用**冻结那一期的快照**重建，基线窗口才能和落库的 baseline_start/end 严格对齐；
    # 否则基线点会按今天的窗口重算，图上出现"点和限值不是同一回事"。
    anchor = _day(book.get("baselineEnd"))
    snap = (_day(snapshot_date)
            or (anchor + timedelta(days=EVAL_DAYS) if anchor else date.today()))
    built: dict[str, Any] | None = None
    try:
        for item in build_supplier(key, snap):
            if (item.get("materialNo") == material
                    and item.get("metricCode") == metric):
                built = item
                break
    except Exception as exc:  # noqa: BLE001 - 图能画多少画多少
        logger.warning("重建控制图失败 %s/%s/%s: %s", key, material, metric, exc)

    points: list[dict[str, Any]] = []
    for p in ((built or {}).get("points") or []):
        points.append({"x": p.get("x"), "phase": "baseline",
                       "batchNo": p.get("batchNo") or None,
                       **_point_out(p)})

    judge = (built or {}).get("judgement") or {}
    judged_points = judge.get("points") or []
    runs = ((built or {}).get("evaluation") or {}).get("violations") or []
    flags: dict[int, list[str]] = {}
    for run in runs:
        for i in run.get("indices") or []:
            if 0 <= int(i) < len(judged_points):
                flags.setdefault(int(i), []).append(run.get("ruleCode") or "")
    for i, p in enumerate(judged_points):
        points.append({"x": p.get("x"), "phase": "judge",
                       "batchNo": p.get("batchNo") or None,
                       "ruleCodes": flags.get(i, []),
                       **_point_out(p)})

    run_out = [{
        "ruleCode": r.get("ruleCode") or "",
        "ruleName": r.get("ruleName") or "",
        "alarmLevel": r.get("alarmLevel") or "判异",
        "count": int(r.get("count") or 0),
        "indices": list(r.get("indices") or []),
        "from": (judged_points[r["indices"][0]].get("x")
                 if r.get("indices") else None),
        "to": (judged_points[r["indices"][-1]].get("x")
               if r.get("indices") else None),
    } for r in runs]

    items = _violation_items(code=key, material_no=material, metric_code=metric)
    return {
        "code": key,
        "materialNo": material,
        "metricCode": metric,
        "book": book,
        "points": points,
        "runs": run_out,
        "violations": items,
        "stats": {
            "points": len(points),
            "baseline": sum(1 for p in points if p["phase"] == "baseline"),
            "judge": len(judged_points),
            "runs": len(run_out),
            "violations": len(items),
            "red": sum(1 for x in items if x["alarmLevel"] == _RED),
        },
        "note": "" if points else "该控制图当前窗口内没有可绘制的数据点",
        "generatedAt": fmt_time(now()),
    }


def report(code: str, snap: Any = None) -> dict[str, Any]:
    """``GET /api/v1/supplier/{code}/spc``：控制限 + 判异清单 + 设备台账式摘要。"""
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    limits = _limits_of(key)
    if not limits:
        # 没算过就地算一次，避免前端拿到空图（首启或新供应商）
        recompute(snap, supplier_code=key)
        limits = _limits_of(key)
    if not limits:
        raise not_found(f"供应商 {key} 暂无 SPC 控制图（数据不足或无过程测量点）")

    books = [_book_out(x) for x in limits]
    items = _violation_items(code=key)

    return {
        "code": key,
        "books": books,
        "violations": items,
        "stats": {
            "books": len(books),
            "locked": sum(1 for b in books if b["locked"]),
            "violations": len(items),
            "red": sum(1 for x in items if x["alarmLevel"] == _RED),
            "open": sum(1 for x in items if x["status"] == "open"),
            "charts": sorted({b["chartType"] for b in books}),
        },
        "generatedAt": fmt_time(now()),
    }


def violations(*, alarm_level: str | None = None, status: str | None = None,
               supplier_code: str | None = None, limit: int = 200) -> dict[str, Any]:
    """判异清单（供预警扫描与前端列表用）。"""
    where: list[str] = []
    params: list[Any] = []
    if alarm_level:
        where.append("alarm_level=%s")
        params.append(alarm_level.strip())
    if status:
        where.append("status=%s")
        params.append(status.strip())
    if supplier_code:
        where.append("supplier_code=%s")
        params.append(supplier_code.strip())
    sql = ("SELECT violation_id, supplier_code, material_no, metric_code, batch_no, "
           "       chart_type, rule_code, rule_name, occurred_at, actual_value, "
           "       alarm_level, status "
           "FROM jac_supplier_spc_violation")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY occurred_at DESC"
    try:
        rows = dao.query(sql, params or None, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取判异清单失败：%s", exc)
        return {"items": [], "total": 0, "generatedAt": fmt_time(now())}
    items = [{
        "violationId": (r.get("violation_id") or "").strip(),
        "code": (r.get("supplier_code") or "").strip(),
        "materialNo": (r.get("material_no") or "").strip(),
        "metricCode": (r.get("metric_code") or "").strip(),
        "batchNo": (r.get("batch_no") or "").strip() or None,
        "chartType": (r.get("chart_type") or "").strip(),
        "ruleCode": _rule_code(r.get("rule_code")),
        "ruleName": (r.get("rule_name") or "").strip(),
        "occurredAt": str(r.get("occurred_at") or "")[:19],
        "actualValue": round_or_none(as_float(r.get("actual_value")), 6),
        "alarmLevel": (r.get("alarm_level") or "").strip(),
        "status": (r.get("status") or "").strip(),
    } for r in rows]
    return {"items": items, "total": len(items), "generatedAt": fmt_time(now())}
