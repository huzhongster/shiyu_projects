#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生产 + 供应链新表灌数脚本（幂等，可重复执行）
=============================================
只写 production_scm 的 13 张新表（不触碰任何现有表），
数据来源（跨域握手）：
  - aps_sales_orders         → prod_order / forecast_result / delivery_risk
  - aps_material_intransit   → purchase_order
  - engine_forecast          → forecast_result（需求预测）
  - 内置模板                → employee / shift_roster / equip_maintain /
                                ecn_change+ecn_impact / supplier /
                                supplier_score / scm_event_log

幂等策略：
  - 每张表先查行数：已有数据则跳过（--force 则先清空该 13 张新表再重灌）。
  - 工单/采购单/供应商等业务主键唯一，重复执行不会产生脏数据。

用法：
  python tools/scm_seed_data.py                 # 常规灌数（空表才灌）
  python tools/scm_seed_data.py --force         # 清空 13 张新表后重灌
  python tools/scm_seed_data.py --customer lixiang_l9 --horizon 6

环境变量（可选）：
  PLC_DB_*   MySQL 连接（默认 127.0.0.1:3306 root/123456/testdb）
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger("deepagent_plc.scm_seed")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 技能层依赖统一经 core.skill_bridge（P1-5），此处只需项目根/后端包目录
for _p in [
    str(_PROJECT_ROOT),
    str(_PROJECT_ROOT / "production_scm"),
]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

from production_scm import models as scm_models  # noqa: E402
from production_scm import repo as scm_repo  # noqa: E402

DEFAULT_CUSTOMER = "lixiang_l9"

# ── 内置模板数据 ──────────────────────────────────────────────

_EMPLOYEES = [
    ("OP01", "王建国", "A班", "焊工证,装配钳工", "班组长"),
    ("OP02", "李秀兰", "A班", "焊工证", "操作员"),
    ("OP03", "张伟", "A班", "焊工证,电工证", "操作员"),
    ("OP04", "刘洋", "A班", "装配钳工", "操作员"),
    ("OP05", "陈静", "A班", "装配钳工", "操作员"),
    ("OP06", "杨帆", "A班", "电工证", "设备员"),
    ("OP07", "赵敏", "A班", "检验员", "质检员"),
    ("OP08", "孙磊", "A班", "焊工证", "操作员"),
    ("OP09", "周涛", "A班", "装配钳工", "操作员"),
    ("OP10", "吴倩", "A班", "检验员", "质检员"),
    ("OP11", "郑强", "B班", "焊工证,电工证", "班组长"),
    ("OP12", "冯丽", "B班", "焊工证", "操作员"),
    ("OP13", "蒋军", "B班", "焊工证", "操作员"),
    ("OP14", "沈晓", "B班", "装配钳工", "操作员"),
    ("OP15", "韩雪", "B班", "装配钳工", "操作员"),
    ("OP16", "秦勇", "B班", "电工证", "设备员"),
    ("OP17", "许婷", "B班", "检验员", "质检员"),
    ("OP18", "何平", "B班", "焊工证", "操作员"),
    ("OP19", "吕华", "B班", "装配钳工", "操作员"),
    ("OP20", "曹丽", "B班", "检验员", "质检员"),
]

_SUPPLIERS = [
    ("S01", "宝钢钢材贸易", "钢卷/钢材"),
    ("S02", "宁波紧固件制造", "标准紧固件"),
    ("S03", "苏州线束科技", "线束"),
    ("S04", "无锡电机精密", "调角器电机"),
    ("S05", "芜湖滑轨精工", "滑轨组件"),
    ("S06", "嘉兴蒙皮材料", "蒙皮/织布"),
    ("S07", "常州外协加工", "外协机加工"),
    ("S08", "上海包装材料", "包装材料"),
]

