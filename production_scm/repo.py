# -*- coding: utf-8 -*-
"""
生产制造管理 + 供应链管理 — 数据访问层（唯一接触 DB 的模块）
=============================================================
沿用项目约定：
  - 通过 core.config_manager.get_connection() 获取 pymysql 连接；
  - 参数化 %s 查询，防 SQL 注入；
  - 列表接口返回 (items, total) 元组（与 quality_repo 约定一致，调用方必须解包）；
  - 单条查询返回 dict 或 None；写操作返回影响行数或自增 ID。

13 张表对应《座椅骨架产线_生产与供应链_全栈技术方案》生产域与供应链域：
  prod_order / prod_schedule / employee / shift_roster / equip_maintain
  ecn_change / ecn_impact（★共享）
  purchase_order / supplier / supplier_score / forecast_result
  delivery_risk / scm_event_log
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.production_scm_repo")

# ── 排序白名单（防注入，映射到具体 SQL 片段）──
ORDER_BY_WHITELIST = {
    "created_at": "created_at",
    "updated_at": "updated_at",
    "plan_start": "plan_start",
    "plan_end": "plan_end",
    "id": "id",
}


def _rows(sql: str, params: tuple | list | None = None) -> list[dict[str, Any]]:
    """执行参数化查询，返回 list-of-dict。"""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params or ())
        columns = [d[0] for d in cur.description]
        rows = [dict(zip(columns, row)) for row in cur.fetchall()]
        cur.close()
        return rows
    finally:
        conn.close()


def _row(sql: str, params: tuple | list | None = None) -> Optional[dict[str, Any]]:
    """执行查询，返回第一条 dict 或 None。"""
    rows = _rows(sql, params)
    return rows[0] if rows else None


def _write(sql: str, params: tuple | list | None = None) -> int:
    """执行写操作（INSERT/UPDATE/DELETE），返回影响行数。"""
    conn = get_connection()
    try:
        cur = conn.cursor()
        affected = cur.execute(sql, params or ())
        conn.commit()
        cur.close()
        return affected
    finally:
        conn.close()


def _insert_get_id(sql: str, params: tuple | list | None = None) -> int:
    """执行 INSERT，返回自增主键 ID。"""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params or ())
        conn.commit()
        new_id = cur.lastrowid
        cur.close()
        return new_id
    finally:
        conn.close()


def _safe_order_by(order_by: str) -> str:
    return ORDER_BY_WHITELIST.get(order_by, "id")


def _serialize_json(value: Any) -> Optional[str]:
    """把 list 序列化为 JSON 字符串（JSON 列用）。"""
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False)


def _deserialize_json(value: Any) -> Any:
    """把 JSON 字符串反序列化（兼容已是 list 的情况）。"""
    if value is None:
        return None
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


# ══════════════════════════════════════════════════════════════
# 一、生产工单 prod_order
# ══════════════════════════════════════════════════════════════

def list_prod_orders(
    status: Optional[str] = None,
    line_id: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    order_by: str = "id",
) -> tuple[list[dict[str, Any]], int]:
    """分页列出工单（可按状态/产线/工单号模糊过滤）。返回 (items, total)。"""
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = %s")
        params.append(status)
    if line_id:
        where.append("line_id = %s")
        params.append(line_id)
    if keyword:
        where.append("(order_no LIKE %s OR source_order_id LIKE %s OR product_category LIKE %s)")
        like = f"%{keyword}%"
        params.extend([like, like, like])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    order = _safe_order_by(order_by)
    total_row = _row(f"SELECT COUNT(*) AS cnt FROM prod_order {where_sql}", params)
    total = int(total_row["cnt"]) if total_row else 0
    offset = max(page - 1, 0) * page_size
    rows = _rows(
        f"SELECT * FROM prod_order {where_sql} ORDER BY {order} DESC LIMIT %s OFFSET %s",
        params + [page_size, offset],
    )
    return rows, total


def get_prod_order(order_no: str) -> Optional[dict[str, Any]]:
    """按工单号取工单详情（含工序排程列表）。"""
    row = _row("SELECT * FROM prod_order WHERE order_no = %s", (order_no,))
    if row is not None:
        row["schedules"] = _rows(
            "SELECT * FROM prod_schedule WHERE order_no = %s ORDER BY seq ASC",
            (order_no,),
        )
    return row


def create_prod_order(data: dict[str, Any]) -> int:
    """新建工单。data 含 order_no/qty/line_id 等字段。返回自增 ID。"""
    keys = ["order_no", "source_order_id", "product_category", "product_code",
            "qty", "actual_qty", "line_id", "priority", "plan_start", "plan_end",
            "status", "remark"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO prod_order ({cols}) VALUES ({marks})", vals)


def update_prod_order_status(order_no: str, status: str,
                             actual_qty: Optional[int] = None) -> int:
    """更新工单状态（可同步更新实际完成数）。"""
    if actual_qty is not None:
        return _write(
            "UPDATE prod_order SET status = %s, actual_qty = %s WHERE order_no = %s",
            (status, actual_qty, order_no),
        )
    return _write("UPDATE prod_order SET status = %s WHERE order_no = %s",
                  (status, order_no))


def replace_prod_schedules(order_no: str, schedules: list[dict[str, Any]]) -> int:
    """整体替换某工单的工序排程（先删后插，事务内完成）。"""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM prod_schedule WHERE order_no = %s", (order_no,))
        affected = 0
        for s in schedules:
            affected += cur.execute(
                "INSERT INTO prod_schedule "
                "(order_no, station, seq, plan_qty, actual_qty, plan_start, plan_end) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (order_no, s.get("station"), s.get("seq", 0),
                 s.get("plan_qty", 0), s.get("actual_qty", 0),
                 s.get("plan_start"), s.get("plan_end")),
            )
        conn.commit()
        cur.close()
        return affected
    finally:
        conn.close()


def list_gantt_schedules(start_date: Optional[str] = None,
                         end_date: Optional[str] = None) -> list[dict[str, Any]]:
    """甘特图数据：工单 × 工序排程（可按计划时间过滤）。"""
    where: list[str] = []
    params: list[Any] = []
    if start_date:
        where.append("s.plan_start >= %s")
        params.append(start_date)
    if end_date:
        where.append("s.plan_start <= %s")
        params.append(end_date)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    return _rows(
        f"""
        SELECT o.order_no, o.product_category, o.product_code, o.line_id,
               o.priority, o.status AS order_status,
               o.qty AS order_qty, o.actual_qty AS order_actual_qty,
               s.station, s.seq, s.plan_qty, s.actual_qty, s.plan_start, s.plan_end
        FROM prod_schedule s
        LEFT JOIN prod_order o ON o.order_no = s.order_no
        {where_sql}
        ORDER BY s.plan_start ASC, o.order_no ASC, s.seq ASC
        """,
        params,
    )


# ══════════════════════════════════════════════════════════════
# 二、人员 employee / 排班 shift_roster
# ══════════════════════════════════════════════════════════════

def list_employees(team: Optional[str] = None, keyword: Optional[str] = None,
                   page: int = 1, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    """分页列出人员。返回 (items, total)。"""
    where: list[str] = ["is_active = 1"]
    params: list[Any] = []
    if team:
        where.append("team = %s")
        params.append(team)
    if keyword:
        where.append("(emp_no LIKE %s OR name LIKE %s OR skill_cert LIKE %s)")
        like = f"%{keyword}%"
        params.extend([like, like, like])
    where_sql = f"WHERE {' AND '.join(where)}"
    total_row = _row(f"SELECT COUNT(*) AS cnt FROM employee {where_sql}", params)
    total = int(total_row["cnt"]) if total_row else 0
    offset = max(page - 1, 0) * page_size
    rows = _rows(
        f"SELECT * FROM employee {where_sql} ORDER BY id ASC LIMIT %s OFFSET %s",
        params + [page_size, offset],
    )
    return rows, total


def get_employee(emp_no: str) -> Optional[dict[str, Any]]:
    return _row("SELECT * FROM employee WHERE emp_no = %s", (emp_no,))


def create_employee(data: dict[str, Any]) -> int:
    keys = ["emp_no", "name", "team", "skill_cert", "position", "phone", "is_active", "remark"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO employee ({cols}) VALUES ({marks})", vals)


def list_rosters(shift_date: Optional[str] = None, line_id: Optional[str] = None,
                 shift: Optional[str] = None) -> list[dict[str, Any]]:
    """列出排班（可按日期/产线/班次过滤），联表取人员姓名/技能。"""
    where: list[str] = []
    params: list[Any] = []
    if shift_date:
        where.append("r.shift_date = %s")
        params.append(shift_date)
    if line_id:
        where.append("r.line_id = %s")
        params.append(line_id)
    if shift:
        where.append("r.shift = %s")
        params.append(shift)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    return _rows(
        f"""
        SELECT r.*, e.name AS emp_name, e.team AS emp_team, e.skill_cert, e.position
        FROM shift_roster r
        LEFT JOIN employee e ON e.emp_no = r.emp_no
        {where_sql}
        ORDER BY r.shift_date ASC, r.shift ASC, r.emp_no ASC
        """,
        params,
    )


def create_roster(data: dict[str, Any]) -> int:
    keys = ["shift_date", "shift", "team", "line_id", "emp_no"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO shift_roster ({cols}) VALUES ({marks})", vals)


# ══════════════════════════════════════════════════════════════
# 三、设备保养 equip_maintain
# ══════════════════════════════════════════════════════════════

def list_maintain(equip_code: Optional[str] = None, status: Optional[str] = None,
                  page: int = 1, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    """分页列出保养/维修记录。返回 (items, total)。"""
    where: list[str] = []
    params: list[Any] = []
    if equip_code:
        where.append("equip_code = %s")
        params.append(equip_code)
    if status:
        where.append("status = %s")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    total_row = _row(f"SELECT COUNT(*) AS cnt FROM equip_maintain {where_sql}", params)
    total = int(total_row["cnt"]) if total_row else 0
    offset = max(page - 1, 0) * page_size
    rows = _rows(
        f"SELECT * FROM equip_maintain {where_sql} ORDER BY plan_date DESC LIMIT %s OFFSET %s",
        params + [page_size, offset],
    )
    return rows, total


def create_maintain(data: dict[str, Any]) -> int:
    keys = ["equip_code", "maintain_type", "plan_date", "done_date", "parts_cost",
            "content", "status", "operator", "remark"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO equip_maintain ({cols}) VALUES ({marks})", vals)


def complete_maintain(record_id: int, done_date: Optional[str] = None) -> int:
    """标记保养完成。"""
    if done_date:
        return _write(
            "UPDATE equip_maintain SET status = 'done', done_date = %s WHERE id = %s",
            (done_date, record_id),
        )
    return _write(
        "UPDATE equip_maintain SET status = 'done', done_date = CURDATE() WHERE id = %s",
        (record_id,),
    )


# ══════════════════════════════════════════════════════════════
# 四、变更管理 ★ ecn_change / ecn_impact
# ══════════════════════════════════════════════════════════════

def list_ecn(status: Optional[str] = None, ecn_type: Optional[str] = None,
             page: int = 1, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    """分页列出变更单。返回 (items, total)。"""
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = %s")
        params.append(status)
    if ecn_type:
        where.append("ecn_type = %s")
        params.append(ecn_type)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    total_row = _row(f"SELECT COUNT(*) AS cnt FROM ecn_change {where_sql}", params)
    total = int(total_row["cnt"]) if total_row else 0
    offset = max(page - 1, 0) * page_size
    rows = _rows(
        f"SELECT * FROM ecn_change {where_sql} ORDER BY id DESC LIMIT %s OFFSET %s",
        params + [page_size, offset],
    )
    return rows, total


def get_ecn(ecn_no: str) -> Optional[dict[str, Any]]:
    """取变更单详情（含影响面列表）。"""
    row = _row("SELECT * FROM ecn_change WHERE ecn_no = %s", (ecn_no,))
    if row is not None:
        row["impacts"] = _rows(
            "SELECT * FROM ecn_impact WHERE ecn_no = %s ORDER BY id ASC",
            (ecn_no,),
        )
    return row


def create_ecn(data: dict[str, Any]) -> int:
    """新建变更单。data 含 ecn_no/ecn_type 等字段与可选 impacts 列表。返回自增 ID。"""
    keys = ["ecn_no", "ecn_type", "affected_model", "title", "reason", "status",
            "approved_by", "effective_date", "created_by"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    new_id = _insert_get_id(f"INSERT INTO ecn_change ({cols}) VALUES ({marks})", vals)
    impacts = data.get("impacts") or []
    for imp in impacts:
        _write(
            "INSERT INTO ecn_impact (ecn_no, domain, ref_table, ref_id, impact_desc) "
            "VALUES (%s, %s, %s, %s, %s)",
            (data["ecn_no"], imp.get("domain"), imp.get("ref_table"),
             imp.get("ref_id"), imp.get("impact_desc")),
        )
    return new_id


def update_ecn_status(ecn_no: str, status: str, approved_by: Optional[str] = None) -> int:
    """更新变更单状态（审批流）。"""
    if approved_by:
        return _write(
            "UPDATE ecn_change SET status = %s, approved_by = %s WHERE ecn_no = %s",
            (status, approved_by, ecn_no),
        )
    return _write("UPDATE ecn_change SET status = %s WHERE ecn_no = %s", (status, ecn_no))


# ══════════════════════════════════════════════════════════════
# 五、采购 purchase_order
# ══════════════════════════════════════════════════════════════

def list_purchase_orders(status: Optional[str] = None, supplier: Optional[str] = None,
                         keyword: Optional[str] = None,
                         page: int = 1, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    """分页列出采购单。返回 (items, total)。"""
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = %s")
        params.append(status)
    if supplier:
        where.append("supplier = %s")
        params.append(supplier)
    if keyword:
        where.append("(po_number LIKE %s OR material_code LIKE %s OR material_name LIKE %s)")
        like = f"%{keyword}%"
        params.extend([like, like, like])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    total_row = _row(f"SELECT COUNT(*) AS cnt FROM purchase_order {where_sql}", params)
    total = int(total_row["cnt"]) if total_row else 0
    offset = max(page - 1, 0) * page_size
    rows = _rows(
        f"SELECT * FROM purchase_order {where_sql} ORDER BY id DESC LIMIT %s OFFSET %s",
        params + [page_size, offset],
    )
    return rows, total


def get_purchase_order(po_number: str) -> Optional[dict[str, Any]]:
    return _row("SELECT * FROM purchase_order WHERE po_number = %s", (po_number,))


def create_purchase_order(data: dict[str, Any]) -> int:
    keys = ["po_number", "material_code", "material_name", "supplier", "order_qty",
            "received_qty", "unit_price", "order_date", "expected_arrival",
            "actual_arrival", "related_order_no", "status", "remark"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO purchase_order ({cols}) VALUES ({marks})", vals)


def update_purchase_order(po_number: str, data: dict[str, Any]) -> int:
    """按字段更新采购单（status/received_qty/actual_arrival 等）。"""
    allowed = {"status", "received_qty", "actual_arrival", "order_qty",
               "expected_arrival", "remark"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in data.items():
        if key in allowed and value is not None:
            sets.append(f"{key} = %s")
            params.append(value)
    if not sets:
        return 0
    params.append(po_number)
    return _write(
        f"UPDATE purchase_order SET {', '.join(sets)} WHERE po_number = %s", params
    )


# ══════════════════════════════════════════════════════════════
# 六、供应商 supplier / supplier_score
# ══════════════════════════════════════════════════════════════

def list_suppliers(keyword: Optional[str] = None,
                   page: int = 1, page_size: int = 20) -> tuple[list[dict[str, Any]], int]:
    """分页列出供应商（含最近一次评分）。返回 (items, total)。"""
    where_sql = ""
    params: list[Any] = []
    if keyword:
        where_sql = "WHERE s.name LIKE %s OR s.supplier_code LIKE %s"
        like = f"%{keyword}%"
        params = [like, like]
    total_row = _row(
        f"SELECT COUNT(*) AS cnt FROM supplier s {where_sql}", params)
    total = int(total_row["cnt"]) if total_row else 0
    offset = max(page - 1, 0) * page_size
    rows = _rows(
        f"""
        SELECT s.*, sc.quality_score, sc.delivery_score, sc.total_score,
               sc.level AS score_level, sc.period_label, sc.evaluated_at
        FROM supplier s
        LEFT JOIN supplier_score sc ON sc.id = (
            SELECT id FROM supplier_score
            WHERE supplier_code = s.supplier_code
            ORDER BY evaluated_at DESC LIMIT 1
        )
        {where_sql}
        ORDER BY s.id ASC LIMIT %s OFFSET %s
        """,
        params + [page_size, offset],
    )
    return rows, total


def get_supplier(supplier_code: str) -> Optional[dict[str, Any]]:
    """取供应商详情（含评分历史）。"""
    row = _row("SELECT * FROM supplier WHERE supplier_code = %s", (supplier_code,))
    if row is not None:
        row["score_history"] = _rows(
            "SELECT * FROM supplier_score WHERE supplier_code = %s "
            "ORDER BY evaluated_at ASC",
            (supplier_code,),
        )
    return row


def create_supplier(data: dict[str, Any]) -> int:
    keys = ["supplier_code", "name", "category", "contact", "phone", "address",
            "is_active", "remark"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO supplier ({cols}) VALUES ({marks})", vals)


def save_supplier_score(data: dict[str, Any]) -> int:
    """写入一条供应商评分。"""
    keys = ["supplier_code", "score_period", "period_label", "quality_score",
            "delivery_score", "total_score", "level", "evaluated_at", "remark"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO supplier_score ({cols}) VALUES ({marks})", vals)


# ══════════════════════════════════════════════════════════════
# 七、需求预测结果 forecast_result
# ══════════════════════════════════════════════════════════════

def save_forecast_result(data: dict[str, Any]) -> int:
    """写入一条需求预测结果（history/forecast 序列自动 JSON 化）。"""
    keys = ["customer", "category", "horizon", "history_months", "history_values",
            "forecast_values", "forecast_total", "locked_floor", "method", "calculated_at"]
    vals: list[Any] = []
    for k in keys:
        v = data.get(k)
        if k in ("history_months", "history_values", "forecast_values"):
            vals.append(_serialize_json(v))
        else:
            vals.append(v)
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO forecast_result ({cols}) VALUES ({marks})", vals)


def list_latest_forecast(customer: Optional[str] = None,
                         limit: int = 50) -> list[dict[str, Any]]:
    """取最近一次跑批的预测结果（按 category）。JSON 列自动反序列化。"""
    where_sql = ""
    params: list[Any] = []
    if customer:
        where_sql = "WHERE customer = %s"
        params.append(customer)
    params.append(limit)
    rows = _rows(
        f"""
        SELECT f.* FROM forecast_result f
        INNER JOIN (
            SELECT customer, category, MAX(calculated_at) AS max_calc
            FROM forecast_result {where_sql}
            GROUP BY customer, category
        ) latest ON latest.customer <=> f.customer
                AND latest.category = f.category
                AND latest.max_calc = f.calculated_at
        ORDER BY f.forecast_total DESC
        LIMIT %s
        """,
        params,
    )
    for r in rows:
        r["history_months"] = _deserialize_json(r.get("history_months"))
        r["history_values"] = _deserialize_json(r.get("history_values"))
        r["forecast_values"] = _deserialize_json(r.get("forecast_values"))
    return rows


def latest_forecast_at(customer: Optional[str] = None) -> Optional[str]:
    """取最近一次预测跑批时间。"""
    where_sql = "WHERE customer = %s" if customer else ""
    params: tuple = (customer,) if customer else ()
    row = _row(
        f"SELECT MAX(calculated_at) AS max_calc FROM forecast_result {where_sql}",
        params,
    )
    if row and row.get("max_calc"):
        return str(row["max_calc"])
    return None


# ══════════════════════════════════════════════════════════════
# 八、交付风险 delivery_risk
# ══════════════════════════════════════════════════════════════

def save_delivery_risk(data: dict[str, Any]) -> int:
    """写入一条交付风险。"""
    keys = ["order_id", "customer_id", "product_code", "due_date", "days_left",
            "risk_level", "risk_score", "reason", "checked_at"]
    vals = [data.get(k) for k in keys]
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO delivery_risk ({cols}) VALUES ({marks})", vals)


def list_delivery_risks(risk_level: Optional[str] = None, latest_only: bool = True,
                        limit: int = 100) -> list[dict[str, Any]]:
    """列出交付风险（latest_only=True 只取每个订单最近一次巡检结果）。"""
    if latest_only:
        where_sql = "WHERE d.risk_level = %s" if risk_level else ""
        params: list[Any] = [risk_level] if risk_level else []
        params.append(limit)
        return _rows(
            f"""
            SELECT d.* FROM delivery_risk d
            INNER JOIN (
                SELECT order_id, MAX(checked_at) AS max_checked
                FROM delivery_risk GROUP BY order_id
            ) latest ON latest.order_id = d.order_id
                    AND latest.max_checked = d.checked_at
            {where_sql}
            ORDER BY d.risk_level = 'high' DESC, d.days_left ASC
            LIMIT %s
            """,
            params,
        )
    where: list[str] = []
    params: list[Any] = []
    if risk_level:
        where.append("risk_level = %s")
        params.append(risk_level)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    params.append(limit)
    return _rows(
        f"SELECT * FROM delivery_risk {where_sql} ORDER BY checked_at DESC LIMIT %s",
        params,
    )


def delete_delivery_risks_before(checked_at: str) -> int:
    """清理早于某时间的风险记录（跑批前防膨胀）。"""
    return _write("DELETE FROM delivery_risk WHERE checked_at < %s", (checked_at,))


# ══════════════════════════════════════════════════════════════
# 九、供应链事件日志 scm_event_log
# ══════════════════════════════════════════════════════════════

def save_scm_event(data: dict[str, Any]) -> int:
    """写入一条供应链事件（payload 自动 JSON 化）。"""
    keys = ["domain", "event_type", "event_key", "payload", "ts"]
    vals: list[Any] = []
    for k in keys:
        v = data.get(k)
        if k == "payload":
            vals.append(_serialize_json(v))
        else:
            vals.append(v)
    cols = ", ".join(keys)
    marks = ", ".join(["%s"] * len(keys))
    return _insert_get_id(f"INSERT INTO scm_event_log ({cols}) VALUES ({marks})", vals)


def list_scm_events(domain: Optional[str] = None, event_key: Optional[str] = None,
                    limit: int = 100) -> list[dict[str, Any]]:
    """列出供应链事件（最新在前）。payload 自动反序列化。"""
    where: list[str] = []
    params: list[Any] = []
    if domain:
        where.append("domain = %s")
        params.append(domain)
    if event_key:
        where.append("event_key = %s")
        params.append(event_key)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    params.append(limit)
    rows = _rows(
        f"SELECT * FROM scm_event_log {where_sql} ORDER BY ts DESC LIMIT %s",
        params,
    )
    for r in rows:
        r["payload"] = _deserialize_json(r.get("payload"))
    return rows


# ══════════════════════════════════════════════════════════════
# 十、接口字段丰富 — 汇总统计 / 批量辅助查询
# ══════════════════════════════════════════════════════════════
# 均为只读聚合，供路由层为列表/详情接口附加 summary 与派生字段。
# 所有函数在 DB 异常/空数据时返回安全默认值（不抛异常）。


def prod_order_summary(status: Optional[str] = None, line_id: Optional[str] = None,
                       keyword: Optional[str] = None) -> dict[str, Any]:
    """工单汇总（与列表接口同过滤口径）：状态分布/计划与完成总量/整体进度/逾期数。"""
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = %s")
        params.append(status)
    if line_id:
        where.append("line_id = %s")
        params.append(line_id)
    if keyword:
        where.append("(order_no LIKE %s OR source_order_id LIKE %s OR product_category LIKE %s)")
        like = f"%{keyword}%"
        params.extend([like, like, like])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""

    out: dict[str, Any] = {
        "status_counts": {},
        "plan_qty_total": 0,
        "actual_qty_total": 0,
        "overall_progress_pct": None,
        "overdue_count": 0,
    }
    try:
        rows = _rows(
            "SELECT status, COUNT(*) AS cnt, COALESCE(SUM(qty),0) AS plan_qty, "
            "COALESCE(SUM(actual_qty),0) AS actual_qty "
            f"FROM prod_order {where_sql} GROUP BY status",
            params,
        )
        for r in rows:
            out["status_counts"][r["status"]] = int(r["cnt"])
            out["plan_qty_total"] += int(r["plan_qty"] or 0)
            out["actual_qty_total"] += int(r["actual_qty"] or 0)
    except Exception as e:  # noqa: BLE001
        logger.warning("工单汇总统计失败: %s", e)
    if out["plan_qty_total"] > 0:
        out["overall_progress_pct"] = round(
            out["actual_qty_total"] / out["plan_qty_total"] * 100.0, 1
        )
    cond = f"{where_sql} AND status NOT IN ('completed','cancelled') " \
        "AND plan_end IS NOT NULL AND plan_end < NOW()" if where_sql else \
        "WHERE status NOT IN ('completed','cancelled') " \
        "AND plan_end IS NOT NULL AND plan_end < NOW()"
    try:
        row = _row(f"SELECT COUNT(*) AS cnt FROM prod_order {cond}", params)
        out["overdue_count"] = int(row["cnt"]) if row else 0
    except Exception as e:  # noqa: BLE001
        logger.warning("工单逾期统计失败: %s", e)
    return out


def schedule_counts(order_nos: list[str]) -> dict[str, int]:
    """批量取工单的工序排程数（避免 N+1）。"""
    if not order_nos:
        return {}
    marks = ", ".join(["%s"] * len(order_nos))
    try:
        rows = _rows(
            f"SELECT order_no, COUNT(*) AS cnt FROM prod_schedule "
            f"WHERE order_no IN ({marks}) GROUP BY order_no",
            tuple(order_nos),
        )
        return {r["order_no"]: int(r["cnt"]) for r in rows}
    except Exception as e:  # noqa: BLE001
        logger.warning("排程计数查询失败: %s", e)
        return {}


def employee_summary(team: Optional[str] = None,
                     keyword: Optional[str] = None) -> dict[str, Any]:
    """人员汇总：班组分布 + 在职数（与列表接口同过滤口径）。"""
    where: list[str] = ["is_active = 1"]
    params: list[Any] = []
    if team:
        where.append("team = %s")
        params.append(team)
    if keyword:
        where.append("(emp_no LIKE %s OR name LIKE %s OR skill_cert LIKE %s)")
        like = f"%{keyword}%"
        params.extend([like, like, like])
    where_sql = f"WHERE {' AND '.join(where)}"
    out: dict[str, Any] = {"team_counts": {}, "n_active": 0}
    try:
        rows = _rows(
            f"SELECT team, COUNT(*) AS cnt FROM employee {where_sql} GROUP BY team",
            params,
        )
        out["team_counts"] = {r["team"] or "未分组": int(r["cnt"]) for r in rows}
        out["n_active"] = sum(out["team_counts"].values())
    except Exception as e:  # noqa: BLE001
        logger.warning("人员汇总统计失败: %s", e)
    return out


def maintain_summary(equip_code: Optional[str] = None,
                     status: Optional[str] = None) -> dict[str, Any]:
    """保养/维修汇总：状态分布 + 逾期数 + 未来 7 天待执行数（与列表同过滤口径）。"""
    where: list[str] = []
    params: list[Any] = []
    if equip_code:
        where.append("equip_code = %s")
        params.append(equip_code)
    if status:
        where.append("status = %s")
        params.append(status)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    out: dict[str, Any] = {
        "status_counts": {}, "overdue_count": 0, "upcoming_7d_count": 0,
    }
    try:
        rows = _rows(
            f"SELECT status, COUNT(*) AS cnt FROM equip_maintain {where_sql} GROUP BY status",
            params,
        )
        out["status_counts"] = {r["status"]: int(r["cnt"]) for r in rows}
    except Exception as e:  # noqa: BLE001
        logger.warning("保养汇总统计失败: %s", e)
    for cond_key, cond in (
        ("overdue_count", "status = 'planned' AND plan_date < CURDATE()"),
        ("upcoming_7d_count",
         "status = 'planned' AND plan_date BETWEEN CURDATE() "
         "AND DATE_ADD(CURDATE(), INTERVAL 7 DAY)"),
    ):
        try:
            extra = f"{where_sql} AND {cond}" if where_sql else f"WHERE {cond}"
            row = _row(f"SELECT COUNT(*) AS cnt FROM equip_maintain {extra}", params)
            out[cond_key] = int(row["cnt"]) if row else 0
        except Exception as e:  # noqa: BLE001
            logger.warning("保养%s统计失败: %s", cond_key, e)
    return out


def ecn_summary(status: Optional[str] = None,
                ecn_type: Optional[str] = None) -> dict[str, Any]:
    """ECN 汇总：状态分布 + 类型分布（与列表接口同过滤口径）。"""
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = %s")
        params.append(status)
    if ecn_type:
        where.append("ecn_type = %s")
        params.append(ecn_type)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    out: dict[str, Any] = {"status_counts": {}, "type_counts": {}}
    for group_key, col in (("status_counts", "status"), ("type_counts", "ecn_type")):
        try:
            rows = _rows(
                f"SELECT {col} AS grp, COUNT(*) AS cnt FROM ecn_change "
                f"{where_sql} GROUP BY {col}",
                params,
            )
            out[group_key] = {r["grp"] or "未分类": int(r["cnt"]) for r in rows}
        except Exception as e:  # noqa: BLE001
            logger.warning("ECN 汇总统计失败(%s): %s", group_key, e)
    return out


def ecn_impact_counts(ecn_nos: list[str]) -> dict[str, int]:
    """批量取变更单的影响面条数（避免 N+1）。"""
    if not ecn_nos:
        return {}
    marks = ", ".join(["%s"] * len(ecn_nos))
    try:
        rows = _rows(
            f"SELECT ecn_no, COUNT(*) AS cnt FROM ecn_impact "
            f"WHERE ecn_no IN ({marks}) GROUP BY ecn_no",
            tuple(ecn_nos),
        )
        return {r["ecn_no"]: int(r["cnt"]) for r in rows}
    except Exception as e:  # noqa: BLE001
        logger.warning("ECN 影响面计数失败: %s", e)
        return {}


def purchase_order_summary(status: Optional[str] = None, supplier: Optional[str] = None,
                           keyword: Optional[str] = None) -> dict[str, Any]:
    """采购单汇总（与列表接口同过滤口径）：
    状态分布 / 采购总金额 / 未完成金额 / 逾期单数 / 未来 7 天到货单数。"""
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = %s")
        params.append(status)
    if supplier:
        where.append("supplier = %s")
        params.append(supplier)
    if keyword:
        where.append("(po_number LIKE %s OR material_code LIKE %s OR material_name LIKE %s)")
        like = f"%{keyword}%"
        params.extend([like, like, like])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    out: dict[str, Any] = {
        "status_counts": {},
        "total_amount": 0.0,
        "open_amount": 0.0,
        "overdue_count": 0,
        "arriving_7d_count": 0,
    }
    try:
        rows = _rows(
            "SELECT status, COUNT(*) AS cnt, "
            "COALESCE(SUM(order_qty * unit_price),0) AS amount "
            f"FROM purchase_order {where_sql} GROUP BY status",
            params,
        )
        for r in rows:
            out["status_counts"][r["status"]] = int(r["cnt"])
            out["total_amount"] += float(r["amount"] or 0)
    except Exception as e:  # noqa: BLE001
        logger.warning("采购单汇总统计失败: %s", e)
    out["total_amount"] = round(out["total_amount"], 2)
    # 未完成（未到货/未取消）金额
    try:
        extra = f"{where_sql} AND status IN ('draft','issued','in_transit')" \
            if where_sql else "WHERE status IN ('draft','issued','in_transit')"
        row = _row(
            f"SELECT COALESCE(SUM(order_qty * unit_price),0) AS amount "
            f"FROM purchase_order {extra}",
            params,
        )
        out["open_amount"] = round(float(row["amount"] or 0), 2) if row else 0.0
    except Exception as e:  # noqa: BLE001
        logger.warning("采购未完成金额统计失败: %s", e)
    for cond_key, cond in (
        ("overdue_count",
         "status IN ('draft','issued','in_transit') AND expected_arrival < CURDATE()"),
        ("arriving_7d_count",
         "status IN ('draft','issued','in_transit') AND expected_arrival "
         "BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 7 DAY)"),
    ):
        try:
            extra = f"{where_sql} AND {cond}" if where_sql else f"WHERE {cond}"
            row = _row(f"SELECT COUNT(*) AS cnt FROM purchase_order {extra}", params)
            out[cond_key] = int(row["cnt"]) if row else 0
        except Exception as e:  # noqa: BLE001
            logger.warning("采购%s统计失败: %s", cond_key, e)
    return out


def supplier_open_po_stats(supplier_names: list[str]) -> dict[str, dict[str, Any]]:
    """批量取供应商的未完成采购单数/金额（status ∈ draft/issued/in_transit）。"""
    if not supplier_names:
        return {}
    marks = ", ".join(["%s"] * len(supplier_names))
    try:
        rows = _rows(
            f"SELECT supplier, COUNT(*) AS cnt, "
            f"COALESCE(SUM(order_qty * unit_price),0) AS amount "
            f"FROM purchase_order "
            f"WHERE status IN ('draft','issued','in_transit') "
            f"AND supplier IN ({marks}) GROUP BY supplier",
            tuple(supplier_names),
        )
        return {
            r["supplier"]: {
                "count": int(r["cnt"]),
                "amount": round(float(r["amount"] or 0), 2),
            }
            for r in rows
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("供应商未完成采购单统计失败: %s", e)
        return {}


def supplier_score_counts(supplier_codes: list[str]) -> dict[str, int]:
    """批量取供应商的评分次数（避免 N+1）。"""
    if not supplier_codes:
        return {}
    marks = ", ".join(["%s"] * len(supplier_codes))
    try:
        rows = _rows(
            f"SELECT supplier_code, COUNT(*) AS cnt FROM supplier_score "
            f"WHERE supplier_code IN ({marks}) GROUP BY supplier_code",
            tuple(supplier_codes),
        )
        return {r["supplier_code"]: int(r["cnt"]) for r in rows}
    except Exception as e:  # noqa: BLE001
        logger.warning("供应商评分计数失败: %s", e)
        return {}


def supplier_summary(keyword: Optional[str] = None) -> dict[str, Any]:
    """供应商汇总：总数/合作中数 + 最新评分等级分布。"""
    where_sql = ""
    params: list[Any] = []
    if keyword:
        where_sql = "WHERE s.name LIKE %s OR s.supplier_code LIKE %s"
        like = f"%{keyword}%"
        params = [like, like]
    out: dict[str, Any] = {
        "total": 0, "active_count": 0, "level_counts": {}, "n_scored": 0,
    }
    try:
        row = _row(
            f"SELECT COUNT(*) AS total, COALESCE(SUM(is_active),0) AS active "
            f"FROM supplier s {where_sql}",
            params,
        )
        if row:
            out["total"] = int(row["total"] or 0)
            out["active_count"] = int(row["active"] or 0)
    except Exception as e:  # noqa: BLE001
        logger.warning("供应商汇总统计失败: %s", e)
    try:
        rows = _rows(
            "SELECT sc.level, COUNT(*) AS cnt FROM supplier_score sc "
            "INNER JOIN ("
            "  SELECT supplier_code, MAX(evaluated_at) AS max_e "
            "  FROM supplier_score GROUP BY supplier_code"
            ") l ON l.supplier_code = sc.supplier_code "
            "     AND l.max_e = sc.evaluated_at "
            "GROUP BY sc.level",
        )
        out["level_counts"] = {r["level"] or "未评级": int(r["cnt"]) for r in rows}
        out["n_scored"] = sum(out["level_counts"].values())
    except Exception as e:  # noqa: BLE001
        logger.warning("供应商等级分布统计失败: %s", e)
    return out
