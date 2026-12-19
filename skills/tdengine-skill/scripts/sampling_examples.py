"""TDengine 采样 / 降采样 / 插值专题示例。

覆盖场景：
  1. 固定时间窗口降采样：INTERVAL（每分钟 / 每 5 秒聚合）
  2. 滑动窗口：INTERVAL + SLIDING
  3. 缺失填充：FILL(PREV / NEXT / VALUE / NULL / LINEAR)
  4. 最新值：LAST / LAST_ROW（实时大屏，每设备最新一条）
  5. 均匀采样：SAMPLE(expr, k)
  6. 极值选取：TOP / BOTTOM / TAIL
  7. 时间加权平均：TWA
  8. 指定时间点插值：INTERP + RANGE + EVERY + FILL
  9. 按设备分区降采样：PARTITION BY TBNAME + INTERVAL

运行：python sampling_examples.py [host]
"""

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from td_client import TdClient  # noqa: E402

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
DB = "demo_sample"
STABLE = "meters"


def setup(c: TdClient) -> None:
    """s1 故意制造时间缺口（缺第 4/5/8 秒），用于 FILL / INTERP 演示。"""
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

    def mk(gid, loc, seconds):
        rows = [
            (base + timedelta(seconds=s), 10.0 + s * 1.0, 210 + s, 0.20 + s * 0.01)
            for s in seconds
        ]
        return {"table": f"s{gid}", "tags": [gid, loc], "rows": rows}

    tables = [
        mk(1, "Alpha", [0, 1, 2, 3, 6, 7, 9]),  # 缺口 4,5,8
        mk(2, "Beta", list(range(10))),
        mk(3, "Gamma", list(range(10))),
    ]
    c.insert_many(STABLE, tables)
    print("示例数据已准备（s1 含缺口）\n")


def demo_interval(c: TdClient) -> None:
    print("== 1. 固定窗口降采样 INTERVAL ==")
    # 每 5 秒一个窗口，输出窗口起点与统计值
    rows = c.query_tuples(
        f"""
        SELECT _wstart, COUNT(*), AVG(current), MAX(voltage)
        FROM {STABLE}
        WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:00:10'
        INTERVAL(5s)
        """
    )
    for r in rows:
        print("  ", r)


def demo_sliding(c: TdClient) -> None:
    print("\n== 2. 滑动窗口 INTERVAL + SLIDING ==")
    # 窗口 4 秒、每 2 秒滑动一次（窗口有重叠）
    rows = c.query_tuples(
        f"""
        SELECT _wstart, _wend, AVG(current)
        FROM {STABLE}
        WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:00:10'
        INTERVAL(4s) SLIDING(2s)
        """
    )
    for r in rows:
        print("  ", r)


def demo_fill(c: TdClient) -> None:
    print("\n== 3. 缺失填充 FILL（针对有缺口的 s1） ==")
    base_where = (
        f"FROM s1 WHERE ts >= '2026-09-28 10:00:00' "
        f"AND ts < '2026-09-28 10:00:10' INTERVAL(1s)"
    )
    for mode in ["FILL(PREV)", "FILL(NEXT)", "FILL(VALUE, 0)", "FILL(NULL)",
                 "FILL(LINEAR)"]:
        rows = c.query_tuples(f"SELECT _wstart, AVG(current) {base_where} {mode}")
        vals = [r[1] for r in rows]
        print(f"  {mode:16s} -> {vals}")


def demo_last(c: TdClient) -> None:
    print("\n== 4. 最新值 LAST / LAST_ROW（实时大屏） ==")
    # 全局最后一条（LAST 忽略 NULL，LAST_ROW 取物理最后一条）
    print("  全局 LAST_ROW：", c.query_dicts(
        f"SELECT LAST_ROW(ts), LAST_ROW(current) FROM {STABLE}"))
    # 每个设备最新一条：PARTITION BY TBNAME
    rows = c.query_tuples(
        f"""
        SELECT TBNAME, LAST_ROW(ts), LAST_ROW(current), location
        FROM {STABLE} PARTITION BY TBNAME
        """
    )
    print("  每设备最新值：")
    for r in rows:
        print("   ", r)


def demo_sample(c: TdClient) -> None:
    print("\n== 5. 均匀采样 SAMPLE(expr, k) ==")
    rows = c.query_tuples(f"SELECT SAMPLE(current, 4) FROM s2")
    print("  s2 采 4 个点：", [r[0] for r in rows])


def demo_top_bottom_tail(c: TdClient) -> None:
    print("\n== 6. TOP / BOTTOM / TAIL ==")
    print("  TOP 3 current：", [r for r in c.query_tuples(
        f"SELECT ts, TOP(current, 3) FROM {STABLE}")])
    print("  BOTTOM 3 voltage：", [r for r in c.query_tuples(
        f"SELECT ts, BOTTOM(voltage, 3) FROM {STABLE}")])
    # TAIL：最后 k 条；带 offset 时跳过最后 offset 条再取 k 条
    print("  TAIL 3 current(s1)：", [r for r in c.query_tuples(
        f"SELECT ts, TAIL(current, 3) FROM s1")])


def demo_twa(c: TdClient) -> None:
    print("\n== 7. 时间加权平均 TWA ==")
    print("  s2 区间 TWA：", c.query_tuples(
        f"""
        SELECT TWA(current) FROM s2
        WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:00:10'
        """))


def demo_interp(c: TdClient) -> None:
    print("\n== 8. 指定时间点插值 INTERP ==")
    # 在 0~9 秒每秒给一个值，缺口按线性插值
    rows = c.query_tuples(
        f"""
        SELECT _irowts, INTERP(current)
        FROM s1
        RANGE('2026-09-28 10:00:00', '2026-09-28 10:00:09')
        EVERY(1s) FILL(LINEAR)
        """
    )
    for r in rows:
        print("   ", r)

    # 单个时间点插值（EVERY 可省略）
    single = c.query_tuples(
        f"""
        SELECT INTERP(current) FROM s1
        RANGE('2026-09-28 10:00:05') FILL(LINEAR)
        """
    )
    print("  单点 10:00:05 线性插值：", single)


def demo_partition_interval(c: TdClient) -> None:
    print("\n== 9. 每设备分区降采样 PARTITION BY + INTERVAL ==")
    rows = c.query_tuples(
        f"""
        SELECT TBNAME, _wstart, AVG(current)
        FROM {STABLE}
        WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:00:10'
        PARTITION BY TBNAME INTERVAL(5s)
        """
    )
    for r in rows:
        print("   ", r)


def main() -> None:
    with TdClient(host=HOST) as c:
        setup(c)
        demo_interval(c)
        demo_sliding(c)
        demo_fill(c)
        demo_last(c)
        demo_sample(c)
        demo_top_bottom_tail(c)
        demo_twa(c)
        demo_interp(c)
        demo_partition_interval(c)
        print("\n全部采样示例完成。")


if __name__ == "__main__":
    main()
