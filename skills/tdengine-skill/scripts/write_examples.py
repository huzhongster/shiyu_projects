"""TDengine 写入（存数）专题示例。

覆盖场景：
  1. 原始 SQL INSERT（自动建表、一次多行）
  2. STMT2 参数绑定：单子表批量写入（推荐）
  3. STMT2：多张子表一次批量写入（最高效）
  4. 子表已存在：不带标签写入（性能更好）
  5. Schemaless（InfluxDB 行协议）写入
  6. Schemaless 多协议：OpenTSDB JSON / Telnet
  7. JSON 标签（灵活设备元数据）
  8. req_id 全链路追踪
  9. 模拟设备持续上报循环（NOW / 定时写入）

运行：python write_examples.py [host]
"""

import os
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import taosws  # noqa: E402
from td_client import TdClient  # noqa: E402

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
DB = "demo_write"
STABLE = "meters"


def setup(c: TdClient) -> None:
    c.execute(f"CREATE DATABASE IF NOT EXISTS {DB}")
    c.execute(f"USE {DB}")
    c.execute(
        f"""
        CREATE STABLE IF NOT EXISTS {STABLE} (
            ts TIMESTAMP, current FLOAT, voltage INT, phase FLOAT
        ) TAGS (groupid INT, location BINARY(64))
        """
    )


def demo_sql_insert(c: TdClient) -> None:
    """方式一：直接执行 INSERT SQL。适合低频、脚本场景。"""
    sql = f"""
    INSERT INTO d1001 USING {STABLE} TAGS(2, 'Shanghai') VALUES
      ('2026-09-28 10:00:00.000', 10.3, 219, 0.31),
      ('2026-09-28 10:00:01.000', 12.6, 218, 0.33),
      ('2026-09-28 10:00:02.000', 12.3, 221, 0.31)
    """
    n = c.execute(sql)
    print(f"[SQL] 写入 {n} 行")

    # 用 NOW 写入“当前时刻”（a=毫秒偏移）
    c.execute(
        f"INSERT INTO d1001 VALUES (NOW, 11.0, 220, 0.30) "
        f"(NOW+1a, 11.1, 220, 0.30)"
    )


def demo_stmt2_single_table(c: TdClient) -> None:
    """方式二（推荐）：STMT2 参数绑定，单子表批量写入，不拼接 SQL。"""
    base = datetime(2026, 9, 28, 10, 10, 0)
    rows = [
        (base + timedelta(seconds=i), 11.2 + i * 0.1, 220 + i, 0.28 + i * 0.01)
        for i in range(10)
    ]
    n = c.insert_rows(STABLE, "d1002", [3, "Beijing"], rows)
    print(f"[STMT2] 单子表写入 {n} 行")


def demo_stmt2_native(c: TdClient) -> None:
    """等价的原生 taosws STMT2 写法（理解底层，封装内部即如此）。"""
    conn = c.conn
    stmt2 = conn.stmt2_statement()
    try:
        stmt2.prepare(f"INSERT INTO ? USING {STABLE} TAGS(?,?) VALUES (?,?,?,?)")
        ts = [int(time.time() * 1000) + i for i in range(5)]
        view = taosws.stmt2_bind_param_view(
            table_name="d1003",
            tags=[taosws.int_to_tag(4), taosws.varchar_to_tag("Shenzhen")],
            columns=[
                taosws.millis_timestamps_to_column(ts),
                taosws.floats_to_column([10.0 + i for i in range(5)]),
                taosws.ints_to_column([220] * 5),
                taosws.floats_to_column([0.3] * 5),
            ],
        )
        stmt2.bind([view])
        n = stmt2.execute()
        print(f"[STMT2-native] 写入 {n} 行")
    finally:
        stmt2.close()


def demo_stmt2_multi_tables(c: TdClient) -> None:
    """方式三：一次写入多张子表，减少网络往返，吞吐最高。"""
    now = datetime.now()
    tables = []
    for i in range(1, 6):  # 5 个设备
        rows = [
            (now + timedelta(milliseconds=j), 10.0 + j, 200 + i, 0.2 + j * 0.01)
            for j in range(10)
        ]
        tables.append({"table": f"dev_{i}", "tags": [i, f"site_{i}"], "rows": rows})
    n = c.insert_many(STABLE, tables)
    print(f"[STMT2] 多子表写入 {n} 行（5 表 x 10 行）")


def demo_insert_existing_table(c: TdClient) -> None:
    """方式四：确定子表已存在时，不带标签写入，性能更好。"""
    # 先确保子表存在
    c.execute(
        f"INSERT INTO d9000 USING {STABLE} TAGS(9, 'Guangzhou') "
        f"VALUES('2026-09-28 09:00:00.000', 9.9, 220, 0.20)"
    )
    # 不带标签（tags 传空）
    rows = [(datetime(2026, 9, 28, 9, 0, 1), 10.0, 221, 0.21)]
    n = c.insert_rows(STABLE, "d9000", [], rows)
    print(f"[STMT2] 已存在子表写入 {n} 行")


