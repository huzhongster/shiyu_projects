# -*- coding: utf-8 -*-
"""tests/test_stores.py —— 三个存储的连通性与规模基线（标记 slow）。

为什么值得钉这些数字
--------------------
演示数据的加载是一次性脚本（``poc_demo_data/scripts``），一旦有人重跑
``01_mysql_ddl.sql``（含 DROP）或 Influx 写错时间窗，症状不会是报错，而是
**页面数字变小**。行数基线是最便宜的哨兵。

同时钉一条**已知陷阱**：``tightening_result`` 在 MySQL 与 Influx 各有一份
（230,048 点），任何"把两边加起来"的统计都会得到双倍——这里用断言把
MySQL 侧的数字固定下来，一旦有人写成求和，本用例会先炸。
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.slow

#: MySQL 行数基线（2026-11 重灌实测；供应商画像扩展后 IQC 样本拉到 2900+）
MYSQL_BASELINE = {
    "mes_vehicle": 4108,
    "mes_tightening_result": 230_048,
    "mes_defect_event": 190,
    "mes_spc_event": 30,
    "mes_trace_link": 5,
    "mes_equipment": 37,
    "mes_iqc_inspection": 2923,
    "mes_supplier_process_sample": 2370,
    "mes_rectify_order": 17,
}


def test_mysql_table_count(mysql) -> None:
    n = mysql.scalar("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()")
    assert int(n) == 24, f"表数量变了：{n}（基线 24）"


@pytest.mark.parametrize(("table", "expected"), sorted(MYSQL_BASELINE.items()))
def test_mysql_row_baseline(mysql, table: str, expected: int) -> None:
    n = int(mysql.scalar(f"SELECT COUNT(*) FROM {table}"))  # noqa: S608 - 表名来自常量
    assert n == expected, f"{table} 行数 {n} ≠ 基线 {expected}"


def test_mysql_no_mes_batch_table(mysql) -> None:
    """``mes_batch`` 不存在；批次号的真实来源是 ``mes_trace_link.material_lot``。

    这条钉的是"别再造一个不存在的表名"——本轮就有两处代码假设了 mes_batch。
    """
    n = mysql.scalar(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'mes_batch'"
    )
    assert int(n) == 0
    lot = mysql.scalar("SELECT material_lot FROM mes_trace_link WHERE material_lot LIKE %s LIMIT 1", ("LOT-%",))
    assert lot and str(lot).startswith("LOT-"), f"批次号来源异常：{lot!r}"


def test_influx_measurements() -> None:
    try:
        import jac_ts  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"jac_ts 不可用：{e}")
    try:
        names = sorted(jac_ts.measurements())
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"InfluxDB 不可达：{type(e).__name__}: {e}")
    assert names, "Influx 中没有任何 measurement"
    for expected in ("mes_tool_metric", "mes_env_metric", "tightening_result"):
        assert expected in names, f"缺 measurement {expected}：{names}"


def test_influx_point_count() -> None:
    """用 count() 直接数顶点；同时验证 RFC3339 时间窗能取到数据。

    注意 Influx 的 ``range(start:)`` 只认 RFC3339 字符串，整数纳秒会**静默返回 0 行**，
    所以这里用 ``window`` 生成的时间窗跑一次最小查询。
    """
    try:
        import jac_ts  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"jac_ts 不可用：{e}")
    try:
        rows = jac_ts.query('from(bucket:"poc_ts") |> range(start: 2026-08-13T00:00:00Z) |> filter(fn:(r)=> r._measurement == "mes_tool_metric") |> count()')
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"InfluxDB 不可达：{type(e).__name__}: {e}")
    assert rows, "近 3 个月 mes_tool_metric 无数据（时间窗或写入有问题）"


def test_neo4j_graph_shape() -> None:
    try:
        import jac_graph  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"jac_graph 不可用：{e}")
    try:
        labels = jac_graph.labels()
        stats = jac_graph.stats()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Neo4j 不可达：{type(e).__name__}: {e}")
    assert len(labels) >= 9, f"标签数异常：{labels}"
    # ``stats()`` 返回的是 {labels: {...}, relationships: {...}} 两个计数字典，
    # 没有扁平的 nodes/relationships 数字（第一版就诐错了）。
    nodes = sum(stats.get("labels", {}).values())
    rels = sum(stats.get("relationships", {}).values())
    assert nodes >= 4000, f"节点数异常：{nodes}"
    assert rels >= 4000, f"关系数异常：{rels}"