# 变更单模板（ecn_no, ecn_type, affected_model, title, reason, status, impacts）
_ECNS = [
    {
        "ecn_no": "ECN-2026-0001",
        "ecn_type": "工艺",
        "affected_model": "主驾驶座椅-真皮-带电动按摩",
        "title": "ST30 拧紧扭矩下限调整",
        "reason": "扭矩不足判异频繁（1010 报警率超标）",
        "status": "implemented",
        "approved_by": "生产经理-张工",
        "effective_date": "2026-07-20",
        "created_by": "工艺工程师-李工",
        "impacts": [
            {"domain": "生产", "ref_table": "device_parameter_specifications",
             "ref_id": "ST30-axis_torque_nm", "impact_desc": "扭矩下限 18→16 N·m"},
            {"domain": "质量", "ref_table": "spc_control_limits",
             "ref_id": "ST30-axis_torque_nm", "impact_desc": "控制限同步重算"},
        ],
    },
    {
        "ecn_no": "ECN-2026-0002",
        "ecn_type": "设计",
        "affected_model": "主驾驶座椅-真皮-无按摩",
        "title": "调角器加强板结构优化",
        "reason": "ST70 永久变形量超限，调角器强度不足",
        "status": "approved",
        "approved_by": "研发总监-王工",
        "effective_date": "2026-08-15",
        "created_by": "结构工程师-陈工",
        "impacts": [
            {"domain": "生产", "ref_table": "aps_bom",
             "ref_id": "M03-调角器组件", "impact_desc": "BOM 用量 +1 加强板"},
            {"domain": "供应链", "ref_table": "aps_bom",
             "ref_id": "M03-调角器组件", "impact_desc": "加强板新增采购需求"},
            {"domain": "质量", "ref_table": "device_parameter_specifications",
             "ref_id": "ST70-permanent_deformation_mm", "impact_desc": "位移上限 1.2→0.8 mm"},
        ],
    },
    {
        "ecn_no": "ECN-2026-0003",
        "ecn_type": "物料",
        "affected_model": "副驾驶座椅-织布-无按摩",
        "title": "滑轨供应商切换（S05 引入）",
        "reason": "滑轨来料合格率波动，引入第二供应商 S05",
        "status": "review",
        "approved_by": None,
        "effective_date": None,
        "created_by": "采购工程师-周工",
        "impacts": [
            {"domain": "供应链", "ref_table": "aps_material_intransit",
             "ref_id": "M06-滑轨组件", "impact_desc": "供应商配额 S05=30%"},
        ],
    },
]


def _table_count(table: str) -> int:
    rows = scm_repo._rows(f"SELECT COUNT(*) AS cnt FROM {table}")
    return int(rows[0]["cnt"]) if rows else 0


def _clear_new_tables() -> None:
    """清空 13 张新表（仅生产+供应链新表，绝不触碰现有表）。"""
    for table in scm_models.ALL_TABLES:
        scm_repo._write(f"DELETE FROM {table}")
        logger.info("清空新表: %s", table)


def _to_date(v: Any, default: date | None = None) -> date | None:
    """APS 日期字段统一转换：datetime 对象 / DATE 字符串 → date。

    APS 返回的 due_date / expected_arrival 等字段可能是
    datetime.datetime（最常见）、或 "%Y-%m-%d" 字符串；解析失败时返回 default。
    """
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return datetime.strptime(v, "%Y-%m-%d").date()
        except ValueError:
            return default
    return default


# ── 各域灌数 ─────────────────────────────────────────────────

def seed_employees() -> int:
    if _table_count("employee") > 0:
        return 0
    n = 0
    for emp_no, name, team, cert, position in _EMPLOYEES:
        scm_repo.create_employee({
            "emp_no": emp_no, "name": name, "team": team,
            "skill_cert": cert, "position": position,
            "phone": f"1380000{int(emp_no[2:]):04d}", "is_active": 1,
        })
        n += 1
    logger.info("人员主数据灌入: %d 条", n)
    return n


