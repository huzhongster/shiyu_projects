#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
⚠️ 已弃用 — 数据已从 Excel 导入替代
=====================================
实际数据现已从 20260713.xlsx (理想汽车-L9车型项目组) 导入 MySQL。
具体表名和字段映射见 skills/_shared/aps_data_access.py。

本脚本保留作为参考/新客户 mock 数据模板。
如需使用，请先更新 DDL 以匹配当前 aps_* 表结构。

原说明：
  APS 数仓建表 + Mock 数据灌注脚本 (一次性 / 可重复执行)
  ...
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from core.config_manager import get_connection  # noqa: E402

random.seed(20260711)

WORKDAYS_PER_MONTH = 22

# ── 建表 DDL (字段与 aps_data_access.py 的 SELECT 对齐) ──
DDL: dict[str, str] = {
    "aps_sales_orders": """
        CREATE TABLE aps_sales_orders (
            id            BIGINT PRIMARY KEY AUTO_INCREMENT,
            order_id      VARCHAR(32)  NOT NULL,
            customer_id   VARCHAR(32)  NOT NULL,
            product_category VARCHAR(64) NOT NULL,
            product_code  VARCHAR(64)  NOT NULL,
            order_qty     INT          NOT NULL,
            order_date    DATE         NOT NULL,
            due_date      DATE         NULL,
            is_locked     TINYINT(1)   DEFAULT 0,
            big_customer  TINYINT(1)   DEFAULT 0,
            unit_price    DECIMAL(12,2) DEFAULT 0,
            KEY idx_cust_date (customer_id, order_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 历史订单全量'
    """,
    "aps_order_changes": """
        CREATE TABLE aps_order_changes (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            change_id    VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            order_id     VARCHAR(32) NOT NULL,
            change_type  VARCHAR(16) NOT NULL COMMENT 'insert插单/change改单/cancel取消',
            change_date  DATE        NOT NULL,
            old_qty      INT         NULL,
            new_qty      INT         NULL,
            old_due_date DATE        NULL,
            new_due_date DATE        NULL,
            reason       VARCHAR(128) NULL,
            KEY idx_cust_date (customer_id, change_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 插单/改单记录'
    """,
    "aps_bom": """
        CREATE TABLE aps_bom (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            bom_id       VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            product_code VARCHAR(64) NOT NULL,
            material_code VARCHAR(64) NOT NULL,
            qty_per_unit DECIMAL(10,3) NOT NULL,
            process_route VARCHAR(128) NULL,
            lead_time_days INT DEFAULT 0,
            KEY idx_cust_prod (customer_id, product_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS BOM 物料清单'
    """,
    "aps_inventory": """
        CREATE TABLE aps_inventory (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            material_code VARCHAR(64) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            on_hand_qty  DECIMAL(14,2) NOT NULL,
            safety_stock DECIMAL(14,2) DEFAULT 0,
            warehouse    VARCHAR(32) NULL,
            snapshot_date DATE NOT NULL,
            KEY idx_cust_mat (customer_id, material_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 库存快照'
    """,
    "aps_material_intransit": """
        CREATE TABLE aps_material_intransit (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            material_code VARCHAR(64) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            intransit_qty DECIMAL(14,2) NOT NULL,
            expected_arrival DATE NULL,
            po_number    VARCHAR(32) NULL,
            supplier     VARCHAR(64) NULL,
            KEY idx_cust_mat (customer_id, material_code)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 在途物料'
    """,
    "aps_line_resources": """
        CREATE TABLE aps_line_resources (
            id            BIGINT PRIMARY KEY AUTO_INCREMENT,
            line_id       VARCHAR(32) NOT NULL,
            customer_id   VARCHAR(32) NOT NULL,
            line_name     VARCHAR(64) NOT NULL,
            product_category VARCHAR(64) NOT NULL,
            rated_capacity DECIMAL(10,2) NOT NULL COMMENT '额定产能 件/天',
            availability_pct DECIMAL(5,2) NOT NULL COMMENT '稼动率 %',
            takt_time_sec DECIMAL(8,2) NULL COMMENT '节拍 秒',
            maintenance_window VARCHAR(64) NULL,
            shift_pattern VARCHAR(32) NULL,
            KEY idx_cust (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 产线设备资源'
    """,
    "aps_labor": """
        CREATE TABLE aps_labor (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            resource_date DATE NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            line_id      VARCHAR(32) NOT NULL,
            shift        VARCHAR(16) NOT NULL,
            available_headcount INT NOT NULL,
            available_hours DECIMAL(8,2) NOT NULL,
            skill_level  VARCHAR(16) NULL,
            KEY idx_cust_date (customer_id, resource_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 工时/人力'
    """,
    "aps_tooling": """
        CREATE TABLE aps_tooling (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            tooling_id   VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            tooling_name VARCHAR(64) NOT NULL,
            product_code VARCHAR(64) NULL,
            qty_available INT DEFAULT 0,
            status       VARCHAR(16) DEFAULT 'ok',
            KEY idx_cust (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 工装'
    """,
    "aps_test_tower": """
        CREATE TABLE aps_test_tower (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            tower_id     VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            tower_name   VARCHAR(64) NOT NULL,
            daily_capacity DECIMAL(10,2) NOT NULL,
            product_category VARCHAR(64) NULL,
            availability_pct DECIMAL(5,2) DEFAULT 100,
            KEY idx_cust (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 试验塔资源'
    """,
    "aps_outsourcing": """
        CREATE TABLE aps_outsourcing (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            supplier_id  VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            product_category VARCHAR(64) NOT NULL,
            monthly_capacity DECIMAL(12,2) NOT NULL,
            lead_time_days INT DEFAULT 0,
            unit_cost    DECIMAL(12,2) DEFAULT 0,
            KEY idx_cust (customer_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 外协产能'
    """,
    "aps_anomaly_history": """
        CREATE TABLE aps_anomaly_history (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            anomaly_id   VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            anomaly_type VARCHAR(32) NOT NULL,
            occur_date   DATE NOT NULL,
            line_id      VARCHAR(32) NULL,
            impact_hours DECIMAL(8,2) DEFAULT 0,
            root_cause   VARCHAR(128) NULL,
            resolution   VARCHAR(128) NULL,
            KEY idx_cust_date (customer_id, occur_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 历史异常'
    """,
    "aps_delay_records": """
        CREATE TABLE aps_delay_records (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            delay_id     VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            order_id     VARCHAR(32) NOT NULL,
            planned_date DATE NOT NULL,
            actual_date  DATE NULL,
            delay_days   INT DEFAULT 0,
            delay_reason VARCHAR(128) NULL,
            cost_impact  DECIMAL(14,2) DEFAULT 0,
            KEY idx_cust_date (customer_id, planned_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 延期记录'
    """,
    "aps_execution_deviation": """
        CREATE TABLE aps_execution_deviation (
            id           BIGINT PRIMARY KEY AUTO_INCREMENT,
            deviation_id VARCHAR(32) NOT NULL,
            customer_id  VARCHAR(32) NOT NULL,
            plan_id      VARCHAR(32) NOT NULL,
            line_id      VARCHAR(32) NULL,
            plan_date    DATE NOT NULL,
            planned_qty  DECIMAL(12,2) NOT NULL,
            actual_qty   DECIMAL(12,2) NOT NULL,
            deviation_pct DECIMAL(6,2) DEFAULT 0,
            cause        VARCHAR(128) NULL,
            KEY idx_cust_date (customer_id, plan_date)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='APS 计划执行偏差'
    """,
}


