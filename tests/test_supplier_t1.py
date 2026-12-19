# -*- coding: utf-8 -*-
"""tests/test_supplier_t1.py —— T1 级供应商六维质量画像（来料/过程/交付/整改/变更/索赔）。

这组用例分两段：

**离线段（不连库）** 钉住口径，因为这几条一旦写错，页面上「看起来很正常」但结论是错的：

1. 六维权重合计 100、每维指标权重合计 100（``conf/supplier_t1_weights.json``）；
2. 窗口天数单一来源：``services.supplier_t1.WINDOW_DAYS`` == 配置里的 ``window.snapshot_days``；
3. 色带映射 A/B→绿、C→黄、D/E→红，**一票否决直接压到红**（不是"评分时扣分"）；
4. 锚点边界按夹具值落档（``anchor_score`` 端点钳位，中间线性插值）；
5. 无数据 ≠ 0 分：某维窗口内没有任何记录记满分 100，而整个 ``metrics`` 为空时各维记中性 80。

**在线段（``slow``）** 钉住页面依赖的事实：重算幂等、红/黄/绿筛选是服务端行为、
单家画像必须带 6 个维度与变更/索赔明细、走势点按时间升序、汇总与列表对得上。

已知数据缺口（不要当 bug「修」）：``mes_supplier_process_sample`` 只覆盖 T2/T3，
T1 一律没有过程样本 → 过程能力维记中性 80、``process.cpkMin`` 为 ``None``。
用例显式断言这个语义，避免有人把「无数据」改成「0 分」。
"""
from __future__ import annotations

from urllib.parse import quote

import pytest

from services import supplier_t1 as svc
from skills._shared import jac_supplier_score as E

BAND_CODES = {"红": "red", "黄": "yellow", "绿": "green"}


@pytest.fixture(scope="module")
def conf() -> dict:
    return svc.load_config()


def _best_metrics(conf: dict) -> dict[str, float]:
    """每个指标取锚点里得分最高的那个 x（即满分点）。"""
    out: dict[str, float] = {}
    for dim in conf["dims"]:
        for ind in dim["indicators"]:
            x, _y = max(ind["anchors"], key=lambda a: (a[1], -a[0]))
            out[ind["key"]] = float(x)
    return out


# ============================================================
# 1) 配置自洽
# ============================================================
def test_six_dims_and_weights_sum_to_100(conf):
    assert len(conf["dims"]) == 6, "必须是六维画像"
    codes = [d["code"] for d in conf["dims"]]
    assert codes == ["incoming", "process", "delivery", "rectify", "change", "claim"]
    total = sum(float(d["weight"]) for d in conf["dims"])
    assert total == pytest.approx(100.0), f"六维权重和 {total} ≠ 100"
    # 权重是评审过的常量，变了要有人负责：来料 28 / 过程 28 / 交付 14 / 整改 10 / 变更 10 / 索赔 10
    assert {d["code"]: float(d["weight"]) for d in conf["dims"]} == {
        "incoming": 28.0, "process": 28.0, "delivery": 14.0,
        "rectify": 10.0, "change": 10.0, "claim": 10.0,
    }


def test_indicator_weights_sum_to_100_per_dim(conf):
    for dim in conf["dims"]:
        assert dim["indicators"], f"{dim['code']} 没有指标"
        got = sum(float(i["weight"]) for i in dim["indicators"])
        assert got == pytest.approx(100.0), f"{dim['code']} 指标权重和 {got}"


def test_every_indicator_has_sorted_anchors(conf):
    for dim in conf["dims"]:
        for ind in dim["indicators"]:
            anchors = ind["anchors"]
            assert len(anchors) >= 2, f"{ind['key']} 锚点太少"
            xs = [float(a[0]) for a in anchors]
            ys = [float(a[1]) for a in anchors]
            assert xs == sorted(xs), f"{ind['key']} 锚点值必须升序"
            assert max(ys) >= 100, f"{ind['key']} 没有满分锚点"
            # 差的锚点必须真的差（<=50），否则该维再怎么劣化也掉不下分
            assert min(ys) <= 50, f"{ind['key']} 没有低分锚点（min={min(ys)}）"


def test_window_days_single_source(conf):
    assert svc.WINDOW_DAYS == int(conf["window"]["snapshot_days"])


def test_scope_is_t1(conf):
    assert conf["scope"]["level_code"] == "T1"
    assert svc.TARGET_LEVEL == "T1"


def test_derivation_rules_present(conf):
    """变更/索赔是派生指标：派生规则必须写在配置里，不能散落在代码里。"""
    der = conf["derivation"]
    assert "让步接收" in der["change"]["iqc_dispositions"]
    assert der["change"]["rectify_sources"], "工程变更来源不得为空"
    assert "退货" in der["claim"]["iqc_dispositions"]
    units = der["claim"]["unit_amount_by_level"]
    assert set(units) >= {"致命", "严重", "轻微"}, units
    assert float(units["致命"]) > float(units["严重"]) > float(units["轻微"]) > 0


