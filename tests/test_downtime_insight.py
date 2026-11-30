# -*- coding: utf-8 -*-
"""``services.downtime_insight_service`` 的契约与不变量测试。

停机口径最容易出错的地方不是算错，而是**混用两个时长**：

* 逐条累加（并行报警各算一次）—— 与工单/事件条数对得上；
* 区间并集（去重）—— 与 OEE、损失包数对得上，且必然 ≤ 逐条累加。

所以这里把「谁等于谁」「谁小于谁」全部固化成断言。另外三条：
``pareto`` 各维度合计必须等于总量、分档必须是 4 个且合计等于总量、
工位首位报警码的中文名不能退化成报警码本身。
"""
from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import assert_envelope

BUCKET_KEYS = ("long", "mid", "short", "micro")
KIND_TOTAL_TOLERANCE = 2.0  # 秒级舍入


def _ok(client: Any, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.db
def test_kpi_shape_and_two_durations(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/board"))
    kpis = data["kpis"]

    assert kpis["totalEvents"] > 0
    assert kpis["unplannedEvents"] + kpis["plannedEvents"] == kpis["totalEvents"]
    # 两个时长的关系是硬约束：并集不可能大于逐条累加
    assert kpis["mergedUnplannedSeconds"] <= kpis["unplannedSeconds"] + 1e-6
    assert kpis["mergedSeconds"] <= kpis["totalSeconds"] + 1e-6
    assert 0.0 <= kpis["overlapShare"] <= 1.0
    assert 0.0 <= kpis["unplannedShare"] <= 1.0
    # 重叠率必须与两个总量自洽
    if kpis["totalSeconds"] > 0:
        assert kpis["overlapShare"] == pytest.approx(
            (kpis["totalSeconds"] - kpis["mergedSeconds"]) / kpis["totalSeconds"],
            abs=1e-4,
        )

    assert kpis["mttrSeconds"] > 0
    assert kpis["mtbfSeconds"] >= kpis["mttrSeconds"] or kpis["mtbfSeconds"] is None


@pytest.mark.db
def test_pareto_each_dimension_sums_to_total(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/board"))
    kpis = data["kpis"]
    pareto = data["pareto"]

    for dim, rows in pareto.items():
        assert rows, dim
        assert sum(row["sec"] for row in rows) == pytest.approx(
            kpis["totalSeconds"], abs=KIND_TOTAL_TOLERANCE
        ), dim
        assert sum(row["events"] for row in rows) == kpis["totalEvents"], dim
        # 累计占比必须单调不减，且收敛到 1
        cumulative = [row["cumulative"] for row in rows]
        assert cumulative == sorted(cumulative), dim
        assert cumulative[-1] == pytest.approx(1.0, abs=1e-3), dim

    by_station = {row["key"] for row in pareto["byStation"]}
    assert by_station == {"C0200A", "C0700A", "C1100A", "P0170A"}
    assert len(pareto["byKind"]) == 2


@pytest.mark.db
def test_buckets_four_rows_sum_to_total(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/board"))
    buckets = data["buckets"]

    assert isinstance(buckets, list), "分档是列表，不是以 key 索引的字典"
    assert tuple(row["key"] for row in buckets) == BUCKET_KEYS
    assert sum(row["count"] for row in buckets) == data["kpis"]["totalEvents"]
    assert sum(row["sec"] for row in buckets) == pytest.approx(
        data["kpis"]["totalSeconds"], abs=KIND_TOTAL_TOLERANCE
    )
    for row in buckets:
        assert 0.0 <= row["share"] <= 1.0


@pytest.mark.db
def test_classification_is_declared_not_measured(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/board"))
    classification = data["classification"]

    assert classification["source"] and classification["version"]
    assert classification["disclaimer"]
    # 「计划停机」是声明出来的码表，必须逐条给出理由与责任方
    assert classification["planned"]
    for row in classification["planned"]:
        assert row["code"] and row["name"] and row["reason"] and row["owner"]
    assert isinstance(classification["plannedCodes"], list)
    assert all(isinstance(code, str) for code in classification["plannedCodes"])

    # 声明为计划的码必须真的在数据里出现过，否则码表写错了
    seen = {row["key"] for row in data["pareto"]["byCode"]}
    assert set(classification["plannedCodes"]) & seen


@pytest.mark.db
def test_station_top_code_has_chinese_name(client: Any, requires_db: Any) -> None:
    """首位报警码曾经把工位名映射误当成码名，退化成 ``MAC_GLUE_CLOG``。"""
    data = assert_envelope(_ok(client, "/api/v1/downtime/board"))
    rows = [row for row in data["stations"] if row["topCode"]]
    assert rows

    for row in rows:
        assert row["topCodeName"], row["station"]
        assert row["topCodeName"] != row["topCode"], (
            f"{row['station']} 的首位码名退化成了码本身：{row['topCode']}"
        )
        assert 0.0 <= row["topCodeShare"] <= 1.0


@pytest.mark.db
def test_events_page_and_kind_filter(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/v1/downtime/events", size=10)
    rows = payload["data"]
    assert len(rows) == 10
    meta = payload["meta"]
    assert meta["total"] >= len(rows) and meta["size"] == 10

    first = rows[0]
    assert first["kind"] in ("planned", "unplanned")
    assert first["sec"] >= 0 and first["secText"]
    assert first["bucket"] in BUCKET_KEYS

    planned = _ok(
        client, "/api/v1/downtime/events", kind="planned", size=20
    )["data"]
    assert all(row["planned"] is True for row in planned)


@pytest.mark.db
def test_gates_blocked_have_no_value(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/downtime/board"))
    gates = data["gates"]
    assert gates
    for gate in gates:
        assert gate["value"] is None, gate["id"]
        assert gate["status"] in ("ready", "partial", "blocked")


def test_bad_time_range_rejected(client: Any) -> None:
    response = client.get(
        "/api/v1/downtime/board",
        params={"start": "2026-11-25", "stop": "2026-11-01"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == 40002


# --------------------------------------------------------------------------- #
# 入参校验：过滤值是封闭集合，给错必须报错                                      #
# --------------------------------------------------------------------------- #
def test_unknown_group_is_rejected(client: Any) -> None:
    """大类写错必须报 400。

    放过去会返回 0 条明细 —— 而「0 条明细」在停机分析里正好读作
    「这段时间真的没停机」，是最危险的一类静默错误。
    """
    response = client.get("/api/v1/downtime/events", params={"group": "DT_MAN"})

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == 40001
    assert "DT_MAN" in error["message"]
    for group in ("MAN", "MAC", "PWR", "OTHER"):
        assert group in error["hint"], error


def test_blank_group_means_all() -> None:
    from services import downtime_insight_service as svc

    assert svc._require_group("") == ""
    assert svc._require_group("  man  ") == "MAN"
    # 走 ``_group_of`` 兵底的那些码归到 OTHER，所以 OTHER 必须在白名单里
    assert "OTHER" in svc.GROUPS


def test_unknown_station_is_rejected(client: Any) -> None:
    response = client.get("/api/v1/downtime/board", params={"station": "ZZZZZZ"})

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == 40001
    assert "ZZZZZZ" in error["message"]


def test_start_and_window_are_mutually_exclusive(client: Any) -> None:
    response = client.get(
        "/api/v1/downtime/board", params={"start": "2026-11-01", "window": "-7d"}
    )

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == 40001


def test_start_without_stop_is_rejected(client: Any) -> None:
    """零宽窗口：所有聚合都是 0，页面看起来像「这段时间没停机」。"""
    response = client.get("/api/v1/downtime/board", params={"start": "2026-11-01"})

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert error["code"] == 40001
    assert "宽度为 0" in error["message"]


# --------------------------------------------------------------------------- #
# 只读守卫与降级透传                                                            #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_every_real_section_passes_the_guard(requires_db: Any) -> None:
    """逐段跑真守卫 —— 被拒的段会静默降级成空表，只有自检能发现。"""
    from services import downtime_insight_service as svc

    window = svc.window_of("", "")
    sections = svc.sections_sql(window["start"], window["stop"])

    assert sections
    for name, sql in sections.items():
        svc._guard(sql)


@pytest.mark.db
def test_events_meta_carries_degraded(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/v1/downtime/events", size=5)

    degraded = payload["meta"]["degraded"]
    assert isinstance(degraded, list)
    for item in degraded:
        # 与 ``plan_service._fetch`` 同一形状，前端才能用同一套渲染
        assert set(item) == {"section", "code", "message", "hint"}
        assert isinstance(item["code"], int)
