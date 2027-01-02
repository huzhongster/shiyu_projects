"""只读数据源加载：8 张 ODS 表中与画像相关的 5 组表 + MES 交付表。"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Any

logger = logging.getLogger("upstream_etl.profile.sources")

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


class SourceWarning:
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def check_ident(name: str) -> str:
    if not name or not _IDENT.match(name):
        raise ValueError(f"非法标识符：{name!r}")
    return name


def _next_day(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return (d + dt.timedelta(days=1)).isoformat()


def _row_mappings(cur, raw_rows: list[Any]) -> list[dict[str, Any]]:
    """把游标返回的行统一成字典列表。

    ``src.db.connect`` 使用默认 psycopg2 游标（行是 tuple），而测试/部分
    调用方可能传入 dict 行。这里两种都兼容，避免生产上 ``dict(tuple)``
    抛 "cannot convert dictionary update sequence element #0 to a sequence"。
    """
    rows: list[dict[str, Any]] = []
    col_names: list[str] | None = None
    for raw in raw_rows or []:
        if hasattr(raw, "keys"):
            rows.append(dict(raw))
            continue
        if col_names is None:
            desc = getattr(cur, "description", None) or []
            col_names = [str(item[0]) for item in desc]
            if not col_names:
                raise TypeError("数据库游标未返回 description，无法把元组行转换为字典")
        rows.append(dict(zip(col_names, raw)))
    return rows


def _fetch(cur, sql: str, params: list[Any], limit: int) -> tuple[list[dict[str, Any]], bool]:
    cur.execute(sql, params)
    rows = _row_mappings(cur, cur.fetchall())
    truncated = len(rows) >= limit
    if truncated:
        rows = rows[:limit]
    return rows, truncated


def _window_where(date_col: str, fallback_col: str | None) -> str:
    expr = f"COALESCE({date_col}, {fallback_col})" if fallback_col else date_col
    # GaussDB M-compat 支持 CAST(... AS DATE)；TEXT 日期也能被截断为日期
    return f"CAST({expr} AS DATE) BETWEEN %s AND %s"


def load_sources(cur, *, schema: str, start: str, end: str,
                 delivery_schema: str | None = None, delivery_table: str = "mes_supplier_delivery",
                 limits: dict[str, Any] | None = None) -> dict[str, Any]:
    """按业务日期窗口读取画像所需数据。缺失表只告警不抛出（delivery 允许缺失）。"""
    check_ident(schema)
    limits = limits or {}
    max_rows = int(limits.get("max_rows_per_table") or 200000)
    in_chunk = int(limits.get("max_in_query_ids") or 500)
    warnings: list[SourceWarning] = []
    counts: dict[str, Any] = {}
    data: dict[str, Any] = {
        "inspections": [], "badness": [], "process_params": [], "process_details": [],
        "quality_issues": [], "reject_dispositions": [], "delivery": [],
        "warnings": warnings, "counts": counts,
        "delivery_available": False, "delivery_error": None,
    }

    def q(sql: str, params: list[Any], limit: int, key: str) -> list[dict[str, Any]]:
        try:
            rows, trunc = _fetch(cur, sql, params, limit)
        except Exception as exc:  # noqa: BLE001 明确记录缺表/权限/类型错误
            warnings.append(SourceWarning(f"{key}_query_failed", f"{key} 查询失败：{str(exc)[:300]}"))
            counts[key] = 0
            return []
        counts[key] = len(rows)
        if trunc:
            warnings.append(SourceWarning(f"{key}_truncated", f"{key} 行数达到上限 {limit}，结果被截断"))
        return rows

    # 1) 来料检验主表
    data["inspections"] = q(
        f"SELECT * FROM {schema}.ods_qms_incoming_inspection "
        f"WHERE {_window_where('inspector_date', 'created_time')} ORDER BY id",
        [start, end], max_rows, "inspections",
    )

    # 2) 来料不良明细（按自身日期窗口取，后续用 fb_id 关联到检验主表）
    data["badness"] = q(
        f"SELECT * FROM {schema}.ods_qms_incoming_badness "
        f"WHERE {_window_where('bad_entry_time', 'created_time')} ORDER BY id",
        [start, end], max_rows, "badness",
    )

    # 3) SRM 过程参数主表 + 明细
    params = q(
        f"SELECT * FROM {schema}.ods_srm_process_param "
        f"WHERE {_window_where('check_date', 'create_time')} ORDER BY id",
        [start, end], max_rows, "process_params",
    )
    data["process_params"] = params
    ids = [p.get("id") for p in params if p.get("id") is not None]
    detail_budget = max_rows
    details: list[dict[str, Any]] = []
    detail_truncated = False
    for i in range(0, len(ids), in_chunk):
        chunk = ids[i:i + in_chunk]
        placeholders = ", ".join(["%s"] * len(chunk))
        take = min(detail_budget, max_rows)
        try:
            cur.execute(
                f"SELECT * FROM {schema}.ods_srm_process_param_detail "
                f"WHERE process_param_id IN ({placeholders}) ORDER BY id",
                chunk,
            )
            rows = _row_mappings(cur, cur.fetchall())
        except Exception as exc:  # noqa: BLE001
            warnings.append(SourceWarning("process_details_query_failed", f"process_details 查询失败：{str(exc)[:300]}"))
            break
        if len(rows) > take:
            detail_truncated = True
            rows = rows[:take]
        details.extend(rows)
        detail_budget -= len(rows)
        if detail_budget <= 0:
            detail_truncated = True
            break
    data["process_details"] = details
    counts["process_details"] = len(details)
    if detail_truncated:
        warnings.append(SourceWarning("process_details_truncated", f"process_details 行数达到上限 {max_rows}，结果被截断"))

    # 4) SRM 质量问题/整改
    data["quality_issues"] = q(
        f"SELECT * FROM {schema}.ods_srm_quality_issue "
        f"WHERE {_window_where('issue_date', 'create_time')} ORDER BY id",
        [start, end], max_rows, "quality_issues",
    )

    # 5) QMS 不合格品处理单（让步接收 / 退货）
    data["reject_dispositions"] = q(
        f"SELECT * FROM {schema}.ods_qms_reject_disposition "
        f"WHERE {_window_where('checkout_data', 'created_time')} ORDER BY id",
        [start, end], max_rows, "reject_dispositions",
    )

    # 6) MES 交付履约（允许缺表）
    d_schema = delivery_schema or schema
    check_ident(d_schema)
    check_ident(delivery_table)
    try:
        cur.execute(
            f"SELECT supplier_code, actual_date, delay_days, shortage_qty, order_qty "
            f"FROM {d_schema}.{delivery_table} "
            f"WHERE CAST(actual_date AS DATE) BETWEEN %s AND %s",
            [start, end],
        )
        rows = _row_mappings(cur, cur.fetchall())
        if len(rows) >= max_rows:
            rows = rows[:max_rows]
            warnings.append(SourceWarning("delivery_truncated", f"delivery 行数达到上限 {max_rows}，结果被截断"))
        data["delivery"] = rows
        data["delivery_available"] = True
        counts["delivery"] = len(rows)
    except Exception as exc:  # noqa: BLE001
        data["delivery_available"] = False
        data["delivery_error"] = str(exc)[:300]
        counts["delivery"] = 0
        warnings.append(SourceWarning("delivery_unavailable", f"交付表 {d_schema}.{delivery_table} 不可用：{data['delivery_error']}"))

    logger.info("[画像数据源] 窗口 %s~%s 行数=%s", start, end, counts)
    return data
