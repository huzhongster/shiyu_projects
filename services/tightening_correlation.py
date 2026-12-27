# -*- coding: utf-8 -*-
"""services.tightening_correlation —— TS-05 异常 ↔ 根因条目关联。

* 根因条目来自 `conf/tightening_rootcause_cases.json`（只含不依赖 BOM 的条目）；
* 关联 ID `CORR-TS-...` 存在 `jac_tightening_correlation`，唯一键 (anomaly, case)；
* 自动建议只生成 suggested，人工确认才 confirmed；支持排除。
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from core.api_errors import bad_param, not_found
from dao import base as dao_base
from routes.api_v1.envelope import fmt_time, now
from services import tightening_alerts as alerts_service

logger = logging.getLogger("jac_s800.tightening_correlation")

ROOT = Path(__file__).resolve().parents[1]
CASES_FILE = ROOT / "conf" / "tightening_rootcause_cases.json"

__all__ = [
    "list_cases",
    "get_case",
    "links_for_anomaly",
    "links_for_case",
    "suggest_for_anomaly",
    "set_link",
    "case_detail",
    "anomaly_detail",
]

VALID_RELATIONS = ("suggested", "confirmed", "rejected")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _load_cases() -> list[dict[str, Any]]:
    try:
        data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
        cases = data.get("cases") if isinstance(data, dict) else data
        return [c for c in (cases or []) if isinstance(c, dict) and _text(c.get("caseId"))]
    except (OSError, ValueError):
        return []


def list_cases() -> list[dict[str, Any]]:
    return [dict(c) for c in _load_cases()]


def get_case(case_id: str) -> dict[str, Any] | None:
    key = _text(case_id)
    for c in _load_cases():
        if _text(c.get("caseId")) == key or _text(c.get("legacyId")) == key:
            return dict(c)
    return None


def _corr_id(anomaly_id: str, case_id: str) -> str:
    digest = hashlib.sha1(
        f"{anomaly_id}|{case_id}".encode("utf-8"), usedforsecurity=False
    ).hexdigest()[:16].upper()
    return f"CORR-TS-{digest}"


def _dto(row: dict[str, Any], case: dict[str, Any] | None = None) -> dict[str, Any]:
    case = case or get_case(_text(row.get("case_id"))) or {}
    return {
        "corrId": _text(row.get("corr_id")),
        "anomalyId": _text(row.get("anomaly_id")),
        "caseId": _text(row.get("case_id")),
        "case": {
            "caseId": _text(case.get("caseId")),
            "legacyId": _text(case.get("legacyId")) or None,
            "report": _text(case.get("report")),
            "section": _text(case.get("section")),
            "title": _text(case.get("title")),
            "layer": _text(case.get("layer")),
            "status": _text(case.get("status")),
            "summary": _text(case.get("summary")),
            "bomDependent": bool(case.get("bomDependent")),
        } if case else None,
        "relation": _text(row.get("relation")) or "suggested",
        "confidence": None if row.get("confidence") is None else float(row["confidence"]),
        "reason": _text(row.get("reason")) or None,
        "createdBy": _text(row.get("created_by")) or None,
        "createdAt": fmt_time(row.get("created_at")),
        "updatedAt": fmt_time(row.get("updated_at")),
    }


def links_for_anomaly(anomaly_id: str) -> list[dict[str, Any]]:
    rows = dao_base.query(
        "SELECT * FROM jac_tightening_correlation WHERE anomaly_id=%s "
        "ORDER BY CASE relation WHEN 'confirmed' THEN 0 WHEN 'suggested' THEN 1 ELSE 2 END, corr_id",
        [_text(anomaly_id)], limit=100,
    )
    return [_dto(r) for r in rows]


def links_for_case(case_id: str) -> list[dict[str, Any]]:
    case = get_case(case_id)
    if not case:
        return []
    rows = dao_base.query(
        "SELECT * FROM jac_tightening_correlation WHERE case_id=%s "
        "ORDER BY CASE relation WHEN 'confirmed' THEN 0 WHEN 'suggested' THEN 1 ELSE 2 END, corr_id",
        [_text(case["caseId"])], limit=200,
    )
    return [_dto(r, case) for r in rows]


def _score(anomaly: dict[str, Any], case: dict[str, Any]) -> tuple[int, str]:
    metric = _text(anomaly.get("metric"))
    rule = _text(anomaly.get("ruleCode"))
    rule_short = rule[len("SUP-"):] if rule.startswith("SUP-") else rule
    score = 0
    reasons: list[str] = []
    metrics = [str(x) for x in (case.get("metrics") or [])]
    if metric and metric in metrics:
        score += 20
        reasons.append(f"同指标 {metric}")
    rules = {str(x).upper() for x in (case.get("ruleCodes") or [])}
    if rule and (rule.upper() in rules or rule_short.upper() in {r.replace("SUP-", "").replace("SPC-", "") for r in rules}):
        score += 50
        reasons.append(f"命中规则 {rule}")
    text = " ".join([_text(anomaly.get("ruleName")), _text(anomaly.get("metric"))])
    for kw in case.get("keywords") or []:
        kw = _text(kw)
        if kw and kw in text:
            score += 10
            reasons.append(f"关键词 {kw}")
            break
    return min(100, score), "；".join(reasons)


def _anomaly_row(anomaly_id: str) -> dict[str, Any] | None:
    return dao_base.query_one(
        "SELECT * FROM jac_tightening_anomaly WHERE anomaly_id=%s", [_text(anomaly_id)]
    )


def suggest_for_anomaly(anomaly_id: str, *, actor: str = "system") -> list[dict[str, Any]]:
    row = _anomaly_row(anomaly_id)
    if not row:
        return []
    anomaly = alerts_service._anomaly_dto(row)  # noqa: SLF001 - 复用同一 DTO 口径
    now_at = now()
    for case in _load_cases():
        if case.get("bomDependent"):
            continue
        score, reason = _score(anomaly, case)
        if score < 40:
            continue
        cid = _corr_id(anomaly["anomalyId"], case["caseId"])
        existing = dao_base.query_one(
            "SELECT relation FROM jac_tightening_correlation WHERE anomaly_id=%s AND case_id=%s",
            [anomaly["anomalyId"], case["caseId"]],
        )
        if existing:
            continue
        try:
            dao_base.execute(
                "INSERT INTO jac_tightening_correlation "
                "(corr_id, anomaly_id, case_id, relation, confidence, reason, created_by, created_at, updated_at) "
                "VALUES (%s,%s,%s,'suggested',%s,%s,%s,%s,%s)",
                [cid, anomaly["anomalyId"], case["caseId"], score, reason[:500],
                 actor[:64], now_at, now_at],
            )
        except Exception as exc:  # noqa: BLE001 - 并发重复忽略
            logger.debug("建议关联写入跳过 | %s", exc)
    return links_for_anomaly(anomaly["anomalyId"])


def set_link(*, anomaly_id: str, case_id: str, relation: str = "confirmed",
             reason: str = "", actor: str = "") -> dict[str, Any]:
    aid = _text(anomaly_id)
    case = get_case(case_id)
    if not case:
        raise not_found(f"根因条目 {case_id} 不存在")
    if not _anomaly_row(aid):
        raise not_found(f"异常 {anomaly_id} 不存在")
    rel = _text(relation) or "confirmed"
    if rel not in VALID_RELATIONS:
        raise bad_param("relation 只能是 suggested / confirmed / rejected",
                        detail={"known": list(VALID_RELATIONS)})
    cid = _corr_id(aid, case["caseId"])
    now_at = now()
    existing = dao_base.query_one(
        "SELECT * FROM jac_tightening_correlation WHERE anomaly_id=%s AND case_id=%s",
        [aid, case["caseId"]],
    )
    if existing:
        dao_base.execute(
            "UPDATE jac_tightening_correlation SET relation=%s, reason=%s, "
            "created_by=COALESCE(created_by,%s), updated_at=%s WHERE corr_id=%s",
            [rel, _text(reason)[:500] or None, _text(actor)[:64] or None, now_at,
             existing["corr_id"]],
        )
        cid = existing["corr_id"]
    else:
        row = {
            "corr_id": cid, "anomaly_id": aid, "case_id": case["caseId"],
            "relation": rel, "confidence": 100 if rel == "confirmed" else 50,
            "reason": _text(reason)[:500] or None,
            "created_by": _text(actor)[:64] or None,
            "created_at": now_at, "updated_at": now_at,
        }
        cols = list(row)
        dao_base.execute(
            f"INSERT INTO jac_tightening_correlation ({', '.join(cols)}) "
            f"VALUES ({', '.join(['%s'] * len(cols))})",
            [row[k] for k in cols],
        )
    out = dao_base.query_one(
        "SELECT * FROM jac_tightening_correlation WHERE corr_id=%s", [cid]
    ) or {}
    return _dto(out, case)


def case_detail(case_id: str) -> dict[str, Any] | None:
    case = get_case(case_id)
    if not case:
        return None
    links = links_for_case(case["caseId"])
    anomalies = []
    for link in links:
        if link["relation"] == "rejected":
            continue
        row = _anomaly_row(link["anomalyId"])
        if row:
            a = alerts_service._anomaly_dto(row)  # noqa: SLF001
            anomalies.append({
                **a,
                "corrId": link["corrId"],
                "relation": link["relation"],
            })
    return {
        "case": case,
        "links": links,
        "anomalies": anomalies,
    }


def anomaly_detail(anomaly_id: str, *, suggest: bool = True) -> dict[str, Any] | None:
    row = _anomaly_row(anomaly_id)
    if not row:
        return None
    if suggest and not links_for_anomaly(anomaly_id):
        try:
            suggest_for_anomaly(anomaly_id)
        except Exception:  # noqa: BLE001
            pass
    dto = alerts_service._anomaly_dto(row)  # noqa: SLF001
    dto["links"] = links_for_anomaly(anomaly_id)
    dto["links"] = [x for x in dto["links"]]
    dto["correlationIds"] = [x["corrId"] for x in dto["links"] if x["relation"] != "rejected"]
    return dto
