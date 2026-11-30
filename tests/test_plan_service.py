# -*- coding: utf-8 -*-
"""``services.plan_service`` 的契约与不变量测试。

这个模块的口径比 OEE 更容易被「优化」坏，所以这里钉四类东西：

1. **门禁**：算不出来的指标一律 ``value is None``，不允许出现「有值但没来源」。
2. **分摊退化**：四个工位定额相同 → ``plan_basis="takt"`` 必然给出四份一样的
   计划量，所以必须标记 ``gapComparable=False``、``gapQty=None``；
3. **SQL 只读**：每一段拼出去的 SQL 只能是 SELECT / WITH；
4. **命名差异**：库里工位名与方案文档不一致，必须显式列出来。

读库用例标 ``@pytest.mark.db``。
"""
from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import assert_envelope

# 当前设备目录是 21 台 P 线设备；旧 mock 四工位已废弃。
LEGACY_STATIONS = {"C0200A", "C0700A", "C1100A"}
KPI_KEYS = {"attainment", "progress", "shortfall", "onTimeClose", "takt"}
STATION_KEYS = {
    "station",
    "stationName",
    "planQty",
    "planDerived",
    "planBasis",
    "gapComparable",
    "gapQty",
    "quotaSeconds",
    "actualPacks",
    "ngRate",
    "runSeconds",
    "taktSeconds",
    "taktAttainment",
}


def _ok(client: Any, path: str, **params: Any) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# KPI                                                                         #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_board_kpi_shape(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/plan/board"))

    assert data["window"]["hours"] > 0
    assert KPI_KEYS <= set(data["kpis"])

    attainment = data["kpis"]["attainment"]
    assert attainment["requiredQty"] > 0
    assert 0.0 <= attainment["value"] <= 1.0 or attainment["value"] is None
    if attainment["value"] is not None:
        assert attainment["value"] == pytest.approx(
            attainment["producedQty"] / attainment["requiredQty"], abs=1e-4
        )
        assert attainment["producedQty"] <= attainment["requiredQty"] * 1.5

    # 欠产包数不可能是负数（超额完成时是 0，不是负值）
    assert data["kpis"]["shortfall"]["value"] >= 0


@pytest.mark.db
def test_board_window_is_positive_and_bounded(client: Any, requires_db: Any) -> None:
    # 窗口参数是相对锚点的字符串（``-7d``），不是天数整数。
    data = assert_envelope(_ok(client, "/api/v1/plan/board", window="-7d"))
    window = data["window"]
    assert window["days"] == pytest.approx(7.0, abs=0.2)
    assert window["start"] < window["stop"]


# --------------------------------------------------------------------------- #
# 工位分摊                                                                    #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_station_rows_complete_and_self_consistent(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/plan/board"))
    rows = {row["station"]: row for row in data["stations"]}

    assert rows, "工位表为空"
    assert all(code.startswith("P") for code in rows), sorted(rows)
    assert not (LEGACY_STATIONS & set(rows)), sorted(LEGACY_STATIONS & set(rows))
    for code, row in rows.items():
        assert STATION_KEYS <= set(row), f"{code} 缺 {STATION_KEYS - set(row)}"
        assert row["stationName"], f"{code} 没有工位名"
        # 有计划的工位必须标「派生」；窗口内没有工序的工位计划量为 —。
        assert row["planDerived"] is (row["planQty"] is not None)
        assert row["planBasis"] in ("wo", "takt")
        # gapComparable 与 gapQty 必须同步：不可比时差异只能是 None，不能是 0
        if row["gapComparable"]:
            assert row["gapQty"] == pytest.approx(
                row["planQty"] - row["actualPacks"], abs=1.5
            )
        else:
            assert row["gapQty"] is None, f"{code} 不可比却给了差异值"


@pytest.mark.db
def test_takt_split_is_degenerate_and_flagged(client: Any, requires_db: Any) -> None:
    """没有工位定额时，takt 口径必须显示 —，不能套用旧四站的 700 s。"""
    data = assert_envelope(
        _ok(client, "/api/v1/plan/board", plan_basis="takt")
    )
    rows = data["stations"]
    assert rows
    if all(row["quotaSeconds"] is None for row in rows):
        assert all(row["planQty"] is None for row in rows)
        assert all(row["gapComparable"] is False for row in rows)
        assert all(row["gapQty"] is None for row in rows)


# --------------------------------------------------------------------------- #
# 门禁                                                                        #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_gates_never_carry_values(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/plan/board"))
    gates = data["gates"]
    assert len(gates) >= 1

    for gate in gates:
        assert gate["id"] and gate["name"] and gate["statusText"]
        assert gate["status"] in ("ready", "partial", "blocked")
        # 门禁只解释「缺什么」，绝不产出数值（否则前端会当成真指标渲染）
        assert gate["value"] is None, gate["id"]
        assert gate["proxyValue"] is None, gate["id"]
        if gate["status"] != "ready":
            assert gate["missing"], f"{gate['id']} 未就绪却没说明缺什么"

    assert data["caveats"], "口径提醒不能为空"


