#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
APS 数据访问适配器 (L1 数据层 — 唯一接触 DB 的模块)
======================================================
5 个 APS 技能的引擎层 (L2) **不直接连数据库**；所有数仓读取集中在此，
沿用现有约定：
  - 通过 core.config_manager.get_connection(name) 获取 pymysql 连接；
  - 参数化 %s 查询，防 SQL 注入；
  - 列名由 cur.description 提取，返回 list-of-dict；
  - 每客户可指定命名 DB 配置 (db_config_name)，实现多客户数据源隔离。

数仓表 (数据源: 20260713.xlsx, 客户: 理想汽车-L9车型项目组)：
  aps_sales_orders        历史订单全量 (客户订单半年)
  aps_order_changes       插单/改单记录 (订单变更记录)
  aps_bom                 BOM 物料清单
  aps_inventory           库存
  aps_material_intransit  在途物料
  aps_line_resources      产线资源
  aps_labor_hours         工时/人力
  aps_outsourcing         外协产能
  aps_anomaly_history     历史异常
  aps_motor_noise_test    电机噪音检测
"""

from __future__ import annotations

import os
import sys
from typing import Any

# 确保项目根目录在 sys.path 中，以便导入 core.config_manager
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from core.config_manager import get_connection  # noqa: E402


def query(
    sql: str,
    params: tuple | list | None = None,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """执行参数化查询，返回 list-of-dict。

    Args:
        sql: 含 %s 占位符的 SQL。
        params: 占位符实参。
        db_config_name: 命名 DB 配置 (对应某客户的独立数据源)；None=默认。
    """
    conn = get_connection(db_config_name)
    try:
        cur = conn.cursor()
        cur.execute(sql, params or ())
        columns = [d[0] for d in cur.description]
        rows = [dict(zip(columns, row)) for row in cur.fetchall()]
        cur.close()
        return rows
    finally:
        conn.close()


# ── 各数仓表的读取封装 ──
# 说明：这些方法是引擎层唯一的取数入口。
# 函数签名保持向后兼容，customer_id 参数保留但新表无此字段时忽略。


def fetch_sales_orders(
    customer_id: str,
    start_date: str,
    end_date: str,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """历史订单全量。映射到 aps_sales_orders (客户订单半年)。
    向后兼容旧别名: order_id, customer_id, product_category, product_code,
    order_qty, order_date, due_date, is_locked, big_customer, unit_price."""
    sql = """
        SELECT `订单编号` AS order_id,
               `客户名称` AS customer_id,
               `产品名称` AS product_category,
               `产品SKU` AS product_code,
               `订单数量` AS order_qty,
               `订单日期` AS order_date,
               `交付日期` AS due_date,
               CASE WHEN `交付状态` = '已交付' THEN 1 ELSE 0 END AS is_locked,
               1 AS big_customer,
               `单价` AS unit_price,
               'normal' AS priority,
               `座椅位置` AS seat_position,
               `蒙皮材质` AS cover_material,
               `是否带按摩功能` AS has_massage,
               `订单金额` AS order_amount,
               `交付状态` AS delivery_status,
               `备注` AS remark
        FROM aps_sales_orders
        WHERE `订单日期` >= %s AND `订单日期` <= %s
    """
    return query(sql, (start_date, end_date), db_config_name)


def fetch_order_changes(
    customer_id: str,
    start_date: str,
    end_date: str,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """插单/改单记录。映射到 aps_order_changes (订单变更记录)。
    向后兼容旧别名: change_id, order_id, change_type, change_date,
    old_qty, new_qty, old_due_date, new_due_date, reason."""
    sql = """
        SELECT `变更单号` AS change_id,
               `订单编号` AS order_id,
               %s AS customer_id,
               `变更类型` AS change_type,
               `变更时间` AS change_date,
               CAST(NULL AS SIGNED) AS old_qty,
               CAST(NULL AS SIGNED) AS new_qty,
               CAST(NULL AS DATE) AS old_due_date,
               CAST(NULL AS DATE) AS new_due_date,
               `变更原因` AS reason,
               `变更前内容` AS old_content,
               `变更后内容` AS new_content,
               `操作人` AS operator,
               `审批状态` AS approval_status
        FROM aps_order_changes
        WHERE `变更时间` >= %s AND `变更时间` <= %s
    """
    return query(sql, (customer_id, start_date, end_date), db_config_name)


def fetch_bom(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """BOM 物料清单。映射到 aps_bom。
    向后兼容旧别名: bom_id, product_code, material_code, qty_per_unit,
    process_route, lead_time_days."""
    sql = """
        SELECT `行号` AS bom_id,
               `所属产品` AS product_code,
               `物料编码` AS material_code,
               `单台用量` AS qty_per_unit,
               `物料层级` AS process_route,
               CAST(NULL AS SIGNED) AS lead_time_days,
               `物料名称` AS material_name,
               `规格型号` AS spec,
               `座椅位置` AS seat_position,
               `蒙皮材质` AS cover_material,
               `是否带按摩` AS has_massage,
               `单位` AS unit,
               `物料单价` AS unit_price,
               `物料总价` AS total_price,
               `备注` AS remark
        FROM aps_bom
    """
    return query(sql, None, db_config_name)


def fetch_inventory(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """库存。映射到 aps_inventory。
    向后兼容旧别名: material_code, on_hand_qty, safety_stock, warehouse, snapshot_date."""
    sql = """
        SELECT `物料编码` AS material_code,
               `期末库存` AS on_hand_qty,
               `安全库存` AS safety_stock,
               `存放库位` AS warehouse,
               CAST(NULL AS DATE) AS snapshot_date,
               `物料名称` AS material_name,
               `规格型号` AS spec,
               `库存单位` AS unit,
               `期初库存` AS opening_qty,
               `本期入库` AS inbound_qty,
               `本期出库` AS outbound_qty,
               `库存状态` AS status,
               `备注` AS remark
        FROM aps_inventory
    """
    return query(sql, None, db_config_name)


def fetch_material_intransit(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """在途物料。映射到 aps_material_intransit。
    向后兼容旧别名: material_code, intransit_qty, expected_arrival, po_number, supplier."""
    sql = """
        SELECT `物料编码` AS material_code,
               `在途数量` AS intransit_qty,
               `预计到货日期` AS expected_arrival,
               `在途单号` AS po_number,
               `供应商` AS supplier,
               `物料名称` AS material_name,
               `规格型号` AS spec,
               `采购单位` AS unit,
               `采购数量` AS order_qty,
               `运输方式` AS transport_mode,
               `物流单号` AS logistics_no,
               `发货日期` AS ship_date,
               `入库状态` AS status,
               `备注` AS remark
        FROM aps_material_intransit
    """
    return query(sql, None, db_config_name)


def fetch_line_resources(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """产线资源。映射到 aps_line_resources (产线资源表1)。
    向后兼容旧别名: line_id, line_name, product_category, rated_capacity,
    availability_pct, takt_time_sec, maintenance_window, shift_pattern.

    注: 20260713_2.xlsx 新增 `适配产品SKU` 字段（每条产线描述可适配的 SKU 列表文本），
    同步新增 adapt_product_sku 返回字段；product_category 改用 `产线类型` 映射
    (原 `适配产品型号` 列不存在，为错误引用)。
    """
    sql = """
        SELECT `产线编码` AS line_id,
               `产线名称` AS line_name,
               `产线类型` AS product_category,
               `设计产能` AS rated_capacity,
               `稼动率` AS availability_pct,
               CASE WHEN `设计产能` > 0
                    THEN (`日开机时间` * 3600.0) / `设计产能`
                    ELSE 0 END AS takt_time_sec,
               CAST(NULL AS CHAR(200)) AS maintenance_window,
               `班次类型` AS shift_pattern,
               `所属车间` AS workshop,
               `产线类型` AS line_type,
               `实际产能` AS actual_capacity,
               `产能单位` AS capacity_unit,
               `设备总数` AS equipment_count,
               `操作人员数量` AS operator_count,
               `日开机时间` AS daily_runtime,
               `日停机时间` AS daily_downtime,
               `生产状态` AS status,
               `负责人` AS manager,
               `联系电话` AS phone,
               `适配产品SKU` AS adapt_product_sku,
               `备注` AS remark
        FROM aps_line_resources
    """
    return query(sql, None, db_config_name)


def fetch_labor(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """工时/人力。映射到 aps_labor_hours (人力工时表)，按产线+日期+班次聚合。
    向后兼容旧别名: resource_date, line_id, shift, available_headcount,
    available_hours, skill_level."""
    sql = """
        SELECT `日期` AS resource_date,
               `产线名称` AS line_id,
               `班次` AS shift,
               COUNT(DISTINCT `工号`) AS available_headcount,
               SUM(`实际工时`) AS available_hours,
               '中级' AS skill_level
        FROM aps_labor_hours
        GROUP BY `日期`, `产线名称`, `班次`
    """
    return query(sql, None, db_config_name)


def fetch_tooling(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """工装。当前数据源无工装表，返回空列表（保持向后兼容）。"""
    return []


def fetch_test_tower(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """试验塔资源。当前数据源无试验塔表，返回空列表（保持向后兼容）。"""
    return []


def fetch_outsourcing(customer_id: str, db_config_name: str | None = None) -> list[dict[str, Any]]:
    """外协产能。映射到 aps_outsourcing (外协产能表)。
    向后兼容旧别名: supplier_id, product_category, monthly_capacity,
    lead_time_days, unit_cost."""
    sql = """
        SELECT `外协供应商` AS supplier_id,
               `产品名称` AS product_category,
               `外协数量` AS monthly_capacity,
               `交付周期(天)` AS lead_time_days,
               `外协单价` AS unit_cost,
               `外协单号` AS order_id,
               `外协类型` AS outsourc_type,
               `外协产品SKU` AS product_sku,
               `座椅位置` AS seat_position,
               `蒙皮材质` AS cover_material,
               `是否带按摩功能` AS has_massage,
               `单位` AS unit,
               `外协总金额` AS total_amount,
               `计划交付日期` AS planned_delivery,
               `实际交付日期` AS actual_delivery,
               `交付状态` AS delivery_status,
               `质检状态` AS quality_status,
               `外协负责人` AS manager,
               `联系电话` AS phone,
               `备注` AS remark
        FROM aps_outsourcing
    """
    return query(sql, None, db_config_name)


def fetch_anomaly_history(
    customer_id: str,
    start_date: str,
    end_date: str,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """历史异常。映射到 aps_anomaly_history (异常情况)。
    向后兼容旧别名: anomaly_id, anomaly_type, occur_date, line_id,
    impact_hours, root_cause, resolution."""
    sql = """
        SELECT `异常单号` AS anomaly_id,
               `异常类型` AS anomaly_type,
               `异常发生时间` AS occur_date,
               `异常发生环节` AS line_id,
               `影响数量` AS impact_hours,
               `原因分析` AS root_cause,
               `处理措施` AS resolution,
               `关联单据类型` AS ref_doc_type,
               `关联单据编号` AS ref_doc_no,
               `异常描述` AS description,
               `处理状态` AS status,
               `责任人` AS responsible,
               `处理完成时间` AS resolved_time,
               `影响金额(元)` AS impact_amount,
               `备注` AS remark
        FROM aps_anomaly_history
        WHERE `异常发生时间` >= %s AND `异常发生时间` <= %s
    """
    return query(sql, (start_date, end_date), db_config_name)


def fetch_delay_records(
    customer_id: str,
    start_date: str,
    end_date: str,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """延期记录。从订单变更记录中筛选交付日期变更。
    向后兼容旧别名: delay_id, order_id, planned_date, actual_date,
    delay_days, delay_reason, cost_impact."""
    sql = """
        SELECT `变更单号` AS delay_id,
               `订单编号` AS order_id,
               `变更时间` AS planned_date,
               CAST(NULL AS DATE) AS actual_date,
               CAST(NULL AS SIGNED) AS delay_days,
               `变更原因` AS delay_reason,
               CAST(NULL AS DECIMAL(12,2)) AS cost_impact,
               `变更前内容` AS old_content,
               `变更后内容` AS new_content,
               `操作人` AS operator,
               `审批状态` AS approval_status
        FROM aps_order_changes
        WHERE `变更类型` = '交付日期变更'
          AND `变更时间` >= %s AND `变更时间` <= %s
    """
    return query(sql, (start_date, end_date), db_config_name)


def fetch_execution_deviation(
    customer_id: str,
    start_date: str,
    end_date: str,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """计划执行偏差。当前数据源无独立偏差表，返回空列表（保持向后兼容）。"""
    return []


def fetch_motor_noise_test(
    start_date: str | None = None,
    end_date: str | None = None,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """电机噪音检测。映射到 aps_motor_noise_test (电机噪音检测表)。新增表。"""
    if start_date and end_date:
        sql = """
            SELECT `检测日期` AS test_date, `检测工位` AS test_station,
                   `设备编号` AS equipment_id, `设备名称` AS equipment_name,
                   `所属产线` AS line_name, `产品SKU` AS product_sku,
                   `产品名称` AS product_name, `计划检测数量` AS planned_qty,
                   `实际检测数量` AS actual_qty, `合格数量` AS pass_qty,
                   `不合格数量` AS fail_qty, `合格率` AS pass_rate,
                   `单台检测工时(分钟)` AS unit_test_minutes,
                   `总工时消耗(分钟)` AS total_test_minutes,
                   `操作人` AS operator, `备注` AS remark
            FROM aps_motor_noise_test
            WHERE `检测日期` >= %s AND `检测日期` <= %s
        """
        return query(sql, (start_date, end_date), db_config_name)
    else:
        sql = """
            SELECT `检测日期` AS test_date, `检测工位` AS test_station,
                   `设备编号` AS equipment_id, `设备名称` AS equipment_name,
                   `所属产线` AS line_name, `产品SKU` AS product_sku,
                   `产品名称` AS product_name, `计划检测数量` AS planned_qty,
                   `实际检测数量` AS actual_qty, `合格数量` AS pass_qty,
                   `不合格数量` AS fail_qty, `合格率` AS pass_rate,
                   `单台检测工时(分钟)` AS unit_test_minutes,
                   `总工时消耗(分钟)` AS total_test_minutes,
                   `操作人` AS operator, `备注` AS remark
            FROM aps_motor_noise_test
        """
        return query(sql, None, db_config_name)


def fetch_downtime_events(
    start_ts: str,
    end_ts: str,
    machine_id: str | None = None,
    include_ongoing: bool = True,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """停机事件。映射到 oee_downtime_events (OEE 停机事件表)。

    供 downtime-monitor 技能使用：取观察窗口内新发生的停机事件，
    以及仍在进行中的停机 (end_time IS NULL，无论何时开始)。
    排除计划内停机 (is_planned=1)。

    Args:
        start_ts: 窗口起始 'YYYY-MM-DD HH:MM:SS'。
        end_ts: 窗口结束。
        machine_id: 可选，仅查指定设备/产线。
        include_ongoing: 是否包含窗口外开始但仍进行中的停机。
    """
    conds = ["(is_planned IS NULL OR is_planned = 0)"]
    params: list[Any] = []
    if include_ongoing:
        conds.append("((start_time >= %s AND start_time <= %s) OR end_time IS NULL)")
        params += [start_ts, end_ts]
    else:
        conds.append("start_time >= %s AND start_time <= %s")
        params += [start_ts, end_ts]
    if machine_id:
        conds.append("machine_id = %s")
        params.append(machine_id)
    sql = f"""
        SELECT id, machine_id, shift_date, shift_name,
               start_time, end_time, duration_min,
               downtime_category, reason_code, reason_detail,
               affected_component, is_planned
        FROM oee_downtime_events
        WHERE {' AND '.join(conds)}
        ORDER BY start_time
    """
    return query(sql, params, db_config_name)


def fetch_shift_downtime_stats(
    shift_date: str,
    machine_id: str | None = None,
    db_config_name: str | None = None,
) -> list[dict[str, Any]]:
    """按班次聚合当日累计停机时长 (排除计划内停机)。

    Returns:
        每设备每班次一行: machine_id, shift_date, shift_name,
        total_downtime_min, n_events。
    """
    conds = ["shift_date = %s", "(is_planned IS NULL OR is_planned = 0)"]
    params: list[Any] = [shift_date]
    if machine_id:
        conds.append("machine_id = %s")
        params.append(machine_id)
    sql = f"""
        SELECT machine_id, shift_date, shift_name,
               SUM(duration_min) AS total_downtime_min,
               COUNT(*) AS n_events
        FROM oee_downtime_events
        WHERE {' AND '.join(conds)}
        GROUP BY machine_id, shift_date, shift_name
    """
    return query(sql, params, db_config_name)
