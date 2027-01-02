# -*- coding: utf-8 -*-
"""全量供应商五维质量画像（Web 只读查询）。

数据源：归档库 `jac_paint_agent.jac_supplier_profile_snapshot`，由
upstream_etl/profile_compute.py --persist 预计算落库。本模块只读，不触发重算、
不写任何表；表不存在或尚无快照时返回空列表/404 降级，不抛 500。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from core.api_errors import bad_param, not_found
from dao import base as dao
from routes.api_v1.envelope import as_float, round_or_none

logger = logging.getLogger("jac_s800.supplier_profile")

__all__ = [
    "TABLE",
    "latest_snapshot",
    "list_profiles",
    "get_profile",
    "DIM_ORDER",
]

TABLE = "jac_supplier_profile_snapshot"
DIM_ORDER = ("incoming", "process", "delivery", "rectify", "change_claim")

_SUMMARY_COLS = (
    "snapshot_date, supplier_code, supplier_name, total_score, grade, grade_label, "
    "risk_level, missing_dims, incoming_score, process_score, delivery_score, "
    "rectify_score, change_claim_score, computed_at"
)
_DETAIL_COLS = (
    _SUMMARY_COLS + ", dims_json, metrics_json, warnings_json, window_start, window_end, "
    "weights_version, source_counts_json"
)


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _date_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()[:10]


def _time_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return str(value).strip()[:19]


def _parse_date(value: Any) -> date:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (TypeError, ValueError) as exc:
        raise bad_param(f"日期格式应为 YYYY-MM-DD，收到 {value!r}") from exc


def _escape_like(text: str) -> str:
    return (
        text.replace("!", "!!")
        .replace("%", "!%")
        .replace("_", "!_")
    )


def _latest_snapshot_raw() -> Any:
    try:
        return dao.scalar(f"SELECT MAX(snapshot_date) AS max_date FROM {TABLE}")
    except Exception as exc:  # noqa: BLE001 - 表未初始化/库暂不可用时页面空态降级
        logger.warning("读取全量供应商画像快照日失败: %s", exc)
        return None


def latest_snapshot() -> date | None:
    raw = _latest_snapshot_raw()
    if raw is None or raw == "":
        return None
    text = _date_text(raw)
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _resolve_snapshot(value: Any, *, required: bool = False) -> date | None:
    if value not in (None, "", "latest"):
        return _parse_date(value)
    snap = latest_snapshot()
    if snap is None and required:
        raise not_found("尚无全量供应商画像快照，请先执行上游画像刷新")
    return snap


def _missing_dims(raw: Any) -> list[str]:
    text = _text(raw)
    if not text:
        return []
    return [x.strip() for x in text.split(",") if x.strip()]


def _summary_row(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": _text(raw.get("supplier_code")),
        "name": _text(raw.get("supplier_name")),
        "snapshotDate": _date_text(raw.get("snapshot_date")),
        "totalScore": round_or_none(as_float(raw.get("total_score")), 2),
        "grade": _text(raw.get("grade")),
        "gradeLabel": _text(raw.get("grade_label")),
        "riskLevel": _text(raw.get("risk_level")) or "低",
        "missingDims": _missing_dims(raw.get("missing_dims")),
        "incomingScore": round_or_none(as_float(raw.get("incoming_score")), 2),
        "processScore": round_or_none(as_float(raw.get("process_score")), 2),
        "deliveryScore": round_or_none(as_float(raw.get("delivery_score")), 2),
        "rectifyScore": round_or_none(as_float(raw.get("rectify_score")), 2),
        "changeClaimScore": round_or_none(as_float(raw.get("change_claim_score")), 2),
        "computedAt": _time_text(raw.get("computed_at")),
    }


def _dims(raw: Any) -> list[dict[str, Any]]:
    data = dao.payload_of(raw, []) or []
    if not isinstance(data, list):
        return []
    order = {code: idx for idx, code in enumerate(DIM_ORDER)}
    dims = [dict(d) for d in data if isinstance(d, dict)]
    for dim in dims:
        dim["indicators"] = [
            dict(i) for i in (dim.get("indicators") or []) if isinstance(i, dict)
        ]
    dims.sort(key=lambda d: order.get(str(d.get("code") or ""), len(DIM_ORDER)))
    return dims


def _detail(raw: dict[str, Any]) -> dict[str, Any]:
    metrics = dao.payload_of(raw.get("metrics_json"), {}) or {}
    if not isinstance(metrics, dict):
        metrics = {}
    warnings = dao.payload_of(raw.get("warnings_json"), []) or []
    if not isinstance(warnings, list):
        warnings = []
    source_counts = dao.payload_of(raw.get("source_counts_json"), {}) or {}
    if not isinstance(source_counts, dict):
        source_counts = {}
    base = _summary_row(raw)
    return {
        **base,
        "dims": _dims(raw.get("dims_json")),
        "metrics": metrics,
        "warnings": warnings,
        "window": {
            "start": _date_text(raw.get("window_start")),
            "end": _date_text(raw.get("window_end")),
        },
        "weightsVersion": _text(raw.get("weights_version")),
        "sourceCounts": source_counts,
    }


def list_profiles(
    keyword: str | None = None,
    snapshot_date: str | None = None,
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """按供应商名称/编码搜索最新（或指定）快照的全量供应商画像列表。"""
    snap = _resolve_snapshot(snapshot_date)
    p = max(1, int(page or 1))
    size = max(1, min(100, int(page_size or 20)))
    if snap is None:
        return {
            "snapshotDate": None,
            "computedAt": None,
            "rows": [],
            "total": 0,
            "page": p,
            "pageSize": size,
            "tableReady": False,
        }

    where = "snapshot_date = %s"
    params: list[Any] = [snap]
    kw = (keyword or "").strip()
    if kw:
        pattern = f"%{_escape_like(kw.lower())}%"
        where += (
            " AND (LOWER(supplier_name) LIKE %s ESCAPE '!'"
            " OR LOWER(supplier_code) LIKE %s ESCAPE '!')"
        )
        params += [pattern, pattern]

    order = (
        "CASE risk_level WHEN '高' THEN 0 WHEN '中' THEN 1 WHEN '低' THEN 2 ELSE 3 END, "
        "total_score ASC, supplier_code ASC"
    )
    sql = f"SELECT {_SUMMARY_COLS} FROM {TABLE} WHERE {where} ORDER BY {order}"
    count_sql = f"SELECT COUNT(*) AS n FROM {TABLE} WHERE {where}"
    try:
        rows, total = dao.paginate(
            sql, params, page=p, page_size=size, count_sql=count_sql
        )
    except Exception as exc:  # noqa: BLE001 - 表未初始化/库暂不可用时页面空态降级
        logger.warning("查询全量供应商画像列表失败: %s", exc)
        return {
            "snapshotDate": None,
            "computedAt": None,
            "rows": [],
            "total": 0,
            "page": p,
            "pageSize": size,
            "tableReady": False,
        }
    items = [_summary_row(r) for r in rows]
    return {
        "snapshotDate": snap.isoformat(),
        "computedAt": items[0]["computedAt"] if items else None,
        "rows": items,
        "total": int(total),
        "page": p,
        "pageSize": size,
        "tableReady": True,
    }


def get_profile(code: str, snapshot_date: str | None = None) -> dict[str, Any]:
    """获取单个供应商最新（或指定快照）五维画像详情。"""
    key = (code or "").strip()
    if not key:
        raise bad_param("供应商编码不能为空")
    snap = _resolve_snapshot(snapshot_date, required=True)
    try:
        raw = dao.query_one(
            f"SELECT {_DETAIL_COLS} FROM {TABLE} "
            "WHERE snapshot_date = %s AND supplier_code = %s",
            (snap, key.upper()),
        )
    except Exception as exc:  # noqa: BLE001 - 表未初始化时按无数据处理
        logger.warning("查询全量供应商画像详情失败: %s", exc)
        raise not_found("全量供应商画像数据暂不可用，请先执行上游画像刷新") from exc
    if not raw:
        raise not_found(f"供应商 {key} 在快照 {snap.isoformat()} 无全量画像")
    return _detail(raw)
