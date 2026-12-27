# -*- coding: utf-8 -*-
"""tests/test_tightening_api.py —— ``/api/v1/tightening/*`` 活体契约（``-m slow``）。

## 为什么必须有一条"死数"断言

本库 ``ACDC.ResultStatusTypeID`` 在灌数时是**在 54 个状态里均匀随机**分配的：
``OK`` 有两个 ID（0 与 20）、另有一个 ``OK_REPAIRED``。任何按状态或 ID 过滤的
默认值都会让样本量塌掉一个数量级，而页面**照常出图、照常报 Cpk**
—— 数字看着合理，只是全错。

所以这里钉一个与实现无关的物理事实：

    枪 ``C6460834`` 在 2025-12-01 ~ 2026-02-01（含两端）内共有 **129** 条结果
    （12 月 86 条 + 1 月 43 条）。**默认 ``status=all`` 时** ``n`` 必须是 129。

    交叉校验：``status=ok`` 时只剩 **23** 条参与计算 —— 这正是"如果默认按 OK
    过滤，82% 的样本（含全部 NOK）会消失"的证据。

    窗口内 129 条的完整构成为 **23 OK + 32 NOK + 74 other**（``other`` 是
    ``BATCH_INCREMENT`` 之类非拧紧动作，不进合格率分母）。

时间窗必须显式给定：本库 ``MAX(ResultDateTime)`` 是 2026-12-10，而测试机当天
日期与之无关，用"最近 N 天"会拿到空图。

## 其余用例的分工

* ``filters`` / ``series`` / ``spc`` / ``detail`` 只做**结构契约**（前端拿什么键）；
* 错误路径统一走 ``envelope`` 的 ``error.code``（40401 / 40001 / 40002 / 50101）；
* ``rootcause`` 必须是 501 + ``error.detail.phase == "D"``（前端据此渲染空状态）。

ToolsNet 不可达时整组 skip（``conftest`` 的约定：能测的都测了，不是环境没起来
就红一片）。
"""
from __future__ import annotations

import pytest

from tests.conftest import assert_envelope
from tests.auth_helpers import SignedTestClient, cleanup_user, register_and_activate, username

pytestmark = pytest.mark.slow

#: 黄金回归窗口与枪号（与 ``conf/tightening_limits.json`` 的 ``_example`` 一致）
GOLDEN_SERIAL = "C6460834"
GOLDEN_START = "2025-12-01"
GOLDEN_END = "2026-02-01"
GOLDEN_TOTAL = 129          # status=all（默认）
GOLDEN_OK_ONLY = 23         # status=ok —— 仅用于证明"按 OK 过滤会丢样本"


@pytest.fixture(scope="module")
def client():
    """进程内签名 TestClient；ToolsNet 不可达则 skip。"""
    try:
        from skills._shared import toolsnet_db  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"toolsnet_db 导入失败：{type(e).__name__}: {e}")

    try:
        probe = toolsnet_db.available()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"ToolsNet 不可达：{type(e).__name__}: {e}")
    if not probe.get("ok"):
        pytest.skip(f"ToolsNet 未配置或不可用：{probe}")

    try:
        import server  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"server 导入失败：{type(e).__name__}: {e}")
    client = SignedTestClient(server.app)
    name = username("tight")
    resp = register_and_activate(client, name)
    if resp.status_code != 200:
        pytest.skip(f"无法创建进程内签名会话：{resp.status_code} {resp.text[:120]}")
    yield client
    cleanup_user(name)


def _ok(client, url: str, **params) -> dict:
    """GET 并校验成功包络，返回 ``payload['data']``。"""
    resp = client.get(url, params=params or None)
    payload = resp.json()
    assert_envelope(payload, ok=True)
    assert resp.status_code == 200, f"{url} → {resp.status_code}: {payload}"
    return payload["data"]


def _err(client, url: str, **params) -> tuple[int, dict]:
    """GET 并校验失败包络，返回 ``(status_code, error)``。"""
    resp = client.get(url, params=params or None)
    payload = resp.json()
    assert_envelope(payload, ok=False)
    assert payload["data"] is None, "失败响应的 data 必须是 null"
    return resp.status_code, payload["error"]


# ============================================================
# filters —— 前端所有下拉框的数据源
# ============================================================
def test_filters_contract(client) -> None:
    data = _ok(client, "/api/v1/tightening/filters")

    window = data["dataWindow"]
    assert window["count"] > 0
    # 默认时间窗必须锚在数据的 MAX(ResultDateTime)，不是服务器当天
    assert window["max"] >= window["min"]
    assert data["defaults"]["end"] == window["max"], (
        "默认结束时间必须等于 dataWindow.max —— 否则前端'最近 24 小时'会空图"
    )

    assert data["toolCount"] >= 1
    assert data["tools"], "枪清单不能为空"
    first = data["tools"][0]
    for key in ("serial", "name", "maxTorque", "n", "lastTs"):
        assert key in first, f"tools[] 缺 {key}"

    assert {m["key"] for m in data["metrics"]} == {"torque", "angle", "rundown"}
    assert {"raw", "1m", "5m", "15m", "1h"} <= {b["key"] for b in data["buckets"]}
    assert list(data["statusChoices"]) == ["all", "ok", "nok"]
    assert data["defaults"]["status"] == "all", (
        "默认必须是 all —— 本库状态随机分配，按 OK 过滤会丢掉 ~96% 样本"
    )
    # 规格限来源优先级要如实告诉前端（图上要标注）
    assert data["limitsSourcePriority"] == ["serial", "program", "config", "statistical"]