def test_dimensions_view_exposes_anchors(conf):
    dims = svc.dimensions()
    assert [d["code"] for d in dims] == [d["code"] for d in conf["dims"]]
    for d in dims:
        for ind in d["indicators"]:
            assert ind["anchors"], f"{ind['key']} 缺少锚点，前端「目标锚点」列会空"


# ============================================================
# 2) 色带与评级
# ============================================================
@pytest.mark.parametrize("grade, band", [
    ("A", "绿"), ("B", "绿"), ("C", "黄"), ("D", "红"), ("E", "红"),
])
def test_band_follows_grade(conf, grade, band):
    assert svc.band_of(grade, cfg=conf) == band


def test_veto_forces_red_band_regardless_of_grade(conf):
    """否决不是扣分，是压档：A 级 + 否决也必须出红灯。"""
    assert svc.band_of("A", veto=True, cfg=conf) == "红"
    assert svc.band_of("E", veto=True, cfg=conf) == "红"


def test_band_code_mapping():
    assert svc.band_code("红") == "red"
    assert svc.band_code("黄") == "yellow"
    assert svc.band_code("绿") == "green"
    # 未知/空一律落到 red：宁可先把供应商标红，也不能因为缺值就显示成绿色
    assert svc.band_code("") == "red"
    assert svc.band_code(None) == "red"


def test_band_order_is_red_first():
    assert svc.BAND_ORDER["红"] < svc.BAND_ORDER["黄"] < svc.BAND_ORDER["绿"]


# ============================================================
# 3) 计分内核（复用 jac_supplier_score）
# ============================================================
def test_all_best_scores_are_full_and_green(conf):
    out = E.compute(_best_metrics(conf), level="T1", cfg=conf)
    assert out["total_score"] == pytest.approx(100.0, abs=0.01)
    assert out["grade"] == "A"
    assert svc.band_of(out["grade"], veto=bool(out["veto_flag"]), cfg=conf) == "绿"


def test_empty_metrics_score_neutral_80_not_zero(conf):
    """"没数据"与"表现差"必须分开：全空 → 80 分中性。"""
    out = E.compute({}, level="T1", cfg=conf)
    assert out["total_score"] == pytest.approx(80.0, abs=0.01)
    assert all(d["score"] == pytest.approx(80.0, abs=0.01) for d in out["dims"])


def test_anchor_boundaries(conf):
    """锚点端点钳位 + 中间插值（挑变更频次这条：0 批满分、8 批 0 分）。"""
    anchors = [[0, 100], [1, 90], [2, 78], [3, 62], [5, 40], [8, 0]]
    assert E.anchor_score(anchors, 0) == pytest.approx(100)
    assert E.anchor_score(anchors, 8) == pytest.approx(0)
    assert E.anchor_score(anchors, 99) == pytest.approx(0), "超上界按端点值，不外推"
    assert E.anchor_score(anchors, -1) == pytest.approx(100)
    mid = E.anchor_score(anchors, 1.5)
    assert 78 < mid < 90, mid


def test_change_and_claim_dims_react_to_metrics(conf):
    """变更批次多 / 索赔金额大 → 这两维必须掉分（否则派生逻辑是摆设）。"""
    clean = _best_metrics(conf)
    dirty = dict(clean)
    dirty.update({"chg_cnt": 6.0, "chg_material_cnt": 4.0,
                  "claim_cnt": 5.0, "claim_amount": 6.0})
    a = {d["code"]: d["score"] for d in E.compute(clean, cfg=conf)["dims"]}
    b = {d["code"]: d["score"] for d in E.compute(dirty, cfg=conf)["dims"]}
    assert b["change"] < a["change"]
    assert b["claim"] < a["claim"]
    assert b["incoming"] == a["incoming"], "变更/索赔不应影响来料维"


def test_veto_caps_grade(conf):
    out = E.compute(_best_metrics(conf), veto_reason="重大不符合项逾期未闭环", cfg=conf)
    assert out["veto_flag"] == 1
    assert out["grade"] == "D"
    assert svc.band_of(out["grade"], veto=True, cfg=conf) == "红"


# ============================================================
# 4) 在线接口（需要活体后端 + MySQL）
# ============================================================
def _data(payload: dict):
    assert payload.get("code") == 0, payload
    return payload.get("data")


@pytest.mark.slow
def test_recompute_is_idempotent(live):
    status, payload = live.post("/api/v1/supplier/t1/recompute", {})
    assert status == 200, payload
    first = _data(payload)
    assert first["suppliers"] >= 1, "T1 供应商至少应有一家"
    status2, payload2 = live.post("/api/v1/supplier/t1/recompute", {})
    assert status2 == 200
    assert _data(payload2)["suppliers"] == first["suppliers"]
    assert _data(payload2)["written"] == _data(payload2)["suppliers"], "同快照重算不应出现重复行"


