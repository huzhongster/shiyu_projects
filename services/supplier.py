# -*- coding: utf-8 -*-
"""services.supplier —— 供应商画像（``/supplier/profile`` 的 ``data``）。

## 数据源

``mes_supplier_profile`` 是**周快照**表：3 个 ``snapshot_date``
（2026-10-26 / 11-02 / 11-09）× 14 家 = 42 行。前端用「日期下拉 + 表格」
的形态展现，所以接口按 ``{dates[], snapshots{date: [...]}}`` 组织 —— 每个
date 必须都有快照，且各期行数一致（``tools/contract_check.py`` 的
``check_suppliers`` 明确断言），否则前端切日期会跳变。

``mes_supplier`` 只用来补 ``supply_cat / location / certification`` 这类
静态属性（快照表里没有）。

## 脏数据

生成脚本在字符串字段里留了**随机前导/尾随空格**（``' 中'``、``'上海表面处理
（模拟 ）'``），所有字符串一律 ``.strip()``；``quality_score`` / ``rpn_avg``
是 ``Decimal``，必须转 ``float`` 才能进 JSON。
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Sequence

from core.api_errors import bad_param, not_found
from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, fmt_time, nn, now, round_or_none
from skills._shared import jac_db

__all__ = [
    "profile",
    "detail",
    "trend",
    "risk_distribution",
    "alerts",
    "list_suppliers",
    "owner_of",
    "exposure",
    "dispatch",
]

RISK_ORDER = {"高": 0, "中": 1, "低": 2}
#: 风险推送表最多几行（高风险排最前，不足用中风险补足）
ALERT_LIMIT = 8

_PROFILE_SQL = (
    "SELECT supplier_code, supplier_name, level_code, abnormal_freq, spc_rel_count, "
    "       vin_count, unplanned_stop_min, rpn_avg, quality_score, risk_level, snapshot_date "
    "FROM mes_supplier_profile ORDER BY snapshot_date, quality_score"
)


def _text(value: Any) -> str:
    """去空格 + 去 ``\\N``；空值给空串（前端 everywhere 直接用）。"""
    return (nn(value) or "").strip()


def _row(raw: dict[str, Any]) -> dict[str, Any]:
    """快照行 → 前端字段名（``quality_score→score`` 等 7 处改名）。"""
    return {
        "code": _text(raw.get("supplier_code")),
        "name": _text(raw.get("supplier_name")),
        "level": _text(raw.get("level_code")),
        "abnormal": int(raw.get("abnormal_freq") or 0),
        "spc": int(raw.get("spc_rel_count") or 0),
        "vin": int(raw.get("vin_count") or 0),
        "stop": int(raw.get("unplanned_stop_min") or 0),
        "rpn": round_or_none(as_float(raw.get("rpn_avg")), 2),
        "score": round_or_none(as_float(raw.get("quality_score")), 1),
        "risk": _text(raw.get("risk_level")) or "低",
    }


def _static_meta() -> dict[str, dict[str, Any]]:
    try:
        rows = jac_db.query(
            "SELECT supplier_code, supply_cat, location, certification, access_status "
            "FROM mes_supplier",
            limit=100,
        )
    except Exception:  # pragma: no cover - 静态表缺失不该拖垮画像页
        return {}
    return {
        _text(r.get("supplier_code")): {
            "cat": _text(r.get("supply_cat")),
            "location": _text(r.get("location")),
            "cert": _text(r.get("certification")),
            "access": _text(r.get("access_status")),
        }
        for r in rows
    }


@ttl_cache(300, name="services.supplier.raw")
def _snapshots() -> dict[str, list[dict[str, Any]]]:
    """``{date: [row(14)]}``，按日期升序。快照表不大（42 行），全量读。"""
    out: dict[str, list[dict[str, Any]]] = {}
    for raw in jac_db.query(_PROFILE_SQL, limit=200):
        date = fmt_time(raw.get("snapshot_date"))
        if not date:
            continue
        out.setdefault(date[:10], []).append(_row(raw))
    return dict(sorted(out.items()))


def _alerts(snapshots: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """风险推送：最新一期按 ``高 → 中 → 低`` 排序取前 8 条，附上一期分数变化。"""
    if not snapshots:
        return []
    dates = list(snapshots)
    latest, prev = dates[-1], (dates[-2] if len(dates) > 1 else None)
    before = {x["code"]: x["score"] for x in snapshots[prev]} if prev else {}

    rows = sorted(
        snapshots[latest],
        key=lambda x: (RISK_ORDER.get(x["risk"], 9), x["score"] if x["score"] is not None else 100),
    )
    out = []
    for item in rows[:ALERT_LIMIT]:
        was = before.get(item["code"])
        delta = None if was is None or item["score"] is None else round(item["score"] - was, 1)
        out.append({**item, "date": latest, "prevScore": was, "delta": delta})
    return out


def profile(
    *,
    start: str | None = None,
    end: str | None = None,
    level: str | None = None,
    risk: str | None = None,
) -> dict[str, Any]:
    """供应商画像首屏（``GET /api/v1/supplier/profile``）。

    Args:
        start / end: 只保留该区间内的快照日期（``YYYY-MM-DD``，含端点）。
        level: 供应商层级（``T1/T2/T3``），过滤所有快照的行。
        risk: 风险等级（``高/中/低``），过滤所有快照的行。

    过滤后若某个日期一行不剩，该日期会被整体丢弃 —— 保证
    ``dates`` 与 ``snapshots`` 一一对应，不会出现空白下拉项。
    """
    snapshots = _snapshots()
    levels = sorted({r["level"] for rows in snapshots.values() for r in rows if r["level"]})
    want_level = _text(level).upper() or None
    want_risk = _text(risk) or None
    if want_level and want_level not in levels:
        raise bad_param(f"未知供应商层级 {want_level}", detail={"known": levels})
    if want_risk and want_risk not in RISK_ORDER:
        raise bad_param(f"未知风险等级 {want_risk}", detail={"known": list(RISK_ORDER)})

    lo = _text(start)[:10] or None
    hi = _text(end)[:10] or None
    filtered: dict[str, list[dict[str, Any]]] = {}
    for date, rows in snapshots.items():
        if lo and date < lo:
            continue
        if hi and date > hi:
            continue
        kept = [
            {**r}
            for r in rows
            if (want_level is None or r["level"] == want_level)
            and (want_risk is None or r["risk"] == want_risk)
        ]
        if kept:
            filtered[date] = kept
    if not filtered:
        raise not_found("筛选条件下没有供应商快照", hint="放宽日期区间或去掉层级/风险过滤")

    meta = _static_meta()
    for rows in filtered.values():
        for item in rows:
            extra = meta.get(item["code"]) or {}
            item.setdefault("cat", extra.get("cat") or "")
            item.setdefault("location", extra.get("location") or "")
            item.setdefault("cert", extra.get("cert") or "")

    dates = list(filtered)
    latest_rows = filtered[dates[-1]]
    scores = [r["score"] for rows in filtered.values() for r in rows if r["score"] is not None]
    return {
        "dates": dates,
        "snapshots": filtered,
        "latest": dates[-1],
        "alerts": _alerts(filtered),
        "levels": levels,
        "distribution": {
            date: {k: sum(1 for r in rows if r["risk"] == k) for k in ("高", "中", "低")}
            for date, rows in filtered.items()
        },
        "stats": {
            "suppliers": len(latest_rows),
            "dates": len(dates),
            "high": sum(1 for r in latest_rows if r["risk"] == "高"),
            "mid": sum(1 for r in latest_rows if r["risk"] == "中"),
            "low": sum(1 for r in latest_rows if r["risk"] == "低"),
            "avgScore": round(sum(scores) / len(scores), 1) if scores else None,
        },
        "generatedAt": fmt_time(now()),
    }


def _all_codes() -> list[str]:
    return sorted({r["code"] for rows in _snapshots().values() for r in rows if r["code"]})


def trend(code: str) -> dict[str, Any]:
    """单供应商 3 期趋势（``GET /api/v1/supplier/{code}/trend``）。"""
    code_value = _text(code)
    snapshots = _snapshots()
    series = []
    for date, rows in snapshots.items():
        hit = next((r for r in rows if r["code"] == code_value), None)
        if hit:
            series.append({"date": date, **hit})
    if not series:
        raise not_found(f"供应商 {code_value} 不存在", detail={"known": _all_codes()[:20]})
    return {
        "code": code_value,
        "name": series[-1]["name"],
        "dateKey": "date",
        "points": series,
        "score": [x["score"] for x in series],
        "abnormal": [x["abnormal"] for x in series],
        "stats": {
            "dates": len(series),
            "delta": (
                round(series[-1]["score"] - series[0]["score"], 1)
                if series[-1]["score"] is not None and series[0]["score"] is not None
                else None
            ),
        },
        "generatedAt": fmt_time(now()),
    }


def detail(code: str) -> dict[str, Any]:
    """单供应商最新画像（``GET /api/v1/supplier/{code}``）。"""
    code_value = _text(code)
    snapshots = _snapshots()
    if not snapshots:
        raise not_found("供应商快照为空")
    latest = list(snapshots)[-1]
    hit = next((r for r in snapshots[latest] if r["code"] == code_value), None)
    if hit is None:
        raise not_found(f"供应商 {code_value} 不存在", detail={"known": _all_codes()[:20]})
    meta = _static_meta().get(code_value) or {}
    return {
        **hit,
        "date": latest,
        "cat": meta.get("cat") or "",
        "location": meta.get("location") or "",
        "cert": meta.get("cert") or "",
        "access": meta.get("access") or "",
        "history": [
            {"date": date, "score": next((r["score"] for r in rows if r["code"] == code_value), None)}
            for date, rows in snapshots.items()
        ],
        "generatedAt": fmt_time(now()),
    }


def risk_distribution(
    *,
    snapshot_date: str | None = None,
    group_by: str = "risk",
) -> dict[str, Any]:
    """风险分布（``GET /api/v1/supplier/risk/distribution``）。

    Args:
        snapshot_date: 指定快照日，缺省取最新一天。
        group_by: ``risk``（高/中/低）或 ``level``（T1/T2/T3）；``category``
            在画像表里没有对应列，按 ``risk`` 处理并在 ``groupBy`` 里如实回显。

    Returns:
        ``distribution`` 为按日期的风险计数（前端趋势用），``groups`` 为指定
        快照日按 ``group_by`` 的交叉计数。
    """
    snapshots = _snapshots()
    dates = list(snapshots)
    want = (nn(snapshot_date) or "").strip() or (dates[-1] if dates else None)
    mode = (nn(group_by) or "risk").strip().lower()
    if mode not in ("risk", "level"):
        mode = "risk"
    field = "risk" if mode == "risk" else "level"
    rows = snapshots.get(want) or []

    groups: dict[str, dict[str, int]] = {}
    for row in rows:
        key = str(row.get(field) or "—")
        bucket = groups.setdefault(key, {"total": 0, "高": 0, "中": 0, "低": 0})
        bucket["total"] += 1
        risk = str(row.get("risk") or "")
        if risk in bucket:
            bucket[risk] += 1

    order = ("高", "中", "低") if field == "risk" else ("T1", "T2", "T3")
    return {
        "dates": dates,
        "snapshotDate": want,
        "groupBy": mode,
        "groups": {k: groups[k] for k in [*order, *sorted(set(groups) - set(order))] if k in groups},
        "distribution": {
            day: {k: sum(1 for r in day_rows if r["risk"] == k) for k in ("高", "中", "低")}
            for day, day_rows in snapshots.items()
        },
        "levels": ["高", "中", "低"],
        "generatedAt": fmt_time(now()),
    }


def alerts() -> dict[str, Any]:
    """风险推送（``GET /api/v1/supplier/alerts``）。

    两层结构：**算出来的**建议推送清单（``_alerts`` 投影）+ **已落库的**推送记录
    （``jac_supplier_alert``，由巡检 ``_push_supplier`` 写）。同一条 ``alertId``
    如果已经推送过，就把规则码 / 阈值 / 状态 / 工单号补进来 —— 前端一屏就能看到
    "为什么推、推给谁、处理到哪一步"，不用再点进去查。
    """
    snapshots = _snapshots()
    rows = _alerts(snapshots)
    pushed = _pushed_map([f"{item['date']}-{item['code']}" for item in rows])
    for item in rows:
        alert_id = f"{item['date']}-{item['code']}"
        item["alertId"] = alert_id
        record = pushed.get(alert_id) or {}
        status = (record.get("status") or "").strip()
        item.update({
            "dispatched": bool((record.get("action_rw") or "").strip())
            or status in ("dispatched", "closed"),
            "pushed": bool(record),
            "status": status or "pending",
            "alarmLevel": (record.get("alarm_level") or "").strip() or None,
            "ruleCode": (record.get("rule_code") or "").strip() or None,
            "ruleName": (record.get("rule_name") or "").strip() or None,
            "dimCode": (record.get("dim_code") or "").strip() or None,
            "metricKey": (record.get("metric_key") or "").strip() or None,
            "metricValue": round_or_none(as_float(record.get("metric_value")), 4),
            "threshold": round_or_none(as_float(record.get("threshold_value")), 4),
            "scoreDelta": round_or_none(as_float(record.get("score_delta")), 2),
            "targetDept": (record.get("target_dept") or "").strip() or None,
            "targetPerson": (record.get("target_person") or "").strip() or None,
            "rwNo": (record.get("action_rw") or "").strip() or None,
            "pushedAt": fmt_time(record.get("pushed_at")),
            "closedAt": fmt_time(record.get("closed_at")),
            "reason": _content_first_line(record.get("content")),
        })
    return {
        "items": rows,
        "total": len(rows),
        "pushedTotal": sum(1 for x in rows if x["pushed"]),
        "date": list(snapshots)[-1] if snapshots else None,
        "generatedAt": fmt_time(now()),
    }


def _content_first_line(content: Any) -> str | None:
    """推送正文的第一行（摘要），没有记录时给 ``None``。"""
    text = (nn(content) or "").strip()
    return text.split("\n", 1)[0][:200] if text else None


def owner_of(code: str) -> str:
    """供应商的责任人（主数据里的 SQE，缺失退到采购员）。

    预警必须落到人，否则"同步推送整改任务至责任方"无从谈起 —— ``dispatch``
    也是同样的取值顺序，两处保持一致才不会出现推送写 SQE、派单写"待指定"。
    """
    target = _text(code)
    if not target:
        return "待指定"
    master = next(
        (r for r in _master_rows() if _text(r.get("supplier_code")) == target), {}
    )
    return _text(master.get("sqe")) or _text(master.get("buyer")) or "待指定"


def _pushed_map(alert_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """按 ``alert_id`` 批量取已落库的推送记录（缺表/缺行一律当未推送）。"""
    from dao import base as dao_base

    keys = [k for k in alert_ids if k]
    if not keys:
        return {}
    marks = ", ".join(["%s"] * len(keys))
    sql = (
        "SELECT alert_id, level, alarm_level, rule_code, rule_name, dim_code, "
        "       metric_key, metric_value, threshold_value, score_delta, status, "
        "       target_dept, target_person, action_rw, content, pushed_at, closed_at "
        f"FROM jac_supplier_alert WHERE alert_id IN ({marks})"
    )
    try:
        rows = dao_base.query(sql, keys, limit=len(keys))
    except Exception:  # noqa: BLE001 - 推送表未建时不阻塞列表
        return {}
    return {(r.get("alert_id") or "").strip(): r for r in rows}



# ══════════════════════════════════════════════════════════════════════
# 供应商 2.0：主数据清单 / 来料暴露量 / 预警派单
# ══════════════════════════════════════════════════════════════════════
_LIST_COLS = (
    "supplier_code, supplier_name, short_name, level_code, parent_supplier_code, "
    "supply_cat, material_scope, is_critical, location, region, certification, "
    "cert_expiry, access_status, access_level, audit_score, last_audit_date, "
    "cooperation_years, coop_status, buyer, sqe"
)


def _master_rows() -> list[dict[str, Any]]:
    try:
        return jac_db.query(f"SELECT {_LIST_COLS} FROM mes_supplier ORDER BY supplier_code",
                            limit=2000)
    except Exception:  # noqa: BLE001
        return []


def list_suppliers(
    *,
    level: str | None = None,
    category: str | None = None,
    access_status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """供应商主数据清单 + 最新算分概要（``GET /api/v1/supplier/list``）。"""
    from services import supplier_score as score_service  # 局部导入：避免循环依赖

    rows = _master_rows()
    if not rows:
        return [], 0
    try:
        stats = {r["code"]: r for r in score_service.scorecards()["rows"]}
    except Exception:  # noqa: BLE001
        stats = {}

    levels = {v.strip() for v in (level or "").split(",") if v.strip()}
    out: list[dict[str, Any]] = []
    for r in rows:
        code = _text(r.get("supplier_code"))
        card = stats.get(code) or {}
        item = {
            "code": code,
            "name": _text(r.get("supplier_name")),
            "shortName": _text(r.get("short_name")),
            "level": _text(r.get("level_code")),
            "parent": _text(r.get("parent_supplier_code")),
            "category": _text(r.get("supply_cat")),
            "scope": _text(r.get("material_scope")),
            "critical": bool(r.get("is_critical")),
            "location": _text(r.get("location")),
            "region": _text(r.get("region")),
            "cert": _text(r.get("certification")),
            "certExpiry": str(r.get("cert_expiry") or "")[:10] or None,
            "accessStatus": _text(r.get("access_status")),
            "accessLevel": _text(r.get("access_level")),
            "coopStatus": _text(r.get("coop_status")),
            "buyer": _text(r.get("buyer")),
            "sqe": _text(r.get("sqe")),
            "auditScore": round_or_none(as_float(r.get("audit_score")), 1),
            "lastAudit": str(r.get("last_audit_date") or "")[:10] or None,
            "years": round_or_none(as_float(r.get("cooperation_years")), 1),
            "score": card.get("score"),
            "grade": card.get("grade") or "",
            "gradeLabel": card.get("gradeLabel") or "",
            "risk": card.get("risk") or "低",
            "riskScore": card.get("riskScore"),
            "veto": bool(card.get("veto")),
            "vetoReason": card.get("vetoReason") or "",
        }
        if levels and item["level"] not in levels:
            continue
        if category and category not in item["category"]:
            continue
        if access_status and access_status != item["accessStatus"]:
            continue
        if keyword:
            kw = keyword.strip()
            if kw and kw not in item["code"] and kw not in item["name"]:
                continue
        out.append(item)

    out.sort(key=lambda x: (x["risk"] != "高", -(x["score"] or 0)))
    total = len(out)
    start = (max(1, page) - 1) * max(1, page_size)
    return out[start: start + page_size], total


#: 涂装参数记录是唯一做到 VIN 级追溯的环节（``batch_no`` ↔ ``vin``），
#: 其余物料只能追溯到批次级——接口如实回显 ``vinAvailable``。
_VIN_BY_LOT_SQL = (
    "SELECT batch_no, COUNT(DISTINCT vin) AS vins, "
    "       COUNT(DISTINCT CASE WHEN measure_value IS NOT NULL THEN vin END) AS ok_vins "
    "FROM mes_paint_param_result GROUP BY batch_no"
)


def exposure(
    *,
    supplier_code: str | None = None,
    material_no: str | None = None,
    material_lot: str | None = None,
    start: str | None = None,
    end: str | None = None,
    days: int = 30,
) -> dict[str, Any]:
    """来料暴露量（``GET /api/v1/supplier/exposure``）。

    以 IQC 批次为主键算「在库量 / 已判定量 / 缺陷数」，再对能关联上涂装参数
    批次的物料补出「受影响 VIN 数」。关联不上的批次明确标 ``vinAvailable=false``，
    不用 0 冒充（0 会被读成"没有 VIN 受影响"）。
    """
    dates = [str(d) for d in (_snapshots() or {})]
    hi = (nn(end) or "").strip() or (dates[-1] if dates else str(now())[:10])
    lo = (nn(start) or "").strip() or (
        (date.fromisoformat(hi) - timedelta(days=max(1, days) - 1)).isoformat()
    )
    sql = (
        "SELECT batch_no, supplier_code, supplier_name, material_no, material_name, "
        "       MAX(lot_size) AS lot_size, SUM(sample_size) AS sample_size, "
        "       SUM(defect_qty) AS defect_qty, MAX(inspect_date) AS inspect_date, "
        "       MIN(judge_result) AS judge_result, MAX(defect_level) AS defect_level, "
        "       COUNT(*) AS rows_n "
        "FROM mes_iqc_inspection WHERE inspect_date BETWEEN %s AND %s"
    )
    params: list[Any] = [lo, hi]
    if supplier_code:
        sql += " AND supplier_code=%s"
        params.append(supplier_code.strip())
    if material_no:
        sql += " AND material_no=%s"
        params.append(material_no.strip())
    if material_lot:
        sql += " AND batch_no=%s"
        params.append(material_lot.strip())
    sql += " GROUP BY batch_no, supplier_code, supplier_name, material_no, material_name"
    try:
        lots = jac_db.query(sql, params, limit=5000)
    except Exception as exc:  # noqa: BLE001
        raise not_found(f"来料暴露量查询失败：{exc}")

    try:
        vin_map = {r["batch_no"]: r for r in jac_db.query(_VIN_BY_LOT_SQL, limit=2000)}
    except Exception:  # noqa: BLE001
        vin_map = {}

    rows: list[dict[str, Any]] = []
    tot_lot = tot_qty = tot_defect = tot_vin = 0
    for r in lots:
        lot = _text(r.get("batch_no"))
        # 涂装批次是 LOT-XX-YYMM-x，与 IQC 的 <供应商>-MMDD 不同号，只在显式
        # 指定 material_lot 时尝试匹配（例如 S1 故事的 LOT-2610-B）
        vin = vin_map.get(lot)
        qty = int(r.get("lot_size") or 0)
        defect = int(r.get("defect_qty") or 0)
        tot_lot += 1
        tot_qty += qty
        tot_defect += defect
        if vin:
            tot_vin += int(vin.get("vins") or 0)
        rows.append({
            "lot": lot,
            "supplier": _text(r.get("supplier_code")),
            "supplierName": _text(r.get("supplier_name")),
            "material": _text(r.get("material_no")),
            "materialName": _text(r.get("material_name")),
            "lotSize": qty,
            "sampleSize": int(r.get("sample_size") or 0),
            "defectQty": defect,
            # 与算分口径一致：批次级缺陷率 = 不良件数 / 来料件数
            "defectRate": round(defect / (qty or 1) * 100, 4),
            "judge": _text(r.get("judge_result")),
            "defectLevel": _text(r.get("defect_level")),
            "date": str(r.get("inspect_date") or "")[:10],
            "vinAvailable": vin is not None,
            "affectedVins": int(vin.get("vins") or 0) if vin else None,
        })
    rows.sort(key=lambda x: (x["judge"] != "不合格", x["date"]), reverse=False)
    return {
        "start": lo,
        "end": hi,
        "rows": rows,
        "totals": {
            "lots": tot_lot,
            "lotQty": tot_qty,
            "defectQty": tot_defect,
            "affectedVins": tot_vin,
            "traceableVins": sum(1 for x in rows if x["vinAvailable"]),
        },
        "generatedAt": fmt_time(now()),
    }


def _alert_parts(alert_id: str) -> tuple[str, str]:
    """``{snapshot_date}-{code}`` → (date, code)。

    同时容忍 ``SAL-20261109-NBJG`` 这类业务键与「只给供应商编码」的写法：
    先按已知编码后缀匹配（编码本身带连字符，不能简单 split）。
    """
    raw = (alert_id or "").strip()
    if not raw:
        raise bad_param("alert_id 不能为空")
    hit = next((c for c in _all_codes() if raw == c or raw.endswith("-" + c)), None)
    if hit:
        prefix = raw[: len(raw) - len(hit)].rstrip("-")
        return prefix, hit
    if len(raw) >= 12 and raw[4] == "-" and raw[7] == "-":
        return raw[:10], raw[11:]
    return "", raw


def dispatch(
    alert_id: str,
    *,
    target_dept: str | None = None,
    target_person: str | None = None,
    create_ticket: bool = False,
    operator: str | None = None,
) -> dict[str, Any]:
    """预警推送 / 派单（``POST /api/v1/supplier/alerts/{alert_id}/dispatch``）。

    一次流程做三件事：登记推送记录（``jac_supplier_alert`` 幂等 upsert）、
    可选地建协同整改工单（``jac_rectify_ticket``，``owner_type=供应商``）、
    把工单号回填到 ``action_rw``。

    ``target_dept`` / ``target_person`` 缺省取供应商主数据里的 SQE 与
    「质量部」——预警必须落到人，否则「同步推送整改任务至责任方」无从谈起。
    """
    from dao import base as dao_base
    from services import rectify as rectify_service

    date_part, code = _alert_parts(alert_id)
    if not code:
        raise bad_param("alert_id 无法解析出供应商编码", detail={"alertId": alert_id})

    card = {}
    try:
        from services import supplier_score as score_service
        card = score_service.scorecard(code, date_part or None)
    except Exception:  # noqa: BLE001 - 算分卡缺失不阻塞派单
        card = {}

    meta = _static_meta().get(code) or {}
    master = next((r for r in _master_rows() if _text(r.get("supplier_code")) == code), {})
    dept = (nn(target_dept) or "").strip() or "质量部"
    person = (nn(target_person) or "").strip() or _text(master.get("sqe")) or "待指定"
    risk = card.get("risk") or "中"
    title = f"供应商 {code} 质量风险预警（{risk}风险）"
    reason = card.get("vetoReason") or ""
    content = (
        f"供应商 {_text(master.get('supplier_name')) or code} 在快照 "
        f"{card.get('snapshotDate') or date_part or '最新'} 评分 {card.get('score')}"
        f"（{card.get('grade', '')} {card.get('gradeLabel', '')}），"
        f"风险等级 {risk}，风险分 {card.get('riskScore')}。"
        + (f"触发原因：{reason}。" if reason else "")
        + f"请 {dept} 组织原因分析并回复整改计划。"
    )

    payload = {
        "alert_id": f"{date_part or card.get('snapshotDate') or str(now())[:10]}-{code}",
        "target_dept": dept,
        "target_person": person,
        "supplier_code": code,
        "supplier_name": _text(master.get("supplier_name")) or _text(meta.get("name")) or code,
        "title": title,
        "content": content[:2048],
        "level": risk,
        "snapshot_date": card.get("snapshotDate") or date_part or None,
        "grade": card.get("grade") or None,
        "risk_score": card.get("riskScore"),
        "alarm_level": "红灯" if risk == "高" else ("判异" if risk == "中" else "预警"),
        "status": "dispatched",
    }

    rw_no: str | None = None
    if create_ticket:
        # 幂等：同一条预警重复派单不再新建工单，否则 8D 工单会被刷爆，
        # 也会把该供应商的 rw_close_rate 拉低（未闭环单变多）。
        try:
            prev = dao_base.query_one(
                "SELECT action_rw FROM jac_supplier_alert WHERE alert_id=%s",
                (payload["alert_id"],),
            ) or {}
        except Exception:  # noqa: BLE001
            prev = {}
        existing = _text(prev.get("action_rw"))
        if existing:
            rw_no = existing
            payload["action_rw"] = rw_no
        else:
            ticket = rectify_service.create(
                source="供应商",
                problem_desc=f"[供应商预警] {title} {reason}".strip()[:1000],
                resp_dept=dept,
                resp_person=person,
                plan_finish=None,
                link_type="supplier_alert",
                link_ref=payload["alert_id"],
                operator=operator,
                supplier_code=code,
                owner_type="供应商",
                d8_stage="D1",
            )
            rw_no = ticket.get("rw") or ticket.get("rw_no") or ticket.get("rwNo")
            payload["action_rw"] = rw_no

    try:
        dao_base.upsert("jac_supplier_alert", payload, update_columns=list(payload))
    except Exception as exc:  # noqa: BLE001
        raise bad_param(f"推送记录写入失败：{exc}")

    try:
        from services.evidence import auto_submit
        auto_submit("supplier", payload["alert_id"],
                    summary=f"供应商 {code} 风险预警（{risk}）")
        if rw_no:
            auto_submit("rectify", rw_no, summary=f"供应商 {code} 预警派单整改 {rw_no}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("供应商派单自动上链失败（不影响业务）：%s", exc)

    return {
        "alertId": payload["alert_id"],
        "supplier": code,
        "supplierName": payload["supplier_name"],
        "risk": risk,
        "targetDept": dept,
        "targetPerson": person,
        "rwNo": rw_no,
        "dispatched": True,
        "title": title,
        "content": content,
        "generatedAt": fmt_time(now()),
    }