@pytest.mark.db
def test_sections_sql_is_read_only(client: Any, requires_db: Any) -> None:
    from services import plan_service

    data = assert_envelope(_ok(client, "/api/v1/plan/board"))
    window = data["window"]
    sections = plan_service.sections_sql(start=window["start"], stop=window["stop"])

    assert sections
    forbidden = ("INSERT ", "UPDATE ", "DELETE ", "MERGE ", "DROP ", "EXEC ", "TRUNCATE ")
    for name, sql in sections.items():
        text = sql.strip().upper()
        assert text.startswith(("SELECT", "WITH")), name
        for word in forbidden:
            assert word not in text, f"{name} 出现写操作 {word}"


# --------------------------------------------------------------------------- #
# 工单与口径                                                                  #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_orders_page(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/v1/plan/orders", page=1, size=5)
    rows = payload["data"]
    assert isinstance(rows, list) and rows
    assert len(rows) <= 5
    assert payload["meta"]["total"] >= len(rows)
    first = rows[0]
    assert first["orderCode"]
    # 等级与前端 LEVEL_META 一一对应，少一个前端就会渲染成空白标签
    assert first["risk"]["level"] in (
        "high",
        "mid",
        "low",
        "overdue",
        "onTime",
        "done",
        "unknown",
    )


@pytest.mark.db
def test_caliber_lists_station_naming_diff(client: Any, requires_db: Any) -> None:
    data = assert_envelope(_ok(client, "/api/v1/plan/caliber"))
    naming = data["stationNaming"]

    assert naming["names"], "工位命名表为空"
    assert all(code.startswith("P") for code in naming["names"])
    assert not (LEGACY_STATIONS & set(naming["names"]))
    assert naming["note"]
    differs = {item["code"]: item for item in naming["differs"]}
    for code, item in differs.items():
        # 差异表必须真的「不同」，否则就是抄错了
        assert item["db"] != item["doc"], code
        assert item["db"] == naming["names"][code], code


def test_bad_anchor_mode_rejected(client: Any) -> None:
    response = client.get("/api/v1/plan/board", params={"anchor": "sideways"})
    assert response.status_code in (400, 422), response.text


# --------------------------------------------------------------------------- #
# 入参校验：静默的空集比报错危险得多                                            #
# --------------------------------------------------------------------------- #
def test_unknown_station_is_rejected_not_silently_empty(client: Any) -> None:
    """不存在的工位编码必须报 400，不能返回 0 行。

    工位是个封闭集合；放过去的话 SQL 老老实实返回 0 行，页面会显示「一片空白」，
    用户读到的是「这段时间没生产」，而不是「我打错了」。
    """
    response = client.get("/api/v1/plan/board", params={"station": "ZZZZZZ"})

    assert response.status_code == 400, response.text
    error = assert_envelope(response.json(), code=40001)
    assert "ZZZZZZ" in error["message"]
    assert "P0010A" in error["hint"] and "P0260A" in error["hint"], error


def test_blank_station_still_means_whole_line() -> None:
    """空串必须放行（= 全线）。拦下来会让默认视图直接 400。"""
    from services import plan_service

    assert plan_service._require_station("") == ""
    assert plan_service._require_station("   ") == ""
    assert plan_service._require_station(" P0010A ") == "P0010A"


def test_start_and_window_are_mutually_exclusive(client: Any) -> None:
    """两个都能定窗口左端，同时给必须报错而不是静默丢掉一个。"""
    response = client.get(
        "/api/v1/plan/board", params={"start": "2026-11-01", "window": "-7d"}
    )

    assert response.status_code == 400, response.text
    error = assert_envelope(response.json(), code=40001)
    assert "互斥" in error["message"]
    assert "window" in error["hint"]


def test_start_without_stop_is_rejected(client: Any) -> None:
    """只给 start 会让窗口宽度变 0，所有聚合都是 0 —— 页面像「这段时间没产量」。"""
    response = client.get("/api/v1/plan/board", params={"start": "2026-11-01"})

    assert response.status_code == 400, response.text
    error = assert_envelope(response.json(), code=40001)
    assert "宽度为 0" in error["message"]


@pytest.mark.parametrize("window", ["-1min", "-7d", "-2.5h"])
def test_relative_window_is_accepted(window: str) -> None:
    """``start`` 位置也能放相对跨度；只要不是「起点 + 跨度」混用就合法。"""
    from routes.api_v1._params import pick_span

    assert pick_span(window, "") == window
    assert pick_span("", window) == window
    with pytest.raises(Exception):  # noqa: PT011 - 只关心「被拦住了」
        pick_span("2026-11-01", window)


