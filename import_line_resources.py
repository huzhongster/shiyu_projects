#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单独导入「产线资源表」→ aps_line_resources 表
1. 删除旧表 aps_line_resources
2. 从 20260713_2.xlsx 读取「产线资源表」sheet
3. 自动建表并插入全部数据
"""

import sys
import os
import datetime
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import openpyxl
import pymysql

# ── MySQL 连接配置 ──
MYSQL_HOST = os.getenv("PLC_DB_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("PLC_DB_PORT", "3306"))
MYSQL_USER = os.getenv("PLC_DB_USER", "root")
MYSQL_PASSWORD = os.getenv("PLC_DB_PASSWORD", "123456")
MYSQL_DB = os.getenv("PLC_DB_NAME", "testdb")

EXCEL_FILE = os.path.join(os.path.dirname(__file__), "20260713_2.xlsx")
SHEET_NAME = "产线资源表"
TABLE_NAME = "aps_line_resources"


def get_conn():
    return pymysql.connect(
        host=MYSQL_HOST, port=MYSQL_PORT, user=MYSQL_USER,
        password=MYSQL_PASSWORD, database=MYSQL_DB,
        charset="utf8mb4", autocommit=False,
    )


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
        if val.endswith("%"):
            try:
                float(val[:-1])
                return "DECIMAL(10,4)"
            except ValueError:
                pass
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


_TYPE_RANK = {"BIGINT": 0, "DOUBLE": 1, "DECIMAL(18,2)": 1, "DATE": 2, "DATETIME": 3, "VARCHAR(500)": 4, "TEXT": 5}


def _wider_type(t1: str, t2: str) -> str:
    return t1 if _TYPE_RANK.get(t1, 5) >= _TYPE_RANK.get(t2, 5) else t2


def main():
    print("=" * 70)
    print(f"  产线资源表 → {TABLE_NAME} 导入")
    print(f"  数据库: {MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}")
    print(f"  文件: {EXCEL_FILE}")
    print("=" * 70)

    conn = get_conn()

    # ── Step 1: 删除旧表 ──
    print(f"\n📌 Step 1: 删除旧表 {TABLE_NAME}...")
    cur = conn.cursor()
    cur.execute("SET FOREIGN_KEY_CHECKS = 0")
    cur.execute(f"DROP TABLE IF EXISTS `{TABLE_NAME}`")
    cur.execute("SET FOREIGN_KEY_CHECKS = 1")
    conn.commit()
    cur.close()
    print(f"  🗑️  已删除: {TABLE_NAME}")

    # ── Step 2: 读取 Excel ──
    print(f"\n📌 Step 2: 读取 Excel sheet「{SHEET_NAME}」...")
    wb = openpyxl.load_workbook(EXCEL_FILE, read_only=False, data_only=True)
    ws = wb[SHEET_NAME]

    # 读取第一行作为表头
    first_row = [clean_value(c.value) for c in next(ws.iter_rows(min_row=1, max_row=1))]
    headers = []
    for h in first_row:
        if h is None:
            break  # None 开始的列全部丢弃
        headers.append(str(h).strip())

    # 丢弃末尾空列（列名是 None 的）
    print(f"  表头 ({len(headers)}): {headers}")

    # 读取数据行（从第2行开始）
    all_rows = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        values = [clean_value(v) for v in row]
        if all(v is None for v in values):
            continue
        values = values[:len(headers)]
        while len(values) < len(headers):
            values.append(None)
        all_rows.append(values)

    wb.close()
    print(f"  数据行: {len(all_rows)}")

    # ── Step 3: 推断字段类型并建表 ──
    print(f"\n📌 Step 3: 推断字段类型并建表 {TABLE_NAME}...")
    col_types = []
    for col_idx, header in enumerate(headers):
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

    col_defs = []
    for h, t in zip(headers, col_types):
        col_defs.append(f"  `{h}` {t}")
    col_defs.append("  `id` BIGINT AUTO_INCREMENT PRIMARY KEY")

    sql = f"CREATE TABLE `{TABLE_NAME}` (\n" + ",\n".join(col_defs) + "\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"

    cur = conn.cursor()
    cur.execute(f"DROP TABLE IF EXISTS `{TABLE_NAME}`")
    cur.execute(sql)
    conn.commit()
    cur.close()

    print(f"  📋 建表完成: {len(headers)} 个字段")
    for h, t in zip(headers, col_types):
        print(f"      `{h}` {t}")

    # ── Step 4: 插入数据 ──
    print(f"\n📌 Step 4: 插入数据...")
    if not all_rows:
        print("  ⚠️  无数据行，跳过插入")
    else:
        placeholders = ", ".join(["%s"] * len(headers))
        col_names = ", ".join(f"`{h}`" for h in headers)
        insert_sql = f"INSERT INTO `{TABLE_NAME}` ({col_names}) VALUES ({placeholders})"

        cur = conn.cursor()
        total = 0
        batch = []
        for row in all_rows:
            vals = [row[i] if i < len(row) else None for i in range(len(headers))]
            batch.append(vals)
            if len(batch) >= 200:
                cur.executemany(insert_sql, batch)
                total += len(batch)
                batch = []
        if batch:
            cur.executemany(insert_sql, batch)
            total += len(batch)
        conn.commit()
        cur.close()
        print(f"  ✅ 插入 {total} 条记录到 {TABLE_NAME}")

    conn.close()
    print("\n" + "=" * 70)
    print("  ✅ 产线资源表导入完成！")
    print("=" * 70)


if __name__ == "__main__":
    main()