# ============================================================
# 黄金回归：样本量
# ============================================================
def test_cpk_golden_sample_size(client) -> None:
    """``status=all`` 时黄金窗口必须恰好 129 条（12 月 86 + 1 月 43）。"""
    data = _ok(
        client, "/api/v1/tightening/cpk",
        serial=GOLDEN_SERIAL, metric="torque",
        start=GOLDEN_START, end=GOLDEN_END,   # 不传 status → 默认 all
    )
    assert data["status"] == "all"
    assert data["counts"]["nTotal"] == GOLDEN_TOTAL, (
        f"样本量变了：{data['counts']}（期望 nTotal={GOLDEN_TOTAL}）"
    )
    summary = data["summary"]["torque"]
    assert summary["n"] == GOLDEN_TOTAL
    assert summary["n"] <= data["counts"]["nTotal"]


def test_status_filter_shrinks_sample(client) -> None:
    """``status=ok`` 只剩 12 条参与计算 —— 这就是"为什么默认不能按 OK 过滤"。

    ``counts`` 是**过滤前**的窗口构成（仍为 129 / 23 OK / 32 NOK），前端据此
    才能在过滤后仍展示"窗口内原本有多少异常"；真正参与计算的样本量看
    ``summary[key].n``。
    """
    data = _ok(
        client, "/api/v1/tightening/cpk",
        serial=GOLDEN_SERIAL, metric="torque",
        start=GOLDEN_START, end=GOLDEN_END, status="ok",
    )
    assert data["counts"]["nTotal"] == GOLDEN_TOTAL, "counts 描述窗口全量构成"
    assert data["counts"]["nNok"] > 0, "窗口里本来就有 NOK，过滤后也不能抹掉"
    # 自洽：status=ok 时的样本量必须等于窗口 ok 分类数
    assert data["summary"]["torque"]["n"] == data["counts"]["nOk"] == GOLDEN_OK_ONLY
    assert data["summary"]["torque"]["n"] < GOLDEN_TOTAL / 2


# ============================================================
# series —— 实时曲线
# ============================================================
def test_series_returns_three_metrics_from_one_call(client) -> None:
    data = _ok(
        client, "/api/v1/tightening/series",
        serial=GOLDEN_SERIAL, metric="all",
        start=GOLDEN_START, end=GOLDEN_END,
    )
    assert data["metricKeys"] == ["torque", "angle", "rundown"]
    assert data["bucket"] == "raw"
    assert data["range"]["start"].startswith("2025-12-01")
    assert data["range"]["end"].startswith("2026-02-01")

    for key in data["metricKeys"]:
        block = data["metrics"][key]
        assert block["key"] == key
        assert block["unit"] and block["label"]
        assert isinstance(block["points"], list) and block["points"]
        # 规格限来源必须显式给出（statistical 时前端要提示"不可用于能力评估"）
        assert block["limits"]["source"] in (
            "serial", "program", "config", "statistical", "none"
        )
        # 数值不能是字符串（前端 fmtNum 会渲染成 NaN）
        for field in ("mean", "sd"):
            value = block["stats"].get(field)
            assert value is None or isinstance(value, float)
        for point in block["points"][:5]:
            assert isinstance(point["value"], float)
            assert isinstance(point["ts"], str) and len(point["ts"]) == 19


def test_series_points_are_time_ascending(client) -> None:
    data = _ok(
        client, "/api/v1/tightening/series",
        serial=GOLDEN_SERIAL, metric="torque",
        start=GOLDEN_START, end=GOLDEN_END,
    )
    ts = [p["ts"] for p in data["metrics"]["torque"]["points"]]
    assert ts == sorted(ts), "曲线点必须按时间升序（ECharts 折线依赖顺序）"


def test_series_bucket_reduces_points(client) -> None:
    """``bucket=1h`` 的点数必须显著少于 raw，且带桶内极值。"""
    common = {"serial": GOLDEN_SERIAL, "metric": "torque",
              "start": GOLDEN_START, "end": GOLDEN_END}
    raw = _ok(client, "/api/v1/tightening/series", **common)
    hourly = _ok(client, "/api/v1/tightening/series", bucket="1h", **common)
    n_raw = len(raw["metrics"]["torque"]["points"])
    n_hour = len(hourly["metrics"]["torque"]["points"])
    assert n_hour < n_raw, f"1h 桶没减少点数：raw={n_raw} 1h={n_hour}"
    for point in hourly["metrics"]["torque"]["points"][:5]:
        assert {"ts", "value", "n", "min", "max"} <= set(point)
        assert point["min"] <= point["value"] <= point["max"]