@pytest.mark.slow
def test_profiles_list_and_band_filter_are_server_side(live):
    status, payload = live.get("/api/v1/supplier/t1/profiles?page_size=50")
    assert status == 200, payload
    rows = _data(payload)
    assert rows, "T1 画像列表为空，画像页会整页空白"
    meta = payload["meta"]
    assert meta.get("snapshotDate"), "列表必须回传快照日"
    stats = meta.get("stats") or {}
    assert set(stats.get("bands") or {}) == {"红", "黄", "绿"}

    # 排序：红 → 黄 → 绿
    order = {b: i for i, b in enumerate(["红", "黄", "绿"])}
    ranks = [order[r["band"]] for r in rows]
    assert ranks == sorted(ranks), [r["band"] for r in rows]

    for band in ("红", "黄", "绿"):
        status, payload = live.get(
            f"/api/v1/supplier/t1/profiles?page_size=50&band={quote(band)}"
        )
        assert status == 200, payload
        got = _data(payload)
        assert all(r["band"] == band for r in got), f"band={band} 混入了别的色带"
        assert len(got) == int(stats["bands"][band]), f"{band} 家数与汇总不符"


@pytest.mark.slow
def test_profile_detail_has_six_dims_and_events(live):
    status, payload = live.get("/api/v1/supplier/t1/profiles?page_size=1")
    assert status == 200
    code = _data(payload)[0]["code"]

    status, payload = live.get("/api/v1/supplier/t1/" + code)
    assert status == 200, payload
    d = _data(payload)
    for key in ("code", "name", "level", "score", "grade", "band", "bandCode",
                "risk", "riskScore", "veto", "dims", "metrics", "process",
                "changeEvents", "claimEvents", "penetration", "snapshotDate"):
        assert key in d, f"画像缺字段 {key}：{sorted(d)}"
    assert d["level"] == "T1"
    assert d["bandCode"] == BAND_CODES[d["band"]]
    assert len(d["dims"]) == 6, [x["code"] for x in d["dims"]]
    assert sum(float(x["weight"]) for x in d["dims"]) == pytest.approx(100.0)
    # 过程能力：T1 在 POC 数据里没有过程样本 → null + 中性分（不是 0 分）
    if d["process"]["cpkMin"] is None:
        process_dim = next(x for x in d["dims"] if x["code"] == "process")
        assert process_dim["score"] == pytest.approx(80.0, abs=0.01)
    # 事件明细字段（为空也要是数组，前端直接 v-for）
    for row in d["changeEvents"]:
        for key in ("eventNo", "source", "refNo", "occurredOn"):
            assert key in row, f"变更事件缺 {key}：{sorted(row)}"
        assert row["source"] in {"iqc", "rectify"}
    for row in d["claimEvents"]:
        for key in ("eventNo", "batchNo", "defectQty", "unitAmount", "amount"):
            assert key in row, f"索赔事件缺 {key}：{sorted(row)}"
        assert row["amount"] >= 0
    pen = d["penetration"] or {}
    assert pen.get("own") is not None
    assert 0 <= float(pen.get("penetration") or 0) <= 100


@pytest.mark.slow
def test_trend_points_are_time_ordered(live):
    status, payload = live.get("/api/v1/supplier/t1/profiles?page_size=1")
    code = _data(payload)[0]["code"]
    status, payload = live.get("/api/v1/supplier/t1/" + code + "/trend?days=90")
    assert status == 200, payload
    d = _data(payload)
    assert d["code"] == code
    dates = [p["date"] for p in d["points"]]
    assert dates == sorted(dates), dates
    for p in d["points"]:
        assert 0 <= float(p["score"]) <= 100
        assert p["band"] in {"红", "黄", "绿"}


@pytest.mark.slow
def test_summary_matches_list(live):
    status, payload = live.get("/api/v1/supplier/t1/summary")
    assert status == 200, payload
    s = _data(payload)
    bands = s["bands"]
    assert sum(bands.values()) == s["total"], (bands, s["total"])

    status, payload = live.get("/api/v1/supplier/t1/profiles?page_size=50&veto_only=1")
    assert status == 200
    veto_rows = _data(payload)
    assert len(veto_rows) == s["veto"]
    assert all(r["veto"] for r in veto_rows)
    assert all(r["band"] == "红" for r in veto_rows), "否决供应商必须是红灯"


@pytest.mark.slow
def test_unknown_supplier_returns_404(live):
    from tests.conftest import assert_envelope  # noqa: PLC0415

    status, payload = live.get("/api/v1/supplier/t1/SUP-T9-999")
    assert status == 404, payload
    assert_envelope(payload, ok=False)
    assert "T1" in (payload.get("message") or ""), "错误信息要说明只对 T1 建模"


@pytest.mark.slow
def test_invalid_band_is_400(live):
    from tests.conftest import assert_envelope  # noqa: PLC0415

    status, payload = live.get("/api/v1/supplier/t1/profiles?band=%E7%B4%AB")
    assert status == 400, payload
    assert_envelope(payload, ok=False)