def seed_rosters() -> int:
    if _table_count("shift_roster") > 0:
        return 0
    n = 0
    today = datetime.now().date()
    for offset in range(-3, 4):  # 前3天~后3天 共7天
        d = (today + timedelta(days=offset)).strftime("%Y-%m-%d")
        for emp_no, _name, team, _cert, _pos in _EMPLOYEES:
            shift = "A" if team == "A班" else "B"
            scm_repo.create_roster({
                "shift_date": d, "shift": shift, "team": team,
                "line_id": "seat_rail", "emp_no": emp_no,
            })
            n += 1
    logger.info("班组排班灌入: %d 条", n)
    return n


def seed_prod_orders(customer: str) -> int:
    """从销售订单派生工单（MRP-lite：1 订单 → 1 工单 + ST00~ST90 排程）。"""
    if _table_count("prod_order") > 0:
        return 0
    from core.skill_bridge import fetch_sales_orders

    start = (datetime.now() - timedelta(days=180)).strftime("%Y-%m-%d")
    # 取数窗口覆盖未来 90 天，保证工单状态分布含 completed/in_progress/released
    end = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
    try:
        orders = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("销售订单读取失败: %s", e)
        orders = []
    if not orders:
        logger.warning("无销售订单，跳过工单灌数")
        return 0

    # 三状态分桶取样，保证演示数据含 completed / in_progress / released
    today = datetime.now().date()

    def _due_dt(o: dict) -> datetime.date | None:
        return _to_date(o.get("due_date"), default=None)

    completed = [o for o in orders if (d := _due_dt(o)) and d < today]
    in_progress = [o for o in orders if (d := _due_dt(o)) and today <= d <= today + timedelta(days=3)]
    released = [o for o in orders if (d := _due_dt(o)) and d > today + timedelta(days=3)]
    # APS 近期无订单时（如 07-05~08-05 空档），从 released 取最近 2 单模拟进行中
    simulated_in_progress: list[dict] = []
    if not in_progress and len(released) >= 2:
        simulated_in_progress = sorted(released, key=_due_dt)[:2]
    # 各桶取最近几单：已完工 3 + 进行中 2 + 待排产 5，共 10 单
    orders_sorted = (
        sorted(completed, key=_due_dt, reverse=True)[:3]
        + sorted(in_progress, key=_due_dt, reverse=True)[:2]
        + simulated_in_progress
        + sorted(released, key=_due_dt, reverse=True)[:5]
    )
    if not orders_sorted:
        logger.warning("无可用销售订单，跳过工单灌数")
        return 0

    stations = ["ST00", "ST10", "ST20", "ST30", "ST40",
                "ST50", "ST60", "ST70", "ST80", "ST90"]
    n = 0
    for idx, od in enumerate(orders_sorted, start=1):
        order_no = f"MO-{datetime.now():%Y%m%d}-{idx:03d}"
        due_dt = _due_dt(od) or (today + timedelta(days=7))
        # 模拟进行中的订单：交期压缩到今天+1/+2，保证看板有 in_progress 状态
        if od in simulated_in_progress:
            due_dt = today + timedelta(days=idx % 2 + 1)
        plan_end = (due_dt - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
        plan_start = (due_dt - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
        # 状态：已过交付日→completed；交付在即→in_progress；其余 planned
        if due_dt < today:
            status = "completed"
        elif (due_dt - today).days <= 3:
            status = "in_progress"
        else:
            status = "released"
        qty = int(od.get("order_qty") or 0)
        scm_repo.create_prod_order({
            "order_no": order_no,
            "source_order_id": od.get("order_id"),
            "product_category": od.get("product_category"),
            "product_code": od.get("product_code"),
            "qty": qty,
            "actual_qty": qty if status == "completed" else int(qty * 0.6),
            "line_id": "seat_rail",
            "priority": "urgent" if od.get("is_locked") else "normal",
            "plan_start": plan_start,
            "plan_end": plan_end,
            "status": status,
            "remark": ("由销售订单自动派生（MRP-lite）；模拟进行中（演示）"
                       if od in simulated_in_progress
                       else "由销售订单自动派生（MRP-lite）"),
        })
        # 每工位一条排程（takt 218s × qty 估算各工序窗口）
        sched = []
        base = datetime.strptime(plan_start, "%Y-%m-%d %H:%M:%S")
        for seq, st in enumerate(stations):
            dur = timedelta(seconds=max(218 * max(qty, 1), 3600))
            sched.append({
                "station": st, "seq": seq, "plan_qty": qty,
                "actual_qty": qty if status == "completed" else int(qty * 0.6),
                "plan_start": base.strftime("%Y-%m-%d %H:%M:%S"),
                "plan_end": (base + dur).strftime("%Y-%m-%d %H:%M:%S"),
            })
            base = base + dur
        scm_repo.replace_prod_schedules(order_no, sched)
        n += 1
    logger.info("生产工单灌入: %d 个（含工序排程）", n)
    return n


def seed_maintain() -> int:
    if _table_count("equip_maintain") > 0:
        return 0
    n = 0
    today = datetime.now().date()
    equip_codes = [f"EQ-R{10 * i}" for i in range(1, 10)]  # EQ-R10..EQ-R90
    types = ["保养", "点检", "保养", "维修", "点检", "保养", "点检", "保养", "点检"]
    for i, code in enumerate(equip_codes):
        plan_date = (today + timedelta(days=i - 3)).strftime("%Y-%m-%d")
        done = i < 4  # 前 4 台已完成
        scm_repo.create_maintain({
            "equip_code": code,
            "maintain_type": types[i],
            "plan_date": plan_date,
            "done_date": plan_date if done else None,
            "parts_cost": 0 if types[i] != "维修" else 850.00,
            "content": "月度保养（润滑/紧固/校准）" if types[i] != "维修"
                       else "更换伺服驱动器散热风扇",
            "status": "done" if done else "planned",
            "operator": "秦勇" if types[i] == "维修" else "杨帆",
        })
        n += 1
    logger.info("设备保养/维修灌入: %d 条", n)
    return n


def seed_ecn() -> int:
    if _table_count("ecn_change") > 0:
        return 0
    n = 0
    for ecn in _ECNS:
        scm_repo.create_ecn(ecn)
        n += 1
    logger.info("变更单灌入: %d 张（含影响面）", n)
    return n


def seed_suppliers() -> int:
    if _table_count("supplier") > 0:
        return 0
    n = 0
    for code, name, category in _SUPPLIERS:
        scm_repo.create_supplier({
            "supplier_code": code, "name": name, "category": category,
            "contact": f"{name[:2]}经理", "phone": f"1390000{int(code[1:]):04d}",
            "address": f"华东工业园区{int(code[1:])}号", "is_active": 1,
        })
        n += 1
    # 评分：最近 3 个月，质量/交付分在 82~99 区间波动
    levels = ["A", "A", "B", "A", "A", "B", "B", "C"]
    for i, (code, _name, _cat) in enumerate(_SUPPLIERS):
        q_base = 99 - i * 2  # 质量分梯度
        for m in range(3):
            period = (datetime.now().replace(day=1) - timedelta(days=30 * m)).strftime("%Y-%m")
            q = max(70, q_base - m * 3)
            d = max(70, 96 - i * 1 - m * 2)
            total = round(q * 0.6 + d * 0.4, 2)
            scm_repo.save_supplier_score({
                "supplier_code": code,
                "score_period": "monthly",
                "period_label": period,
                "quality_score": q,
                "delivery_score": d,
                "total_score": total,
                "level": levels[i],
                "evaluated_at": f"{period}-28 10:00:00",
            })
    logger.info("供应商灌入: %d 家（含 3 期评分）", n)
    return n


def seed_purchase_orders(customer: str) -> int:
    """从在途物料派生采购单（未到货部分转采购需求）。"""
    if _table_count("purchase_order") > 0:
        return 0
    from core.skill_bridge import fetch_material_intransit

    try:
        rows = fetch_material_intransit(customer)
    except Exception as e:  # noqa: BLE001
        logger.warning("在途物料读取失败: %s", e)
        rows = []
    if not rows:
        logger.warning("无在途物料，跳过采购单灌数")
        return 0

    n = 0
    today = datetime.now().date()
    for idx, row in enumerate(rows[:10], start=1):
        po_number = f"PO-{datetime.now():%Y%m%d}-{idx:03d}"
        expected_dt = _to_date(row.get("expected_arrival"), default=None)
        if expected_dt is None:
            expected_dt = today + timedelta(days=5)
        status = "received" if expected_dt < today else "in_transit"
        scm_repo.create_purchase_order({
            "po_number": po_number,
            "material_code": row.get("material_code"),
            "material_name": row.get("material_name"),
            "supplier": row.get("supplier"),
            "order_qty": row.get("order_qty") or row.get("intransit_qty") or 0,
            "received_qty": (row.get("order_qty") or 0) if status == "received" else 0,
            "unit_price": None,
            "order_date": (expected_dt - timedelta(days=7)).strftime("%Y-%m-%d"),
            "expected_arrival": expected_dt.strftime("%Y-%m-%d"),
            "actual_arrival": expected_dt.strftime("%Y-%m-%d") if status == "received" else None,
            "related_order_no": None,
            "status": status,
            "remark": "由在途物料自动派生",
        })
        n += 1
    logger.info("采购单灌入: %d 张", n)
    return n


def seed_forecast(customer: str, horizon: int) -> int:
    """跑一次需求预测并落库（与定时任务同逻辑，保证首屏有数据）。"""
    from core.skill_bridge import fetch_sales_orders
    from core.skill_bridge import forecast_demand

    if _table_count("forecast_result") > 0:
        return 0
    start = (datetime.now() - timedelta(days=365)).strftime("%Y-%m-%d")
    end = datetime.now().strftime("%Y-%m-%d")
    try:
        orders = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("销售订单读取失败: %s", e)
        orders = []
    if not orders:
        logger.warning("无销售订单，跳过预测落库")
        return 0
    locked = [o for o in orders if o.get("is_locked")]
    result = forecast_demand(orders, horizon=horizon, locked_orders=locked)
    n = 0
    calc_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for cat in result["categories"]:
        scm_repo.save_forecast_result({
            "customer": customer,
            "category": cat["category"],
            "horizon": cat["forecast_horizon"],
            "history_months": cat["history_months"],
            "history_values": cat["history_values"],
            "forecast_values": cat["forecast_values"],
            "forecast_total": cat["forecast_total"],
            "locked_floor": cat["locked_floor"],
            "method": cat["method"],
            "calculated_at": calc_at,
        })
        n += 1
    logger.info("需求预测结果落库: %d 品类", n)
    return n


def seed_delivery_risk(customer: str) -> int:
    """简单规则巡检交付风险：剩余天数≤7 高 / ≤14 中 / 其余低。"""
    from core.skill_bridge import fetch_sales_orders

    if _table_count("delivery_risk") > 0:
        return 0
    # 注意：APS 按“订单日期”过滤，交付日期普遍晚于订单日期；
    # 取 -30d~+90d 使交付日期覆盖过去+未来，风险等级才能呈现 low/medium/high 分布
    start = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    end = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
    try:
        orders = fetch_sales_orders(customer, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("销售订单读取失败: %s", e)
        orders = []
    today = datetime.now().date()
    # 本轮巡检时间点（统一固定，快照语义与调度器一致）
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for od in orders:
        if od.get("delivery_status") == "已交付":
            continue
        due_dt = _to_date(od.get("due_date"), default=None)
        if due_dt is None:
            continue
        days_left = (due_dt - today).days
        if days_left <= 7:
            level, score, reason = "high", 85, f"距交付仅 {days_left} 天"
        elif days_left <= 14:
            level, score, reason = "medium", 60, f"距交付 {days_left} 天"
        else:
            level, score, reason = "low", 20, f"距交付 {days_left} 天，正常"
        if od.get("is_locked") and level != "high":
            score = min(score + 15, 100)
            if score >= 60:
                level = "medium"
                reason = "大客户锁单订单，重点跟踪"
        scm_repo.save_delivery_risk({
            "order_id": od.get("order_id"),
            "customer_id": od.get("customer_id"),
            "product_code": od.get("product_code"),
            "due_date": due_dt.strftime("%Y-%m-%d"),
            "days_left": days_left,
            "risk_level": level,
            "risk_score": score,
            "reason": reason,
            "checked_at": checked_at,
        })
        n += 1
    logger.info("交付风险巡检落库: %d 条", n)
    return n


def seed_events() -> int:
    """灌少量供应链事件日志（模拟 MQTT 流的种子数据）。"""
    if _table_count("scm_event_log") > 0:
        return 0
    now = datetime.now()
    samples = [
        {"domain": "inventory", "event_type": "stock_level",
         "event_key": "A03", "payload": {"station": "A03", "M06_滑轨组件_stock": 120, "low_stock_alarm": False}},
        {"domain": "logistics", "event_type": "arrival",
         "event_key": "WH-2026-0001", "payload": {"logistics_no": "SF-2026-0001", "materials": ["M06-滑轨组件"]}},
        {"domain": "purchase", "event_type": "order_status",
         "event_key": "PO-DEMO", "payload": {"status": "in_transit"}},
        {"domain": "supplier", "event_type": "score",
         "event_key": "S05", "payload": {"total_score": 97.5, "level": "A"}},
        {"domain": "ecn", "event_type": "issued",
         "event_key": "ECN-2026-0001", "payload": {"status": "implemented"}},
    ]
    n = 0
    for i, s in enumerate(samples):
        scm_repo.save_scm_event({
            **s, "ts": (now - timedelta(minutes=len(samples) - i)).strftime("%Y-%m-%d %H:%M:%S"),
        })
        n += 1
    logger.info("供应链事件日志灌入: %d 条", n)
    return n


def seed_all(customer: str = DEFAULT_CUSTOMER, horizon: int = 6, force: bool = False) -> dict[str, int]:
    """执行全量灌数（幂等）。返回 {域: 写入行数}。"""
    init_result = scm_models.init_production_scm_tables()
    if not all(init_result.values()):
        logger.warning("部分新表初始化失败，灌数可能受影响: %s",
                       [t for t, ok in init_result.items() if not ok])

    if force:
        _clear_new_tables()

    stats = {
        "employee": seed_employees(),
        "shift_roster": seed_rosters(),
        "prod_order": seed_prod_orders(customer),
        "equip_maintain": seed_maintain(),
        "ecn_change": seed_ecn(),
        "supplier": seed_suppliers(),
        "purchase_order": seed_purchase_orders(customer),
        "forecast_result": seed_forecast(customer, horizon),
        "delivery_risk": seed_delivery_risk(customer),
        "scm_event_log": seed_events(),
    }
    logger.info("灌数完成: %s", stats)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="生产+供应链新表灌数（幂等）")
    parser.add_argument("--force", action="store_true", help="清空 13 张新表后重灌")
    parser.add_argument("--customer", default=DEFAULT_CUSTOMER, help="客户标识")
    parser.add_argument("--horizon", type=int, default=6, help="预测展望月数")
    args = parser.parse_args()
    seed_all(customer=args.customer, horizon=args.horizon, force=args.force)


if __name__ == "__main__":
    main()
