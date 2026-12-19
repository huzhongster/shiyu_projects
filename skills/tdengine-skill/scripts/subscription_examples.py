#!/usr/bin/env python
"""TDengine 3.x 数据订阅（TMQ）示例：实时消费 / 回放 / 主题管理。

场景：设备报警实时推送、增量 ETL、写入后触发下游处理。
前提：订阅消费要求库开启 WAL 保留（WAL_RETENTION_PERIOD，秒），本示例建库时已设置。

运行：
    python subscription_examples.py [host]
"""

from __future__ import annotations

import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from td_client import TdClient  # noqa: E402

HOST = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
DB = "demo_tmq"
TOPIC = "demo_tmq_topic"
STABLE = "alarms"


def setup(c: TdClient) -> None:
    """重建演示库与主题（幂等）。注意：删库前必须先删主题。"""
    # 实测：消费组 close 后服务端保留订阅状态数秒，DROP TOPIC 需短暂重试
    for i in range(5):
        try:
            c.execute(f"DROP TOPIC IF EXISTS {TOPIC}")
            break
        except Exception:
            if i == 4:
                raise
            time.sleep(2)
    c.execute(f"DROP DATABASE IF EXISTS {DB}")
    # VGROUPS 1：小库省 vnode 配额；WAL_RETENTION_PERIOD 3600：保留 1 小时供订阅回放
    c.execute(f"CREATE DATABASE {DB} VGROUPS 1 WAL_RETENTION_PERIOD 3600")
    c.execute(f"USE {DB}")
    c.execute(
        f"CREATE STABLE {STABLE}(ts TIMESTAMP, level INT, msg BINARY(64)) "
        "TAGS(device BINARY(32))"
    )
    c.execute(
        # 查询型主题：只暴露需要的列；也可 `AS DATABASE db` 整库订阅（含建删表等元数据）
        f"CREATE TOPIC {TOPIC} AS SELECT ts, level, msg, TBNAME, device FROM {STABLE}"
    )
    print("示例环境已准备（库 + 主题）")


def _drain(consumer, c: TdClient, expect: int, timeout: float = 8.0) -> list[tuple]:
    """拉取消息直到凑够 expect 行或超时，返回收集到的行。"""
    rows: list[tuple] = []
    deadline = time.time() + timeout
    while time.time() < deadline and len(rows) < expect:
        msg = consumer.poll(timeout=1.0)
        if msg is None:
            continue
        # 一条消息可能含多个数据块（vgroup 维度）
        for block in msg:
            rows += block.fetchall()
    return rows


def demo_consume_realtime(c: TdClient) -> None:
    """实时消费：订阅后写入，立刻在订阅端读到。"""
    consumer = c.consumer({
        "group.id": f"rt_{uuid.uuid4().hex[:8]}",   # 每次演示用独立组，避免旧 offset 干扰
        "auto.offset.reset": "latest",              # 只消费订阅之后的新数据
        "enable.auto.commit": "true",
    })
    consumer.subscribe([TOPIC])
    # 关键（实测）：auto.offset.reset=latest 的起点在"首次 poll 触发分区分配"时才确定，
    # 订阅后必须先 poll 一次再写入，否则先写的数据会被跳过。
    _ = consumer.poll(timeout=1.0)

    c.execute(f"INSERT INTO alm_1 USING {STABLE} TAGS('plc01') VALUES (NOW, 2, 'high temp')")
    c.execute(f"INSERT INTO alm_2 USING {STABLE} TAGS('plc02') VALUES (NOW, 1, 'low pressure')")

    rows = _drain(consumer, c, expect=2)
    consumer.unsubscribe()
    consumer.close()

    assert len(rows) == 2, f"实时消费应得 2 行，实际 {len(rows)}"
    print(f"[实时消费] 收到 {len(rows)} 条报警: {[r[4] for r in rows]}")


def demo_consume_replay(c: TdClient) -> None:
    """回放消费：新消费组 earliest 从头读取 WAL 保留窗口内的全部数据。"""
    consumer = c.consumer({
        "group.id": f"rp_{uuid.uuid4().hex[:8]}",
        "auto.offset.reset": "earliest",
        "enable.auto.commit": "false",
    })
    consumer.subscribe([TOPIC])
    time.sleep(1)

    rows = _drain(consumer, c, expect=2, timeout=4)
    consumer.unsubscribe()
    consumer.close()

    assert len(rows) == 2, f"回放应得 2 行，实际 {len(rows)}"
    print(f"[回放消费] 重放 {len(rows)} 行（earliest + 新组）")


def demo_topic_admin(c: TdClient) -> None:
    """主题管理：list_topics 列主题（需先订阅）、assignment 查分区分配。

    实测（taosws 0.7.0）：
    - list_topics() 返回字符串列表（订阅前调用为空）；
    - assignment() 返回 TopicAssignment，含 topic()/assignments()。
    """
    consumer = c.consumer({"group.id": f"ad_{uuid.uuid4().hex[:8]}"})
    consumer.subscribe([TOPIC])
    time.sleep(0.5)  # 等分配完成

    topics = list(consumer.list_topics())
    parts = [(a.topic(), a.assignments()) for a in consumer.assignment()]
    consumer.unsubscribe()
    consumer.close()

    assert TOPIC in topics, f"应包含主题 {TOPIC}，实际 {topics}"
    assert parts, "assignment 不应为空"
    print(f"[主题管理] 主题: {topics}，分区分配: {[p[0] for p in parts]}")


def main() -> None:
    with TdClient(host=HOST) as c:
        setup(c)
        demo_consume_realtime(c)
        demo_consume_replay(c)
        demo_topic_admin(c)
        print("\n全部订阅示例完成。")


if __name__ == "__main__":
    main()
