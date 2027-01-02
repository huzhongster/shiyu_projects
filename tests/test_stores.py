# -*- coding: utf-8 -*-
"""tests/test_stores.py —— 三个存储的连通性与规模基线（标记 slow）。

为什么值得钉这些数字
--------------------
演示数据的加载是一次性脚本（``poc_demo_data/scripts``），一旦有人重跑
``01_mysql_ddl.sql``（含 DROP）或 TDengine 的子表/插入 SQL 灌错，症状不会是报错，
而是**页面数字变小**。行数基线是最便宜的哨兵。

同时钉住一条**库分工**：``st_equip_metric`` 是时序数据的唯一落点
（100 子表 × 10080 min = 1,008,000 行），涂装参数结果留在 MySQL（230,048 行）——
任何"把两边加起来"的统计都会得到双倍，所以两个基线分别钉死。
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.slow

#: MySQL 行数基线（2026-11 重灌实测；供应商画像扩展后 IQC 样本拉到 2900+）
MYSQL_BASELINE = {
    "mes_vehicle": 4108,
    "mes_paint_param_result": 230_048,
    "mes_paint_curve_feature": 46_641,
    "mes_defect_event": 190,
    "mes_spc_event": 30,
    "mes_trace_link": 5,
    "mes_equipment": 113,
    "mes_iqc_inspection": 2923,
    "mes_supplier_process_sample": 2765,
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


def _jac_ts():
    try:
        import jac_ts  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"jac_ts 不可用：{e}")
    return jac_ts


def test_tdengine_supertables() -> None:
    jac_ts = _jac_ts()
    try:
        rows = jac_ts.td_query(f"SHOW {jac_ts.td_config()['database']}.STABLES")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"TDengine 不可达：{type(e).__name__}: {e}")
    names = {str(r.get("stable_name") or "") for r in rows}
    assert names, "TDengine 里没有任何超级表"
    for logical, stable in jac_ts.TD_TABLES.items():
        if jac_ts.TD_TABLEDB[logical] != jac_ts.td_config()["database"]:
            continue  # 小时/日聚合在 paint_ts_hourly / paint_ts_daily
        assert stable in names, f"缺超级表 {stable}：{sorted(names)}"


def test_tdengine_row_baseline() -> None:
    """宽表基线：100 子表 × 10080 min（7 天）= 1,008,000 行。

    注意行数 ≠ 测点读数：一行含 8 个测点列，所以「1,008,000 行」与
    「637 系列 / 611.52 万读数」是两个口径，不要相加或相除。
    """
    jac_ts = _jac_ts()
    table = jac_ts.td_table("equip")
    try:
        rows = jac_ts.td_query(f"SELECT COUNT(*) AS n FROM {table}")
        subs = jac_ts.td_query(f"SELECT COUNT(*) AS n FROM (SELECT DISTINCT tbname FROM {table})")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"TDengine 不可达：{type(e).__name__}: {e}")
    assert subs and int(subs[0]["n"]) == 100, "子表数量变了（设备数基线 100）"
    assert rows and int(rows[0]["n"]) == 1_008_000, "宽表行数变了（时间点或子表被重灌错）"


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
    expected_labels = {
        "TighteningProcess", "TighteningStation", "TighteningPoint", "TighteningTool",
        "TighteningProgram", "TighteningParameter", "TighteningFailureMode",
        "TighteningControl",
    }
    expected_rels = {
        "HAS_STATION", "OWNS_PROGRAM", "CONTROLS_PARAM", "HAS_POINT",
        "USES_TOOL", "USES_PROGRAM", "EQUIPPED_WITH", "AFFECTS",
        "OCCURS_IN", "MITIGATED_BY",
    }
    assert labels, "Neo4j 车门拧紧图谱为空，请执行图谱清理与重建"
    assert set(labels) <= expected_labels, f"仍有非车门拧紧标签：{set(labels) - expected_labels}"
    assert not any(str(k).startswith("Paint") for k in labels), "Paint* 涂装节点未清理"
    nodes = sum(stats.get("labels", {}).values())
    rels = sum(stats.get("relationships", {}).values())
    assert nodes >= 50, f"节点数异常：{nodes} {labels}"
    assert rels >= 90, f"关系数异常：{rels} {stats.get('relationships')}"
    assert set(stats.get("relationships", {})) <= expected_rels
    assert {"AFFECTS", "MITIGATED_BY", "HAS_STATION"} <= set(stats.get("relationships", {}))