# ── 客户业务画像 (与 APS_REGISTRY 勾稽) ──
CUSTOMER_PROFILES = {
    "demo_seating": {
        "big_customer_name": "某主机厂",
        # 品类 -> (产品编码列表, 月均基准需求, 季节振幅, 单价)
        "categories": {
            "前排座椅": {"products": ["QPZY-A1", "QPZY-B2"], "base": 2400, "amp": 0.35, "price": 850},
            "后排座椅": {"products": ["HPZY-A1", "HPZY-B2"], "base": 1800, "amp": 0.30, "price": 720},
            "头枕":     {"products": ["TZ-A1"],              "base": 3000, "amp": 0.20, "price": 120},
            "扶手":     {"products": ["FS-A1"],              "base": 1500, "amp": 0.25, "price": 95},
        },
        # 品类 -> (产线额定件/天, 稼动率%, 节拍秒)
        "lines": {
            "前排座椅": (120, 85, 240),
            "后排座椅": (100, 82, 260),
            "头枕":     (180, 88, 90),
            "扶手":     (90, 80, 150),
        },
        # 物料库 (material_code -> 中文名)
        "materials": {
            "M-GJ": "钢制骨架", "M-PM": "聚氨酯泡棉", "M-ML": "面料",
            "M-HG": "滑轨总成", "M-SL": "塑料支撑件", "M-WJ": "紧固五金",
        },
        # 每类产品用料 (product 前缀 -> [(material, qty_per_unit)])
        "bom": {
            "QPZY": [("M-GJ", 1.0), ("M-PM", 2.0), ("M-ML", 1.5), ("M-HG", 1.0), ("M-WJ", 8.0)],
            "HPZY": [("M-GJ", 1.0), ("M-PM", 1.8), ("M-ML", 1.6), ("M-WJ", 6.0)],
            "TZ":   [("M-PM", 0.5), ("M-ML", 0.3), ("M-SL", 1.0)],
            "FS":   [("M-SL", 1.0), ("M-ML", 0.2), ("M-WJ", 2.0)],
        },
        "outsourcing": {"头枕": (1200, 7, 105), "扶手": (800, 5, 82)},
        "test_tower": [],  # 座椅无试验塔瓶颈
        "reschedule_cycle": "weekly",
    },
    "demo_precision": {
        "big_customer_name": "某新能源客户",
        "categories": {
            "支架":   {"products": ["ZJ-A1", "ZJ-B2"], "base": 5000, "amp": 0.40, "price": 45},
            "连接件": {"products": ["LJJ-A1", "LJJ-B2"], "base": 8000, "amp": 0.30, "price": 22},
            "壳体":   {"products": ["KT-A1"],            "base": 2000, "amp": 0.50, "price": 260},
        },
        "lines": {
            "支架":   (260, 80, 55),
            "连接件": (420, 78, 35),
            "壳体":   (110, 75, 130),  # 壳体产线弱 + 试验塔瓶颈
        },
        "materials": {
            "M-AL": "铝型材", "M-ST": "冷轧钢卷", "M-CT": "冲压件",
            "M-BJ": "标准件", "M-TL": "涂料", "M-MF": "密封件",
        },
        "bom": {
            "ZJ":  [("M-AL", 0.8), ("M-CT", 2.0), ("M-BJ", 4.0)],
            "LJJ": [("M-ST", 0.3), ("M-CT", 1.0), ("M-BJ", 2.0)],
            "KT":  [("M-AL", 1.5), ("M-TL", 0.2), ("M-MF", 1.0), ("M-BJ", 6.0)],
        },
        "outsourcing": {"连接件": (3000, 6, 20), "支架": (1500, 8, 42)},
        # 壳体需上试验塔 (瓶颈资源)
        "test_tower": [("TW-1", "环境试验塔", 80, "壳体", 90)],
        "reschedule_cycle": "daily",
    },
}