def demo_schemaless(c: TdClient) -> None:
    """方式五：InfluxDB 行协议，无需预先建表（超级表/标签自动识别）。

    坑：行协议的字符串标签/字段按 NCHAR 处理；若复用 BINARY 标签的已有
    超级表会报 `SML:0x334 point type and db type mismatch`。
    故此处使用独立 measurement（sml_meters），由 schemaless 自动建表。
    """
    # 格式: measurement,tag=v field=v timestamp(纳秒)
    ns = int(time.time() * 1_000_000_000)
    lines = [
        f"sml_meters,location=Chengdu,groupid=5 current=10.3,voltage=219,phase=0.31 {ns}",
        f"sml_meters,location=Chengdu,groupid=5 current=10.4,voltage=220,phase=0.30 {ns+1_000_000_000}",
    ]
    c.schemaless_lines(lines, precision="ns")
    print("[Schemaless] 行协议写入 2 行")


def demo_schemaless_protocols(c: TdClient) -> None:
    """方式六：Schemaless 多协议 —— OpenTSDB JSON 与 Telnet 格式。

    适合从 OpenTSDB / 监控 Agent 迁移数据；表名由 metric 派生（点号变下划线）。
    """
    ms = int(time.time() * 1000)
    # OpenTSDB JSON：metric + timestamp + value + tags
    json_lines = [
        '{"metric":"opentsdb.current","timestamp":%d,"value":10.3,'
        '"tags":{"location":"Shenzhen","groupid":7}}' % ms,
    ]
    c.schemaless_lines(json_lines, precision="ms", protocol="json")

    # OpenTSDB Telnet：metric timestamp value tag=k v ...
    telnet_lines = [
        f"opentsdb.voltage {ms} 219 location=Shenzhen group=7",
    ]
    c.schemaless_lines(telnet_lines, precision="ms", protocol="telnet")

    n1 = c.query_tuples("SELECT COUNT(*) FROM opentsdb_current")[0][0]
    n2 = c.query_tuples("SELECT COUNT(*) FROM opentsdb_voltage")[0][0]
    print(f"[Schemaless] JSON 协议 {n1} 行、Telnet 协议 {n2} 行")


def demo_json_tag(c: TdClient) -> None:
    """方式七：JSON 标签 —— 设备静态属性不固定时的灵活建模。

    实测（taosws 0.7.0 + TDengine 3.4.2.8）：
    - JSON 只能做标签不能做普通列；
    - 写入用 SQL 字面量 TAGS('{...}')；STMT2 的 json_to_tag() 在 0.7.0
      存在双重编码 bug（值被包成 JSON 字符串），勿用；
    - 查询用 meta->'key'，显示值带 JSON 引号（如 '"L1"'），
      而 WHERE 过滤比较时用不带引号的裸值（= 'L1'）。
    """
    c.execute(
        "CREATE STABLE IF NOT EXISTS dev(ts TIMESTAMP, v FLOAT) TAGS(meta JSON)"
    )
    c.execute(
        "INSERT INTO dev_l1 USING dev TAGS('{\"line\":\"L1\",\"area\":\"A\"}') "
        "VALUES (NOW, 1.1)"
    )
    tags = c.query_tuples("SELECT DISTINCT TBNAME, meta->'line' FROM dev")
    last = c.query_tuples("SELECT LAST(v) FROM dev WHERE meta->'line' = 'L1'")
    print(f"[JSON 标签] 标签查询 {tags}，按标签过滤 LAST(v) = {last[0][0]}")


def demo_req_id(c: TdClient) -> None:
    """方式八：req_id 全链路追踪 —— 写/读均可携带请求号。

    便于在服务端日志 / `SHOW CONNECTIONS` 中关联问题请求（生产排障）。
    """
    req_id = 20260928
    n = c.conn.execute_with_req_id(
        f"INSERT INTO d1001 VALUES (NOW, 12.0, 219, 0.32)", req_id
    )
    rows = c.query_tuples("SELECT COUNT(*) FROM meters")
    print(f"[req_id] 写入 {n} 行（req_id={req_id}），当前总行数 {rows[0][0]}")


def demo_continuous_report(c: TdClient, rounds: int = 3, interval: float = 1.0) -> None:
    """方式九：模拟设备持续上报（生产中替换为真实采集）。"""
    import random

    for r in range(rounds):
        now = datetime.now()
        rows = [
            (now, random.uniform(8, 15), random.randint(200, 240), random.random()),
        ]
        c.insert_rows(STABLE, "sensor_live", [100, "Hefei"], rows)
        print(f"[Loop] 第 {r + 1}/{rounds} 轮上报 @ {now:%H:%M:%S.%f}")
        if r < rounds - 1:
            time.sleep(interval)


def main() -> None:
    with TdClient(host=HOST) as c:
        setup(c)
        demo_sql_insert(c)
        demo_stmt2_single_table(c)
        demo_stmt2_native(c)
        demo_stmt2_multi_tables(c)
        demo_insert_existing_table(c)
        demo_schemaless(c)
        demo_schemaless_protocols(c)
        demo_json_tag(c)
        demo_req_id(c)
        demo_continuous_report(c)
        print("\n全部写入示例完成。")


if __name__ == "__main__":
    main()