# ============================================================
# spc —— 双层限（控制限 + 规格限）
# ============================================================
def test_spc_chart_has_two_limit_layers(client) -> None:
    data = _ok(
        client, "/api/v1/tightening/spc",
        serial=GOLDEN_SERIAL, metric="torque",
        start=GOLDEN_START, end=GOLDEN_END,
    )
    chart = data["charts"]["torque"]
    # ① 3σ 统计控制限（虚线）
    for key in ("cl", "ucl", "lcl", "sigma", "points"):
        assert key in chart, f"控制图缺 {key}"
    assert chart["ucl"] > chart["cl"] > chart["lcl"]
    # ② 规格限（实线，来自 limits 解析）
    assert "spec" in chart
    assert chart["spec"]["source"] in (
        "serial", "program", "config", "statistical", "none"
    )
    # ③ 判异
    assert isinstance(chart["violations"], list)
    assert chart["violationCount"] == len(chart["violations"])
    for hit in chart["hits"][:3]:
        assert {"index", "ts", "value", "rules"} <= set(hit)


# ============================================================
# stats —— 横向比较
# ============================================================
def test_stats_ranks_tools(client) -> None:
    data = _ok(client, "/api/v1/tightening/stats", metric="torque")
    assert data["toolCount"] >= 1
    rows = data["tools"]
    assert [r["n"] for r in rows] == sorted((r["n"] for r in rows), reverse=True), (
        "tools[] 必须按结果数降序（前端直接顺序渲染）"
    )
    row = rows[0]
    for key in ("serial", "n", "nOk", "nNok", "nokRate", "stats", "capability"):
        assert key in row, f"stats.tools[] 缺 {key}"
    assert data["totals"]["n"] == sum(r["n"] for r in rows)
    assert data["limits"]["source"] == "config", (
        "横向比较必须用统一基准线，否则各枪 Cpk 不可比"
    )


# ============================================================
# detail —— 分页明细
# ============================================================
def test_detail_pagination(client) -> None:
    resp = client.get("/api/v1/tightening/detail", params={
        "serial": GOLDEN_SERIAL, "metric": "torque",
        "start": GOLDEN_START, "end": GOLDEN_END,
        "page": 1, "page_size": 5,
    })
    payload = resp.json()
    assert_envelope(payload, ok=True)
    data = payload["data"]
    meta = payload["meta"]

    assert data["total"] == GOLDEN_TOTAL
    assert data["pages"] == -(-GOLDEN_TOTAL // 5)
    assert len(data["items"]) == 5
    # 分页信息同时出现在 data 与 meta（前端 AppPager 读 meta）
    assert meta["page"] == 1
    assert meta["page_size"] == 5
    assert meta["total"] == GOLDEN_TOTAL
    assert meta["pages"] == data["pages"]

    item = data["items"][0]
    for key in ("id", "ts", "serial", "value", "inSpec", "statusConstant", "statusClass"):
        assert key in item, f"detail.items[] 缺 {key}"
    assert isinstance(item["inSpec"], bool)
    assert item["statusClass"] in ("ok", "nok", "other")


def test_detail_last_page(client) -> None:
    """尾页条数 = 129 - 26*5 = 1（用全量窗口，不用 page*size 直接算）。"""
    data = _ok(client, "/api/v1/tightening/detail", **{
        "serial": GOLDEN_SERIAL, "metric": "torque",
        "start": GOLDEN_START, "end": GOLDEN_END, "page": 26, "page_size": 5,
    })
    remaining = GOLDEN_TOTAL - 25 * 5
    assert len(data["items"]) == remaining


# ============================================================
# rootcause —— 必须是 501（前端据此渲染"待接入"空状态）
# ============================================================
def test_rootcause_is_not_implemented(client) -> None:
    status, error = _err(client, "/api/v1/tightening/rootcause", serial=GOLDEN_SERIAL)
    assert status == 501
    assert error["code"] == 50101
    assert error["detail"]["phase"] == "D"
    assert "供应商" in error["hint"]


# ============================================================
# 错误映射
# ============================================================
def test_unknown_serial_is_404(client) -> None:
    status, error = _err(client, "/api/v1/tightening/series", serial="NO_SUCH_GUN")
    assert status == 404
    assert error["code"] == 40401


def test_unknown_metric_is_400(client) -> None:
    status, error = _err(client, "/api/v1/tightening/series", metric="temperature")
    assert status == 400
    assert error["code"] == 40001
    assert "torque" in error["hint"]


def test_reversed_range_is_400(client) -> None:
    status, error = _err(
        client, "/api/v1/tightening/series",
        serial=GOLDEN_SERIAL, start=GOLDEN_END, end=GOLDEN_START,
    )
    assert status == 400
    assert error["code"] == 40002