ANOMALY_TYPES = [
    ("设备故障", "主轴轴承磨损", "更换轴承并点检"),
    ("停机", "气路压力不足", "检修空压机管路"),
    ("质量异常", "来料尺寸超差", "启动供应商 8D"),
    ("换型超时", "工装定位偏移", "重新标定夹具"),
]
DELAY_REASONS = ["物料未齐套", "上游产线阻塞", "质量返工", "紧急插单挤占", "设备突发停机"]


def _month_starts(months_back: int, ref: date) -> list[date]:
    """返回从 ref 往前 months_back 个月的每月 1 号日期 (升序)。"""
    out = []
    y, m = ref.year, ref.month
    for _ in range(months_back):
        out.append(date(y, m, 1))
        m -= 1
        if m == 0:
            y -= 1
            m = 12
    return list(reversed(out))


def _seasonal_factor(month: int, amp: float) -> float:
    """简单季节因子：Q1 淡、Q3/Q4 旺。"""
    import math
    # 峰值放在 9 月 (旺季备货)
    phase = (month - 9) / 12.0 * 2 * math.pi
    return 1.0 + amp * math.cos(phase)


def create_tables(cur, keep: bool) -> None:
    if not keep:
        # 先删除有外键无关的表 (无外键约束，顺序无所谓)
        for name in DDL:
            cur.execute(f"DROP TABLE IF EXISTS {name}")
    for name, ddl in DDL.items():
        if keep:
            cur.execute(f"SHOW TABLES LIKE '{name}'")
            if cur.fetchone():
                continue
        cur.execute(ddl)
    print(f"[OK] 建表完成 ({len(DDL)} 张){' (keep=保留已存在表)' if keep else ''}")


