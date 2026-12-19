"""TDengine 查询（读数 / 取数）专题示例。

覆盖场景：
  1. 全量 / 指定列查询
  2. 按时间范围取数（绝对时间、BETWEEN、相对时间 NOW-x）
  3. 按条件取数（普通列条件、标签条件、AND/OR/IN/IS NULL）
  4. 排序：ORDER BY ts DESC 取“最新 N 条”
  5. 分页：LIMIT / OFFSET
  6. 聚合：COUNT / AVG / MAX / MIN / SUM
  7. 分组：GROUP BY 标签、PARTITION BY 子表
  8. 子查询

运行：python query_examples.py [host]
"""

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from td_client import TdClient  # noqa: E402

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
DB = "demo_query"
STABLE = "meters"


def setup(c: TdClient) -> None:
    """造一批跨 3 个设备、每设备 60 秒的数据。"""
    c.execute(f"CREATE DATABASE IF NOT EXISTS {DB}")
    c.execute(f"USE {DB}")
    c.execute(
        f"""
        CREATE STABLE IF NOT EXISTS {STABLE} (
            ts TIMESTAMP, current FLOAT, voltage INT, phase FLOAT
        ) TAGS (groupid INT, location BINARY(64))
        """
    )
    base = datetime(2026, 9, 28, 10, 0, 0)
    tables = []
    sites = [(1, "Shanghai"), (2, "Beijing"), (3, "Shenzhen")]
    for gid, loc in sites:
        rows = [
            (
                base + timedelta(seconds=i),
                9.0 + (i % 7) * 0.5 + gid,     # current
                210 + (i % 12) + gid,           # voltage
                0.20 + (i % 5) * 0.02,          # phase
            )
            for i in range(60)
        ]
        tables.append({"table": f"d{gid}", "tags": [gid, loc], "rows": rows})
    c.insert_many(STABLE, tables)
    print("示例数据已准备：3 设备 x 60 行\n")


def demo_basic(c: TdClient) -> None:
    print("== 1. 基础查询 ==")
    print("指定列 + LIMIT：", c.query_tuples(
        f"SELECT ts, current FROM {STABLE} LIMIT 3"))
    print("返回 dict：", c.query_dicts(
        f"SELECT ts, voltage, location FROM {STABLE} LIMIT 2"))


def demo_time_range(c: TdClient) -> None:
    print("\n== 2. 按时间范围取数（推荐左闭右开） ==")
    sql1 = f"""
        SELECT COUNT(*) FROM {STABLE}
        WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:01:00'
    """
    print("第 1 分钟行数：", c.query_tuples(sql1))

    print("BETWEEN（含两端）：", c.query_tuples(
        f"""SELECT MIN(ts), MAX(ts) FROM {STABLE}
            WHERE ts BETWEEN '2026-09-28 10:00:10' AND '2026-09-28 10:00:20'"""))

    # 相对时间：最近 1 小时 / 最近 10 分钟（单位 b/u/a/s/m/h/d/w）
    print("相对时间 NOW-1h 计数：", c.query_tuples(
        f"SELECT COUNT(*) FROM {STABLE} WHERE ts >= NOW-1h"))


def demo_condition(c: TdClient) -> None:
    print("\n== 3. 按条件取数 ==")
    # 普通列条件
    print("voltage > 220：", c.query_tuples(
        f"SELECT COUNT(*) FROM {STABLE} WHERE voltage > 220"))
    # 标签条件
    print("location='Shanghai'：", c.query_tuples(
        f"SELECT COUNT(*) FROM {STABLE} WHERE location = 'Shanghai'"))
    # IN
    print("groupid IN (1,3)：", c.query_tuples(
        f"SELECT DISTINCT location FROM {STABLE} WHERE groupid IN (1,3)"))
    # 组合：时间 + 标签 + 普通列
    print("组合条件：", c.query_tuples(
        f"""
        SELECT ts, current, voltage FROM {STABLE}
        WHERE location = 'Beijing'
          AND ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:00:30'
          AND current > 10
        LIMIT 3
        """))
    # 空值判断
    print("phase IS NOT NULL：", c.query_tuples(
        f"SELECT COUNT(*) FROM {STABLE} WHERE phase IS NOT NULL"))


def demo_order(c: TdClient) -> None:
    print("\n== 4. 排序：取最新 N 条 ==")
    rows = c.query_tuples(
        f"SELECT ts, current, location FROM {STABLE} ORDER BY ts DESC LIMIT 5")
    for r in rows:
        print(r)


def demo_paging(c: TdClient) -> None:
    print("\n== 5. 分页 ==")
    for page in range(3):
        rows = c.query_tuples(
            f"SELECT ts FROM {STABLE} ORDER BY ts LIMIT 5 OFFSET {page * 5}")
        print(f"第 {page + 1} 页：{len(rows)} 行，首行 {rows[0][0] if rows else '-'}")


def demo_aggregate(c: TdClient) -> None:
    print("\n== 6. 聚合 ==")
    print(c.query_dicts(
        f"""
        SELECT COUNT(*) AS cnt, AVG(current) AS avg_cur,
               MAX(voltage) AS max_v, MIN(phase) AS min_p, SUM(current) AS sum_cur
        FROM {STABLE}
        WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:01:00'
        """))


def demo_group(c: TdClient) -> None:
    print("\n== 7. 分组 ==")
    print("GROUP BY location：")
    for r in c.query_tuples(
        f"SELECT location, COUNT(*), AVG(current) FROM {STABLE} GROUP BY location"
    ):
        print("  ", r)

    # 注意：PARTITION BY 后接 LIMIT 时，LIMIT 是全局语义（截总行数），
    # 并非“每分区取 N 条”。每设备聚合请直接用分区聚合函数。
    print("PARTITION BY 子表（每设备独立聚合）：")
    for r in c.query_tuples(
        f"""SELECT TBNAME, COUNT(*), LAST(ts), LAST(current) FROM {STABLE}
            PARTITION BY TBNAME"""
    ):
        print("  ", r)


def demo_subquery(c: TdClient) -> None:
    print("\n== 8. 子查询 ==")
    # 先聚合再过滤
    print("均值 > 11 的地点：", c.query_tuples(
        f"""
        SELECT loc, avg_cur FROM (
            SELECT location AS loc, AVG(current) AS avg_cur
            FROM {STABLE} GROUP BY location
        ) WHERE avg_cur > 11
        """))


def main() -> None:
    with TdClient(host=HOST) as c:
        setup(c)
        demo_basic(c)
        demo_time_range(c)
        demo_condition(c)
        demo_order(c)
        demo_paging(c)
        demo_aggregate(c)
        demo_group(c)
        demo_subquery(c)
        print("\n全部查询示例完成。")


if __name__ == "__main__":
    main()
