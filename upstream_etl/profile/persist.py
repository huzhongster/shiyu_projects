"""把五维供应商画像结果落入归档库 `jac_supplier_profile_snapshot`。

表由主项目 ``db_schema/sql/supplier_profile.sql`` 创建；本模块只做写入：
- 事务内按 snapshot_date 原子替换（带 supplier_filter 时只替换指定供应商）；
- 跳过 ``unresolved:*`` 临时键；
- 同时写入 5 个维度分数字段与 dims/metrics/warnings JSON 文本。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any, Mapping, Sequence

from .grouping import to_five_dims

logger = logging.getLogger("upstream_etl.profile.persist")

TABLE = "jac_supplier_profile_snapshot"
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

COLUMNS: tuple[str, ...] = (
    "snapshot_date",
    "supplier_code",
    "supplier_name",
    "total_score",
    "grade",
    "grade_label",
    "risk_level",
    "missing_dims",
    "incoming_score",
    "process_score",
    "delivery_score",
    "rectify_score",
    "change_claim_score",
    "dims_json",
    "metrics_json",
    "warnings_json",
    "window_start",
    "window_end",
    "weights_version",
    "source_counts_json",
    "computed_at",
)

_SCORE_COLUMNS = {
    "incoming": "incoming_score",
    "process": "process_score",
    "delivery": "delivery_score",
    "rectify": "rectify_score",
    "change_claim": "change_claim_score",
}


def _ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"非法标识符：{name!r}")
    return name


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _norm_code(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip().upper()
    if not s or s in {"NONE", "NULL", "-"}:
        return None
    return s


def _table_exists(cur, schema: str) -> bool:
    cur.execute(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = %s AND table_name = %s LIMIT 1",
        (schema, TABLE),
    )
    return cur.fetchone() is not None


def _row_for_supplier(
    supplier: Mapping[str, Any],
    *,
    report: Mapping[str, Any],
    snapshot: dt.date,
    computed_at: dt.datetime,
) -> dict[str, Any] | None:
    code = _text(supplier.get("supplier_code"))
    if not code or code.startswith("unresolved:"):
        return None
    dims = to_five_dims(supplier)
    dim_by_code = {str(d.get("code")): d for d in dims}
    scores = {
        col: _num((dim_by_code.get(code_key) or {}).get("score"))
        for code_key, col in _SCORE_COLUMNS.items()
    }
    window = report.get("window") or {}
    missing = [str(d.get("code")) for d in dims if d.get("missing")]
    return {
        "snapshot_date": snapshot,
        "supplier_code": code,
        "supplier_name": _text(supplier.get("supplier_name")),
        "total_score": _num(supplier.get("total_score")) or 0.0,
        "grade": _text(supplier.get("grade")),
        "grade_label": _text(supplier.get("grade_label")),
        "risk_level": _text(supplier.get("risk_level")) or "低",
        "missing_dims": ",".join(missing),
        **scores,
        "dims_json": _json(dims),
        "metrics_json": _json(supplier.get("metrics") or {}),
        "warnings_json": _json(supplier.get("warnings") or []),
        "window_start": window.get("start") or None,
        "window_end": window.get("end") or None,
        "weights_version": _text(report.get("weights_version")),
        "source_counts_json": _json(report.get("source_counts") or {}),
        "computed_at": computed_at,
    }


def persist_profile(
    conn,
    result: Mapping[str, Any],
    *,
    schema: str,
    snapshot: dt.date,
    supplier_filter: Sequence[str] | None = None,
) -> dict[str, Any]:
    """将一次画像计算结果写入数据库；返回写入摘要。"""
    schema = _ident(schema)
    table = f"{schema}.{_ident(TABLE)}"
    report = result.get("report") or {}
    suppliers = list(report.get("suppliers") or [])
    filter_codes = [c for c in (_norm_code(x) for x in (supplier_filter or [])) if c]
    computed_at = dt.datetime.now().replace(microsecond=0)

    rows: list[list[Any]] = []
    skipped: list[str] = []
    for supplier in suppliers:
        if not isinstance(supplier, Mapping):
            continue
        code = _text(supplier.get("supplier_code"))
        if not code or code.startswith("unresolved:"):
            skipped.append(code or "<empty>")
            continue
        row = _row_for_supplier(
            supplier, report=report, snapshot=snapshot, computed_at=computed_at
        )
        if row is None:
            skipped.append(code)
            continue
        rows.append([row[c] for c in COLUMNS])

    delete_sql = f"DELETE FROM {table} WHERE snapshot_date = %s"
    insert_sql = (
        f"INSERT INTO {table} ({', '.join(COLUMNS)}) "
        f"VALUES ({', '.join(['%s'] * len(COLUMNS))})"
    )

    try:
        cur = conn.cursor()
        try:
            if not _table_exists(cur, schema):
                raise RuntimeError(
                    f"画像结果表 {table} 不存在；请先执行主项目 db_schema 初始化/迁移"
                )
            if not rows:
                logger.warning(
                    "[画像落库] snapshot=%s 无有效供应商（跳过 %d 条 unresolved/空编码），保留旧快照",
                    snapshot, len(skipped),
                )
                conn.commit()
                return {
                    "table": table,
                    "snapshot": snapshot.isoformat(),
                    "persisted": 0,
                    "skipped": len(skipped),
                    "replaced": "none",
                }

            if filter_codes:
                # 指定供应商回捞：逐家替换，不影响同快照其它供应商
                for code in filter_codes:
                    cur.execute(delete_sql + " AND supplier_code = %s", (snapshot, code))
                replaced_count = len(filter_codes)
                replaced = "suppliers"
            else:
                cur.execute(delete_sql, (snapshot,))
                replaced_count = int(getattr(cur, "rowcount", 0) or 0)
                replaced = "snapshot"

            cur.executemany(insert_sql, rows)
            conn.commit()
            logger.info(
                "[画像落库] table=%s snapshot=%s before=%d inserted=%d skipped=%d",
                table, snapshot, replaced_count, len(rows), len(skipped),
            )
            return {
                "table": table,
                "snapshot": snapshot.isoformat(),
                "persisted": len(rows),
                "skipped": len(skipped),
                "replaced": replaced,
                "replacedRows": replaced_count,
            }
        finally:
            cur.close()
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