def seed_customer(cur, customer_id: str, ref: date) -> dict:
    prof = CUSTOMER_PROFILES[customer_id]
    stats = {}
    months = _month_starts(24, ref)  # 近 24 个月

    # ── 1) 历史订单 ──
    orders = []  # (order_id, product_code, category, qty, order_date, due_date)
    oidx = 0
    for mstart in months:
        for cat, meta in prof["categories"].items():
            season = _seasonal_factor(mstart.month, meta["amp"])
            cat_qty = int(meta["base"] * season * random.uniform(0.9, 1.1))
            # 分摊到该品类各产品
            prods = meta["products"]
            for pc in prods:
                oidx += 1
                pq = int(cat_qty / len(prods) * random.uniform(0.85, 1.15))
                oid = f"SO-{customer_id[:4].upper()}-{mstart.strftime('%y%m')}-{oidx:04d}"
                order_date = mstart + timedelta(days=random.randint(0, 5))
                due_date = order_date + timedelta(days=random.randint(30, 75))
                # 近 2 个月的订单标记为锁单 (确定性需求)；大客户随机
                is_locked = 1 if mstart >= months[-2] else 0
                big = 1 if random.random() < 0.35 else 0
                orders.append((oid, pc, cat, pq, order_date, due_date))
                cur.execute(
                    """INSERT INTO aps_sales_orders
                       (order_id, customer_id, product_category, product_code,
                        order_qty, order_date, due_date, is_locked, big_customer, unit_price)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (oid, customer_id, cat, pc, pq, order_date, due_date,
                     is_locked, big, meta["price"]),
                )
    stats["orders"] = len(orders)

    # ── 2) 插单/改单 (取最近订单做扰动) ──
    recent = [o for o in orders if o[4] >= months[-3]]
    n_chg = 0
    for i, o in enumerate(random.sample(recent, min(12, len(recent)))):
        oid, pc, cat, qty, odate, ddate = o
        ctype = random.choice(["insert", "change", "change", "insert"])
        cdate = ref - timedelta(days=random.randint(1, 20))
        if ctype == "insert":
            new_oid = f"INS-{customer_id[:4].upper()}-{cdate.strftime('%y%m%d')}-{i:02d}"
            new_qty = int(qty * random.uniform(0.3, 0.8))
            cur.execute(
                """INSERT INTO aps_order_changes
                   (change_id, customer_id, order_id, change_type, change_date,
                    old_qty, new_qty, old_due_date, new_due_date, reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (f"CHG-{i:04d}", customer_id, new_oid, "insert", cdate,
                 None, new_qty, None, ddate - timedelta(days=random.randint(0, 10)),
                 "客户紧急插单"),
            )
        else:
            new_qty = int(qty * random.uniform(1.1, 1.6))
            cur.execute(
                """INSERT INTO aps_order_changes
                   (change_id, customer_id, order_id, change_type, change_date,
                    old_qty, new_qty, old_due_date, new_due_date, reason)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (f"CHG-{i:04d}", customer_id, oid, "change", cdate,
                 qty, new_qty, ddate, ddate - timedelta(days=random.randint(3, 12)),
                 "客户上调需求"),
            )
        n_chg += 1
    stats["order_changes"] = n_chg

    # ── 3) BOM ──
    n_bom = 0
    all_products = []
    for cat, meta in prof["categories"].items():
        all_products.extend(meta["products"])
    for pc in all_products:
        prefix = pc.split("-")[0]
        for mat, qpu in prof["bom"].get(prefix, []):
            route = "下料→成型→装配→检验"
            cur.execute(
                """INSERT INTO aps_bom
                   (bom_id, customer_id, product_code, material_code,
                    qty_per_unit, process_route, lead_time_days)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (f"BOM-{n_bom:04d}", customer_id, pc, mat, qpu, route,
                 random.randint(7, 30)),
            )
            n_bom += 1
    stats["bom"] = n_bom

    # ── 4) 库存 + 5) 在途 (按物料) ──
    snap = ref
    n_inv = n_intr = 0
    for mat, name in prof["materials"].items():
        on_hand = round(random.uniform(3000, 20000), 2)
        safety = round(on_hand * random.uniform(0.08, 0.15), 2)
        cur.execute(
            """INSERT INTO aps_inventory
               (material_code, customer_id, on_hand_qty, safety_stock, warehouse, snapshot_date)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (mat, customer_id, on_hand, safety, "WH-01", snap),
        )
        n_inv += 1
        if random.random() < 0.6:
            cur.execute(
                """INSERT INTO aps_material_intransit
                   (material_code, customer_id, intransit_qty, expected_arrival, po_number, supplier)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (mat, customer_id, round(random.uniform(1000, 8000), 2),
                 ref + timedelta(days=random.randint(3, 25)),
                 f"PO-{random.randint(10000,99999)}", f"供应商-{name[:2]}"),
            )
            n_intr += 1
    stats["inventory"] = n_inv
    stats["intransit"] = n_intr

    # ── 6) 产线 + 7) 人力 + 8) 工装 ──
    n_labor = 0
    line_ids = {}
    for i, (cat, (rated, avail, takt)) in enumerate(prof["lines"].items(), 1):
        line_id = f"{customer_id[:4].upper()}-L{i}"
        line_ids[cat] = line_id
        cur.execute(
            """INSERT INTO aps_line_resources
               (line_id, customer_id, line_name, product_category, rated_capacity,
                availability_pct, takt_time_sec, maintenance_window, shift_pattern)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (line_id, customer_id, f"{cat}产线", cat, rated, avail, takt,
             "每周日 08:00-12:00", "两班"),
        )
        # 人力：最近 4 周 x 2 班
        for w in range(4):
            rdate = ref - timedelta(days=w * 7)
            for shift in ("白班", "夜班"):
                cur.execute(
                    """INSERT INTO aps_labor
                       (resource_date, customer_id, line_id, shift,
                        available_headcount, available_hours, skill_level)
                       VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (rdate, customer_id, line_id, shift,
                     random.randint(8, 16), round(random.uniform(60, 90), 1),
                     random.choice(["熟练", "普通", "熟练"])),
                )
                n_labor += 1
    stats["lines"] = len(prof["lines"])
    stats["labor"] = n_labor

    n_tool = 0
    for pc in all_products:
        cur.execute(
            """INSERT INTO aps_tooling
               (tooling_id, customer_id, tooling_name, product_code, qty_available, status)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (f"TL-{n_tool:03d}", customer_id, f"{pc}专用夹具", pc,
             random.randint(1, 4), random.choice(["ok", "ok", "ok", "维修中"])),
        )
        n_tool += 1
    stats["tooling"] = n_tool

    # ── 9) 试验塔 ──
    n_tower = 0
    for tid, tname, cap, cat, avail in prof["test_tower"]:
        cur.execute(
            """INSERT INTO aps_test_tower
               (tower_id, customer_id, tower_name, daily_capacity, product_category, availability_pct)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (tid, customer_id, tname, cap, cat, avail),
        )
        n_tower += 1
    stats["test_tower"] = n_tower

    # ── 10) 外协 ──
    n_out = 0
    for i, (cat, (mcap, lt, cost)) in enumerate(prof["outsourcing"].items(), 1):
        cur.execute(
            """INSERT INTO aps_outsourcing
               (supplier_id, customer_id, product_category, monthly_capacity, lead_time_days, unit_cost)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (f"OUT-{i:02d}", customer_id, cat, mcap, lt, cost),
        )
        n_out += 1
    stats["outsourcing"] = n_out

    # ── 11) 历史异常 ──
    n_anom = 0
    for i in range(random.randint(10, 16)):
        atype, cause, reso = random.choice(ANOMALY_TYPES)
        cat = random.choice(list(prof["lines"].keys()))
        occ = ref - timedelta(days=random.randint(5, 300))
        cur.execute(
            """INSERT INTO aps_anomaly_history
               (anomaly_id, customer_id, anomaly_type, occur_date, line_id,
                impact_hours, root_cause, resolution)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (f"AN-{i:04d}", customer_id, atype, occ, line_ids.get(cat),
             round(random.uniform(2, 24), 1), cause, reso),
        )
        n_anom += 1
    stats["anomaly"] = n_anom

    # ── 12) 延期记录 ──
    n_delay = 0
    for i, o in enumerate(random.sample(orders, min(15, len(orders)))):
        oid, pc, cat, qty, odate, ddate = o
        dd = random.randint(1, 12)
        cur.execute(
            """INSERT INTO aps_delay_records
               (delay_id, customer_id, order_id, planned_date, actual_date,
                delay_days, delay_reason, cost_impact)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (f"DL-{i:04d}", customer_id, oid, ddate, ddate + timedelta(days=dd),
             dd, random.choice(DELAY_REASONS), round(dd * random.uniform(800, 3000), 2)),
        )
        n_delay += 1
    stats["delay"] = n_delay

    # ── 13) 执行偏差 (最近 4 周，按产线/日) ──
    n_dev = 0
    for w in range(4):
        pdate = ref - timedelta(days=w * 7)
        for cat, lid in line_ids.items():
            planned = round(random.uniform(500, 2500), 0)
            actual = round(planned * random.uniform(0.75, 1.05), 0)
            dev = round((actual - planned) / planned * 100, 2) if planned else 0
            cur.execute(
                """INSERT INTO aps_execution_deviation
                   (deviation_id, customer_id, plan_id, line_id, plan_date,
                    planned_qty, actual_qty, deviation_pct, cause)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (f"DV-{w}{cat[:1]}", customer_id, f"PLAN-{pdate.strftime('%y%m%d')}",
                 lid, pdate, planned, actual, dev,
                 "" if abs(dev) < 8 else random.choice(DELAY_REASONS)),
            )
            n_dev += 1
    stats["deviation"] = n_dev

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="APS 数仓建表 + Mock 数据灌注")
    parser.add_argument("--customer", default="", help="只灌指定客户；留空=全部")
    parser.add_argument("--keep", action="store_true", help="保留已存在表，不重建")
    parser.add_argument("--ref-date", default="2026-07-11", help="参考日期 YYYY-MM-DD")
    args = parser.parse_args()

    ref = datetime.strptime(args.ref_date, "%Y-%m-%d").date()
    targets = [args.customer] if args.customer else list(CUSTOMER_PROFILES.keys())
    for c in targets:
        if c not in CUSTOMER_PROFILES:
            print(f"[ERROR] 未知客户 '{c}'，可选：{list(CUSTOMER_PROFILES.keys())}")
            sys.exit(1)

    conn = get_connection()
    try:
        cur = conn.cursor()
        create_tables(cur, keep=args.keep)
        conn.commit()
        for c in targets:
            # 幂等：先清该客户旧数据
            for name in DDL:
                cur.execute(f"DELETE FROM {name} WHERE customer_id = %s", (c,))
            st = seed_customer(cur, c, ref)
            conn.commit()
            total = sum(st.values())
            print(f"[OK] 客户 {c} 灌注完成 | 合计 {total} 行 | 明细: {st}")
        cur.close()
        print("[DONE] 全部 APS 数仓表建表 + Mock 数据灌注完成")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