# --------------------------------------------------------------------------- #
# 只读守卫：必须真的拦住，而不是只做字符串检查                                  #
# --------------------------------------------------------------------------- #
def test_query_guard_blocks_before_any_sql_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    """守卫要在 ``query`` **之前**跑。顺序反了就等于没有守卫。"""
    from core.api_errors import ApiError, ErrorCode
    from services import data_service, plan_service

    class _FakeKernel:
        def __init__(self) -> None:
            self.queried = False

        @staticmethod
        def guard(sql: str) -> Any:
            ok = sql.strip().upper().startswith(("SELECT", "WITH"))
            return type("Check", (), {"ok": ok, "errors": [] if ok else ["只允许 SELECT"]})()

        def query(self, sql: str, max_rows: int = 0) -> Any:
            self.queried = True
            raise AssertionError("守卫没拦住，SQL 已经发出去了")

    kernel = _FakeKernel()
    monkeypatch.setattr(data_service, "available", lambda: {"configured": True})
    monkeypatch.setattr(data_service, "kernel", lambda: kernel)

    with pytest.raises(ApiError) as info:
        plan_service._query("DELETE FROM dbo.Pack_Foo")

    assert info.value.code == ErrorCode.SQL_FORBIDDEN
    assert kernel.queried is False


@pytest.mark.db
def test_every_real_section_passes_the_guard(requires_db: Any) -> None:
    """逐段跑真守卫。

    守卫挂在 ``_query`` 里，被拒的段会被 ``_fetch`` 静默降级成空表 ——
    所以「段落被拒」看起来就像「这段时间没数据」，只有逐段自检才能发现。
    """
    from services import plan_service

    window = plan_service.window_of("", "")
    sections = plan_service.sections_sql(start=window["start"], stop=window["stop"])

    assert sections
    for name, sql in sections.items():
        plan_service._guard(sql)  # 抛 SQL_FORBIDDEN 就是回归


# --------------------------------------------------------------------------- #
# 降级信息：必须随信封一起透传                                                  #
# --------------------------------------------------------------------------- #
@pytest.mark.db
def test_orders_meta_carries_degraded(client: Any, requires_db: Any) -> None:
    payload = _ok(client, "/api/v1/plan/orders", page=1, size=5)

    degraded = payload["meta"]["degraded"]
    assert isinstance(degraded, list)
    for item in degraded:
        # 形状与 ``plan_service._fetch`` / ``downtime._fetch`` 完全一致
        assert set(item) == {"section", "code", "message", "hint"}
        assert isinstance(item["code"], int)


def test_both_modules_report_the_same_store_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """库里没密码时两个模块必须回同一个错误码与同一句提示。

    否则前端为了「库里没配置」要分两种处理，而用户看到的其实是同一件事。
    """
    from services import data_service, downtime_insight_service, plan_service

    monkeypatch.setattr(
        data_service, "available", lambda: {"configured": False, "reason": "单测模拟"}
    )

    seen = []
    for module in (plan_service, downtime_insight_service):
        with pytest.raises(Exception) as info:  # noqa: PT011 - 下面断言具体类型
            module._kit()
        exc = info.value
        assert getattr(exc, "code", None) is not None, exc
        seen.append((str(exc.code), exc.message, exc.hint))

    assert seen[0] == seen[1], seen


@pytest.mark.db
def test_mixed_order_types_use_correct_production_source(client: Any, requires_db: Any) -> None:
    """模组/电芯工单不能再到 Pack_BatteryPackInfo 里找产出。

    真实库：GD26112000009-9 是模组工单，ERP ProducedQty=406，
    Module_ModuleInfo 也正好 406 条；Pack_BatteryPackInfo 为 0。
    """
    items = assert_envelope(_ok(client, "/api/v1/plan/orders", size=500))
    rows = {row["orderCode"]: row for row in items}

    module = rows["GD26112000009-9"]
    assert module["orderType"] == 2
    assert module["producedQty"] == 406
    assert module["mesQty"] == 406
    assert module["productionQty"] == 406
    assert module["qualityKnown"] is False
    assert module["goodQty"] is None
    assert module["shortfallQty"] == 69
    assert module["attainment"] == pytest.approx(406 / 475, abs=1e-4)

    pack = rows["GD26112000008-10"]
    assert pack["orderType"] == 4
    assert pack["producedQty"] == 77
    assert pack["mesQty"] == 77
    assert pack["qualityKnown"] is True
    assert pack["goodQty"] == 42
    assert pack["productionQty"] == 77

    cell = rows["GD26112000011-9"]
    assert cell["orderType"] == 1
    assert cell["producedQty"] == 13444
    assert cell["mesQty"] == 13444
    assert cell["qualityKnown"] is False
    assert cell["goodQty"] is None
