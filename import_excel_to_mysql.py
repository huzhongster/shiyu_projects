#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Excel → MySQL 全量导入脚本
1. 删除所有 aps_ 开头的表
2. 读取 20260713.xlsx 的每个 sheet
3. 根据数据自动推断字段类型创建表
4. 导入所有数据
"""

import sys
import os
import re
import datetime
from decimal import Decimal

# 加项目根目录
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import openpyxl
import pymysql

# ── MySQL 连接配置 ──
MYSQL_HOST = os.getenv("PLC_DB_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("PLC_DB_PORT", "3306"))
MYSQL_USER = os.getenv("PLC_DB_USER", "root")
MYSQL_PASSWORD = os.getenv("PLC_DB_PASSWORD", "123456")
MYSQL_DB = os.getenv("PLC_DB_NAME", "testdb")

EXCEL_FILE = os.path.join(os.path.dirname(__file__), "20260713.xlsx")


def get_conn():
    return pymysql.connect(
        host=MYSQL_HOST, port=MYSQL_PORT, user=MYSQL_USER,
        password=MYSQL_PASSWORD, database=MYSQL_DB,
        charset="utf8mb4", autocommit=False,
    )


# ── Sheet → 表名 映射 ──
SHEET_TABLE_MAP = {
    "表格_20260713": None,  # skip
    "客户订单半年": "aps_sales_orders",
    "订单变更记录": "aps_order_changes",
    "BOM": "aps_bom",
    "库存": "aps_inventory",
    "在途物料表": "aps_material_intransit",
    "人力工时表": "aps_labor_hours",
    "产线资源表1": "aps_line_resources",
    "电机噪音检测表": "aps_motor_noise_test",
    "外协产能表": "aps_outsourcing",
    "异常情况": "aps_anomaly_history",
}

# ── 人力工时表：Excel header 全部是"工时记录单号"，手动指定 ──
LABOR_HEADERS = [
    "工时记录单号", "关联订单编号", "工序编号", "工序名称", "产线名称",
    "物料编码", "座椅位置", "工位", "蒙皮材质", "是否带按摩功能",
    "工号", "姓名", "工种", "日期", "班次",
    "实际工时", "标准工时", "加班工时", "时薪", "工时费用",
    "计划产量", "实际产量", "不良数", "效率", "备注",
]


def clean_value(val):
    """清理 Excel 单元格值"""
    if val is None:
        return None
    if isinstance(val, str):
        val = val.strip().lstrip("\ufeff").strip()
        if val in ("", "#VALUE!", "#REF!", "#N/A", "None"):
            return None
    if isinstance(val, datetime.datetime):
        return val
    if isinstance(val, float):
        if val != val:  # NaN
            return None
    return val


def infer_mysql_type(val):
    """根据 Python 值推断 MySQL 列类型"""
    if val is None:
        return "VARCHAR(500)"
    if isinstance(val, datetime.datetime):
        return "DATETIME"
    if isinstance(val, datetime.date):
        return "DATE"
    if isinstance(val, bool):
        return "TINYINT(1)"
    if isinstance(val, int):
        return "BIGINT"
    if isinstance(val, float):
        s = str(val)
        if "." in s and len(s.split(".")[1]) <= 2:
            return "DECIMAL(18,2)"
        return "DOUBLE"
    if isinstance(val, Decimal):
        return "DECIMAL(18,2)"
    if isinstance(val, str):
        # 检查是否是百分比
        if val.endswith("%"):
            try:
                float(val[:-1])
                return "DECIMAL(10,4)"
            except ValueError:
                pass
        # 检查是否是纯数字
        try:
            int(val)
            return "BIGINT"
        except ValueError:
            pass
        try:
            float(val)
            return "DOUBLE"
        except ValueError:
            pass
        if len(val) > 500:
            return "TEXT"
        return "VARCHAR(500)"
    return "VARCHAR(500)"


def normalize_col_name(name: str) -> str:
    """将中文列名转为安全的 MySQL 列名（保留中文作为字段名，用反引号包裹）"""
    name = name.strip().lstrip("\ufeff").strip()
    if not name or name.lower() == "none":
        return None
    return name


def get_sheet_headers(ws, sheet_name: str):
    """获取 sheet 的真实表头，返回 (headers_list, skip_row2)"""
    if sheet_name == "人力工时表":
        return LABOR_HEADERS, False

    # 读取第一行
    first_row = [clean_value(c.value) for c in next(ws.iter_rows(min_row=1, max_row=1))]

    # 第二行
    second_row = []
    for c in next(ws.iter_rows(min_row=2, max_row=2)):
        second_row.append(clean_value(c.value))

    # 判断第二行是否是重复表头
    is_dup = False
    if len(first_row) > 0 and len(second_row) > 0:
        # 如果第二行第一列与第一行第一列相同（或带 BOM 的相同）
        h0 = str(first_row[0]).lstrip("\ufeff") if first_row[0] else ""
        s0 = str(second_row[0]).lstrip("\ufeff") if second_row[0] else ""
        if h0 == s0:
            is_dup = True

    return first_row, is_dup


def read_sheet_data(ws, sheet_name: str, headers: list, skip_row2: bool):
    """读取 sheet 数据行"""
    rows = []
    start_row = 3 if skip_row2 else 2

    for row in ws.iter_rows(min_row=start_row, values_only=True):
        values = [clean_value(v) for v in row]
        # 跳过全 None 行
        if all(v is None for v in values):
            continue
        # 截取到有效 header 数量
        values = values[:len(headers)]
        # 补齐
        while len(values) < len(headers):
            values.append(None)
        rows.append(values)
    return rows


def drop_all_aps_tables(conn):
    """删除所有 aps_ 开头的表"""
    cur = conn.cursor()
    cur.execute("SHOW TABLES")
    tables = [r[0] for r in cur.fetchall() if r[0].startswith("aps_")]
    cur.close()

    if not tables:
        print("📭 没有 aps_ 开头的表，无需删除")
        return

    # 先关闭外键检查
    cur = conn.cursor()
    cur.execute("SET FOREIGN_KEY_CHECKS = 0")
    for tbl in tables:
        try:
            cur.execute(f"DROP TABLE IF EXISTS `{tbl}`")
            print(f"  🗑️  已删除: {tbl}")
        except Exception as e:
            print(f"  ⚠️ 删除 {tbl} 失败: {e}")
    cur.execute("SET FOREIGN_KEY_CHECKS = 1")
    conn.commit()
    cur.close()
    print(f"✅ 共删除 {len(tables)} 张表\n")


# 类型宽度排名 (数字越小越窄)
_TYPE_RANK = {"BIGINT": 0, "DOUBLE": 1, "DECIMAL(18,2)": 1, "DATE": 2, "DATETIME": 3, "VARCHAR(500)": 4, "TEXT": 5}


def _wider_type(t1: str, t2: str) -> str:
    """返回能兼容两个值的更宽类型"""
    return t1 if _TYPE_RANK.get(t1, 5) >= _TYPE_RANK.get(t2, 5) else t2


def create_table_from_data(conn, table_name: str, headers: list, all_rows: list):
    """根据全部数据推断字段类型并建表"""
    col_types = []
    for col_idx, header in enumerate(headers):
        if header is None:
            col_types.append(None)
            continue
        # 扫描所有行确定最宽类型 (从最窄 BIGINT 开始)
        best_type = "BIGINT"
        has_value = False
        for row in all_rows:
            if col_idx >= len(row):
                continue
            v = row[col_idx]
            if v is None:
                continue
            has_value = True
            t = infer_mysql_type(v)
            best_type = _wider_type(best_type, t)
            if best_type == "TEXT":
                break

        if not has_value:
            best_type = "VARCHAR(500)"
        col_types.append(best_type)

    # 构建 CREATE TABLE SQL
    col_defs = []
    effective_headers = []
    effective_types = []
    for i, (h, t) in enumerate(zip(headers, col_types)):
        if h is None:
            continue
        effective_headers.append(h)
        effective_types.append(t)
        col_defs.append(f"  `{h}` {t}")

    col_defs.append("  `id` BIGINT AUTO_INCREMENT PRIMARY KEY")

    sql = f"CREATE TABLE `{table_name}` (\n" + ",\n".join(col_defs) + "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"

    cur = conn.cursor()
    cur.execute(f"DROP TABLE IF EXISTS `{table_name}`")
    cur.execute(sql)
    conn.commit()
    cur.close()

    print(f"  📋 建表 {table_name}: {len(effective_headers)} 个字段")
    for h, t in zip(effective_headers, effective_types):
        print(f"      `{h}` {t}")

    return effective_headers


def insert_data(conn, table_name: str, headers: list, all_rows: list):
    """批量插入数据"""
    if not all_rows:
        print(f"  ⚠️  {table_name}: 无数据行，跳过插入")
        return

    placeholders = ", ".join(["%s"] * len(headers))
    col_names = ", ".join(f"`{h}`" for h in headers)
    sql = f"INSERT INTO `{table_name}` ({col_names}) VALUES ({placeholders})"

    cur = conn.cursor()
    total = 0
    batch = []
    for row in all_rows:
        vals = []
        for i in range(len(headers)):
            v = row[i] if i < len(row) else None
            vals.append(v)
        batch.append(vals)
        if len(batch) >= 200:
            cur.executemany(sql, batch)
            total += len(batch)
            batch = []

    if batch:
        cur.executemany(sql, batch)
        total += len(batch)

    conn.commit()
    cur.close()
    print(f"  ✅ 插入 {total} 条记录到 {table_name}")


def main():
    print("=" * 70)
    print("  Excel → MySQL 全量导入")
    print(f"  数据库: {MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}")
    print("=" * 70)

    # 1. 连接并删除旧表
    conn = get_conn()
    try:
        print("\n📌 Step 1: 删除所有 aps_ 开头的旧表...")
        drop_all_aps_tables(conn)
    except Exception as e:
        print(f"❌ 连接/删表失败: {e}")
        sys.exit(1)

    # 2. 读取 Excel
    wb = openpyxl.load_workbook(EXCEL_FILE, read_only=False, data_only=True)

    for sheet_name, table_name in SHEET_TABLE_MAP.items():
        if table_name is None:
            print(f"\n📄 Sheet: {sheet_name} → 跳过（概览页）")
            continue

        print(f"\n📄 Sheet: {sheet_name} → 表: {table_name}")
        ws = wb[sheet_name]

        # 获取表头
        headers_raw, skip_row2 = get_sheet_headers(ws, sheet_name)
        headers = []
        for h in headers_raw:
            nh = normalize_col_name(str(h) if h else "")
            if nh is None:
                break  # None 开始的列全部丢弃
            headers.append(nh)

        if not headers:
            print(f"  ⚠️  无有效表头，跳过")
            continue

        print(f"  表头 ({len(headers)}): {headers[:8]}...")

        # 读取数据
        all_rows = read_sheet_data(ws, sheet_name, headers, skip_row2)
        print(f"  数据行: {len(all_rows)}")

        # 建表
        effective_headers = create_table_from_data(conn, table_name, headers, all_rows)

        # 插入数据
        insert_data(conn, table_name, effective_headers, all_rows)

    wb.close()
    conn.close()

    print("\n" + "=" * 70)
    print("  ✅ 全部完成！")
    print("=" * 70)


if __name__ == "__main__":
    main()
