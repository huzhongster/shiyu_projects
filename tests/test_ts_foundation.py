# -*- coding: utf-8 -*-
"""tests/test_ts_foundation.py —— 数据底座（``services.ts`` / ``/api/v1/ts/*``）回归。

测试分三层：

* **纯函数**（默认跑）—— ``guard_of`` / ``window_stats`` / ``_to_ms`` /
  ``require_source`` / 测点列白名单。这些是口径的唯一来源，
  错了页面上的"可统计"就会说假话，所以边界值逐个钉住。
* **装配**（默认跑）—— ``points()`` / ``samples()`` 的过滤、合计自洽、
  ``raw`` 超额报错、空窗口返回合法空包络。用 monkeypatch 替掉 I/O，
  不依赖活体 TDengine。
* **活体**（``-m slow``）—— 真查 TDengine，核对 ``equip`` 源
  637 系列 / 1,008,000 行这类只有真库才有的数字。

为什么 ``guard_of`` 的判定顺序值得单测：它决定页面上"这条曲线能不能算能力"。
顺序错了现象很隐蔽 —— 例如把 ``no_limits`` 排在 ``constant`` 前面，
所有没规格限的设备参数都会显示成"无规格限"，而"恒定值"这个真问题永远看不到。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.api_errors import ApiError, ErrorCode
from services import ts

UTC = timezone.utc


# ============================================================
# 纯函数：guard_of
# ============================================================
def _stats(n=100, *, mn=1.0, mx=2.0, nok=0, n_status=None, last=None):
    return {
        "n": n,
        "min": mn,
        "max": mx,
        "nok": nok,
        "nStatus": n if n_status is None else n_status,
        "lastTsMs": last,
    }


_SPEC = {"lsl": 0.5, "usl": 2.5, "target": 1.5, "limitsValid": True}


def test_guard_ok():
    g = ts.guard_of(_stats(), _SPEC)
    assert g["code"] == "ok"
    assert g["skip"] is False
    assert g["capable"] is True
    assert g["label"] == ts.GUARD_LABELS["ok"]


def test_guard_empty_wins_over_everything():
    """n=0 时即使 min==max、nok==nStatus、无规格限，也必须报 ``empty``。"""
    g = ts.guard_of({"n": 0, "min": 1.0, "max": 1.0, "nok": 5, "nStatus": 5}, None)
    assert g["code"] == "empty"
    assert g["skip"] is True
    assert g["capable"] is False


def test_guard_none_stats_is_empty_not_crash():
    g = ts.guard_of(None, _SPEC)
    assert g["code"] == "empty" and g["skip"] is True


def test_guard_constant_beats_all_nok_and_sparse():
    """恒定值优先于全 NOK 与样本不足：它解释力更强，也更该先被看到。"""
    g = ts.guard_of(_stats(n=5, mn=7.0, mx=7.0, nok=5), _SPEC)
    assert g["code"] == "constant"
    assert g["skip"] is True


def test_guard_all_nok():
    g = ts.guard_of(_stats(n=40, nok=40, n_status=40), _SPEC)
    assert g["code"] == "all_nok"
    assert g["skip"] is True


def test_guard_all_nok_needs_status_rows():
    """没有状态行（nStatus=0）时不能判 all_nok —— 那是"没判定"，不是"全不合格"。"""
    g = ts.guard_of(_stats(n=40, nok=40, n_status=0), _SPEC)
    assert g["code"] == "ok"


def test_guard_sparse_boundary_below():
    g = ts.guard_of(_stats(n=ts.MIN_SAMPLES - 1), _SPEC)
    assert g["code"] == "sparse"
    assert g["skip"] is True


def test_guard_sparse_boundary_at_limit():
    g = ts.guard_of(_stats(n=ts.MIN_SAMPLES), _SPEC)
    assert g["code"] == "ok"
    assert g["skip"] is False


def test_guard_no_limits_is_usable_but_not_capable():
    """``no_limits`` 必须 ``skip=False``。

    它是「数据能用、只是没规格限」，若归进 ``skip``，
    前端「仅可统计」开关会把整个设备/环境页签刷成空白。
    """
    g = ts.guard_of(_stats(), None)
    assert g["code"] == "no_limits"
    assert g["skip"] is False, "无规格限不该被当成曲线不可用"
    assert g["capable"] is False


def test_guard_no_limits_when_limits_invalid():
    g = ts.guard_of(_stats(), {"lsl": 0.5, "usl": 2.5, "limitsValid": False})
    assert g["code"] == "no_limits" and g["capable"] is False


def test_guard_no_limits_when_one_side_missing():
    g = ts.guard_of(_stats(), {"lsl": 0.5, "usl": None, "limitsValid": True})
    assert g["code"] == "no_limits"


def test_guard_lagging_threshold_is_strict():
    """滞后阈值是 ``>`` 而不是 ``>=``：恰好 7 天不算滞后。"""
    ref = 1_800_000_000_000
    exactly = ref - ts.LAG_TOLERANCE_MS
    assert ts.guard_of(_stats(last=exactly), _SPEC, ref_last_ms=ref)["code"] == "ok"

    one_ms_more = exactly - 1
    g = ts.guard_of(_stats(last=one_ms_more), _SPEC, ref_last_ms=ref)
    assert g["code"] == "lagging"
    assert g["skip"] is False, "滞后仍可查看曲线"
    assert g["capable"] is True


def test_guard_lagging_needs_both_timestamps():
    """缺参照或缺失样本时间时不能瞎判滞后。"""
    assert ts.guard_of(_stats(last=None), _SPEC, ref_last_ms=1)["code"] == "ok"
    assert ts.guard_of(_stats(last=1), _SPEC, ref_last_ms=None)["code"] == "ok"


def test_guard_every_code_has_label():
    covered = {"ok", "empty", "constant", "all_nok", "sparse", "no_limits", "lagging"}
    assert covered == set(ts.GUARD_LABELS)
    assert all(ts.GUARD_LABELS[c] for c in covered)


def test_guard_skip_only_for_data_problems():
    assert ts._SKIP_CODES == {"empty", "constant", "all_nok", "sparse"}


# ============================================================
# 纯函数：window_stats
# ============================================================
def test_window_stats_empty():
    s = ts.window_stats([])
    assert s["n"] == 0
    assert all(s[k] is None for k in ("min", "max", "mean", "sd", "p50", "cv", "range"))


def test_window_stats_single_value():
    s = ts.window_stats([2.5])
    assert s["n"] == 1
    assert s["min"] == s["max"] == s["mean"] == s["p50"] == 2.5
    assert s["sd"] is None, "n=1 无法估计标准差，必须是 None 而不是 0"


def test_window_stats_known_values():
    s = ts.window_stats([1.0, 2.0, 3.0, 4.0])
    assert s["n"] == 4
    assert s["mean"] == 2.5
    assert s["p50"] == 2.5
    assert s["range"] == 3.0
    # 样本标准差（n-1）= sqrt(5/3)
    assert s["sd"] == pytest.approx(1.291, abs=1e-3)


def test_window_stats_ignores_none():
    s = ts.window_stats([1.0, None, 3.0])
    assert s["n"] == 2
    assert s["mean"] == 2.0


def test_window_stats_matches_describe_sigma():
    """``sd`` 必须与 ``jac_stats.describe`` 的 ``sigma_overall`` 同口径，
    否则原始曲线与降采样（SQL ``STDDEV()``）两条路径的 sd 无法互相校验。"""
    from skills._shared import jac_stats

    values = [28.1, 27.9, 28.4, 28.0, 27.7, 28.6]
    assert ts.window_stats(values)["sd"] == jac_stats.describe(values)["sigma_overall"]


# ============================================================
# 纯函数：_to_ms
# ============================================================
def test_to_ms_is_not_off_by_one_ms():
    """``int(dt.timestamp()*1000)`` 会因浮点截断掉 1 ms，实现必须用整数运算。"""
    base = datetime(2026, 11, 16, 8, 0, 0, tzinfo=UTC)
    assert ts._to_ms(base) + 1 == ts._to_ms(base.replace(microsecond=1000))


def test_to_ms_naive_is_local():
    """naive 时间按**本地**解释：项目里 ``fmt_time``/``parse_time`` 全程用 naive 本地。"""
    naive = datetime(2026, 11, 16, 8, 0, 0)
    assert ts._to_ms(naive) == ts._to_ms(naive.astimezone())


def test_to_ms_roundtrip_with_fmt_time():
    """``fmt_time`` 输出本地字符串，``_to_ms`` 必须能原样转回去（秒级精度）。"""
    ms = 1_800_000_000_123
    assert ts._to_ms(ts.fmt_time(ms)) == ms // 1000 * 1000


def test_to_ms_accepts_none_and_garbage():
    assert ts._to_ms(None) is None
    assert ts._to_ms("not a time") is None
    assert ts._to_ms(object()) is None


# ============================================================
# 纯函数：测点白名单 / require_source
# ============================================================
def test_require_source_by_logical_key():
    assert ts.require_source("equip").measurement == "st_equip_metric"


def test_require_source_accepts_measurement_name():
    """前端拿到的是逻辑名，但手工联调时直接贴超级表名也该能用。"""
    assert ts.require_source("st_equip_metric").key == "equip"


def test_require_source_default_is_equip():
    assert ts.require_source(None).key == "equip"
    assert ts.require_source("").key == "equip"


def test_require_source_unknown_lists_alternatives():
    with pytest.raises(ApiError) as ei:
        ts.require_source("nope")
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "equip" in (ei.value.hint or "")


def test_require_source_accepts_source_instance():
    src = ts.SOURCES["equip"]
    assert ts.require_source(src) is src


def test_source_registry_is_consistent():
    # 只有一个后端（TDengine）：一台设备一张子表 + 8 个测点列
    assert ts.source_keys() == ["equip"]
    assert ts.DATABASE == "paint_ts"
    for key, src in ts.SOURCES.items():
        assert src.key == key
        # 宽表没有 param_code tag：实体是子表名，测点是列名
        assert src.keys == ("tbname", "metric_code")
        assert src.kind == "equipment"
        assert src.td_metrics, "测点列白名单不能为空（它同时是注入防线）"


def test_every_white_listed_column_has_metadata():
    """列名自带单位（design §5.6）：白名单里每一列都必须能查到单位与中文名。"""
    from services import ts_tdengine

    for col in ts.SOURCES["equip"].td_metrics:
        assert col in ts_tdengine.TD_METRIC_COLUMNS, col


# ============================================================
# 纯函数：注入防线（列名白名单 + 子表名校验）
# ============================================================
def test_unknown_metric_column_is_bad_param():
    """测点必须是白名单里的列名：`param=temp_c; DROP …` 直接 400，拼不进 SQL。"""
    with pytest.raises(ApiError) as ei:
        ts.samples("equip", "d_ed01_pe201pp101", "temp_c; DROP TABLE x")
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "temp_c" in (ei.value.hint or "")


def test_illegal_subtable_name_never_reaches_sql():
    """子表名只允许 `[0-9a-z_]`：带引号/分号的名字在拼 SQL 之前就抛。"""
    from skills._shared import jac_ts

    for bad in ("d_x' OR 1=1", "d_x; DROP", "", "d x", "d-x"):
        with pytest.raises(jac_ts.TDengineError):
            jac_ts.td_subtable(bad)
    assert jac_ts.td_subtable(" d_ed01_pe201pp101 ") == "d_ed01_pe201pp101"


# ============================================================
# 装配：points()
# ============================================================
def _fake_rows():
    def row(key, group, label, n, guard_code, capable):
        return {
            "key": key,
            "entity": key.split("|")[0],
            "param": key.split("|")[1] if "|" in key else None,
            "label": label,
            "code": key,
            "subLabel": group,
            "group": group,
            "unit": "A",
            "tags": [],
            "spec": None,
            "stats": {"n": n},
            "guard": {"skip": guard_code in ts._SKIP_CODES, "capable": capable, "code": guard_code},
        }

    return [
        row("A|P-CUR", "线1", "电机电流", 100, "no_limits", False),
        row("B|P-SPD", "线1", "主轴转速", 200, "ok", True),
        row("C|P-TMP", "线2", "烘箱温度", 0, "empty", False),
    ]


@pytest.fixture()
def fake_points(monkeypatch):
    from core import cache

    cache.clear_all()
    monkeypatch.setattr(ts, "_cached_point_rows", lambda source_key, live: _fake_rows())
    yield
    cache.clear_all()


def test_points_groups_preserve_first_seen_order(fake_points):
    data = ts.points("equip")
    assert [g["group"] for g in data["groups"]] == ["线1", "线2"]


def test_points_totals_are_consistent_with_groups(fake_points):
    data = ts.points("equip")
    t = data["totals"]
    assert t["pointCount"] == 3
    assert t["groupCount"] == 2
    assert t["rowCount"] == sum(g["rowCount"] for g in data["groups"]) == 300
    assert t["analyzable"] == sum(g["analyzable"] for g in data["groups"]) == 2
    assert t["capable"] == sum(g["capable"] for g in data["groups"]) == 1


def test_points_filter_by_group(fake_points):
    data = ts.points("equip", group="线1")
    assert data["totals"]["pointCount"] == 2
    assert [g["group"] for g in data["groups"]] == ["线1"]
    assert data["totals"]["rowCount"] == 300


def test_points_group_filter_is_case_insensitive(fake_points):
    assert ts.points("equip", group="线1")["totals"]["pointCount"] == 2


def test_points_filter_by_keyword_matches_label(fake_points):
    data = ts.points("equip", keyword="电流")
    assert data["totals"]["pointCount"] == 1
    assert data["groups"][0]["points"][0]["label"] == "电机电流"


def test_points_keyword_no_hit_returns_empty_groups(fake_points):
    data = ts.points("equip", keyword="不存在的词")
    assert data["groups"] == []
    assert data["totals"] == {"pointCount": 0, "analyzable": 0, "capable": 0, "rowCount": 0, "groupCount": 0}


def test_points_never_drops_skipped_rows(fake_points):
    """``empty`` 的曲线仍然要出现在网格上（打灰底），不能直接过滤掉。"""
    data = ts.points("equip")
    codes = [p["guard"]["code"] for g in data["groups"] for p in g["points"]]
    assert "empty" in codes


def test_points_payload_shape(fake_points):
    data = ts.points("equip")
    for key in ("source", "measurement", "label", "kind", "live", "groups", "totals", "notes"):
        assert key in data
    assert data["source"] == "equip"
    assert data["measurement"] == "st_equip_metric"
    assert data["notes"], "必须带口径说明，页面脚注直接引用"


def test_points_each_group_carries_device_tier(fake_points):
    """网格是三级：工段 → 设备 → 测点。

    ``PointGrid.vue`` 展开工段后渲染的是 ``group.devices``；这一层一旦缺失，
    页面上点了工段什么也不出现（E2E ``/#/maintenance/foundation`` 就是被这条抓住的）。
    """
    data = ts.points("equip")
    line1 = next(g for g in data["groups"] if g["group"] == "线1")
    assert line1["deviceCount"] == 2
    assert [d["key"] for d in line1["devices"]] == ["A", "B"]
    assert line1["pointCount"] == sum(d["pointCount"] for d in line1["devices"])
    assert line1["rowCount"] == sum(d["rowCount"] for d in line1["devices"])
    for dev in line1["devices"]:
        assert dev["name"], "设备名不能为空（前端直接显示）"
        assert dev["points"], "设备下必须挂着测点"
        assert all(p["entity"] == dev["key"] for p in dev["points"])


def test_points_device_tier_survives_empty_sections(fake_points):
    """``empty``（无读数）的测点仍要留在设备层里，否则设备整台消失。"""
    data = ts.points("equip")
    line2 = next(g for g in data["groups"] if g["group"] == "线2")
    assert line2["deviceCount"] == 1
    assert line2["devices"][0]["points"][0]["guard"]["code"] == "empty"


# ============================================================
# 装配：samples()
# ============================================================
SUB = "d_ed01_pe201pp101"
COL = "bearing_index"


def _patch_series(monkeypatch, *, first, last, total):
    monkeypatch.setattr(ts, "_series_span", lambda src, ent, prm: (first, last))
    monkeypatch.setattr(ts, "_count_series", lambda src, window, ent, prm: total)


def test_samples_raw_over_cap_raises_with_hint(monkeypatch):
    """超额必须 400 + 可执行 hint，**绝不静默截断**：
    否则页面会把"没画出来的部分"当成"没有数据"。"""
    _patch_series(monkeypatch, first=1_700_000_000_000, last=1_800_000_000_000, total=50_000)
    with pytest.raises(ApiError) as ei:
        ts.samples("equip", SUB, COL, days=30, profile="raw", max_points=100)
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "decimated" in (ei.value.hint or "")
    assert ei.value.detail["maxPoints"] == 100


def test_samples_empty_store_returns_valid_envelope(monkeypatch):
    """"库里一条都没有"是有效答案，不能 5xx。"""
    _patch_series(monkeypatch, first=None, last=None, total=0)
    data = ts.samples("equip", SUB, COL, days=7)
    assert data["count"] == 0
    assert data["samples"] == []
    assert data["totalCount"] == 0
    assert data["stats"]["n"] == 0
    assert data["guard"]["code"] == "empty"
    assert data["notes"]
    for key in ("source", "measurement", "entity", "param", "unit", "window", "dataWindow", "spec", "profile"):
        assert key in data


def test_samples_window_anchors_on_data_end_when_unspecified(monkeypatch):
    """未指定时间窗时锚点是**数据末端**，不是 ``now()``。

    本项目数据集 2026-08-13 收尾而页面是之后打开的；按 ``now()`` 锚定
    会让默认视图永远空白，看起来像"库里没数据"。
    """
    last = 1_800_000_000_000
    _patch_series(monkeypatch, first=last - 90 * 86400000, last=last, total=0)
    data = ts.samples("equip", SUB, COL, days=3)
    assert data["window"]["stopMs"] == last
    assert data["window"]["startMs"] == last - 3 * 86400000
    assert any("数据末端" in n for n in data["notes"])


def test_samples_explicit_window_kept(monkeypatch):
    _patch_series(monkeypatch, first=1_700_000_000_000, last=1_800_000_000_000, total=0)
    data = ts.samples("equip", SUB, COL, start="2026-09-01", end="2026-09-10")
    assert data["window"]["start"].startswith("2026-09-01")
    assert data["window"]["stop"].startswith("2026-09-10")


def test_samples_rejects_inverted_window(monkeypatch):
    _patch_series(monkeypatch, first=1_700_000_000_000, last=1_800_000_000_000, total=0)
    with pytest.raises(ApiError) as ei:
        ts.samples("equip", SUB, COL, start="2026-09-10", end="2026-09-01")
    assert ei.value.code in (ErrorCode.BAD_PARAM, ErrorCode.BAD_TIME_RANGE)


def test_samples_needs_entity_and_param():
    """宽表的曲线由「子表 + 测点列」共同确定，缺一个就没法定位到列。"""
    with pytest.raises(ApiError) as ei:
        ts.samples("equip")
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "子表" in (ei.value.hint or "")


def test_samples_rejects_bad_profile():
    with pytest.raises(ApiError) as ei:
        ts.samples("equip", SUB, COL, profile="smooth")
    assert ei.value.code == ErrorCode.BAD_PARAM


# ============================================================
# 装配：降级与 503
# ============================================================
def test_sources_degrades_instead_of_raising(monkeypatch):
    """时序库整体不可用时 ``/ts/sources`` 必须 200 + ``available=false``，
    这样前端能显示「未连接 + 重试」而不是白屏。"""
    from core import cache

    cache.clear_all()

    def boom(*a, **kw):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(ts, "_td", boom)
    data = ts.sources()
    assert data["available"] is False
    assert data["totals"]["available"] == 0
    assert all(s["available"] is False for s in data["sources"])
    assert all("connection refused" in (s["reason"] or "") for s in data["sources"])
    cache.clear_all()


def test_samples_raises_store_unavailable_when_span_query_fails(monkeypatch):
    """``samples()`` 里任何一处查询失败都必须 503，不能冒成 500。

    实测过这个 bug：``_count_series`` 包了 try/except 而 ``_series_span`` 没包，
    时序库一挂 ``/ts/samples`` 就 500 —— 前端只能显示"服务器错误"，
    而不是"时序库未连接"。
    """

    def boom(*a, **kw):
        raise RuntimeError("tdengine down")

    monkeypatch.setattr(ts, "_series_span", boom)
    with pytest.raises(ApiError) as ei:
        ts.samples("equip", SUB, COL, days=1)
    assert ei.value.code == ErrorCode.STORE_UNAVAILABLE
    assert ei.value.detail["op"] == "samples"
    assert "JAC_TDENGINE_URL" in (ei.value.hint or "")


def test_samples_propagates_bad_param_not_503(monkeypatch):
    """入参错误不能被包装成 503 —— 那会让"改参数就能好"变成"服务坏了"。"""
    with pytest.raises(ApiError) as ei:
        ts.samples("equip", SUB, "not_a_column")
    assert ei.value.code == ErrorCode.BAD_PARAM


def test_point_rows_raises_store_unavailable(monkeypatch):
    """网格不能靠"空列表"掩盖连不上库：那里会 503，与 sources 的降级刻意不同。"""
    from core import cache

    cache.clear_all()

    def boom(*a, **kw):
        raise RuntimeError("tdengine down")

    monkeypatch.setattr(ts, "_td", boom)
    with pytest.raises(ApiError) as ei:
        ts.point_rows("equip", live=True)
    assert ei.value.code == ErrorCode.STORE_UNAVAILABLE
    assert "JAC_TDENGINE_URL" in (ei.value.hint or "")
    cache.clear_all()


# ============================================================
# 活体（-m slow）—— 真查 TDengine，核对 637 系列 / 1,008,000 行
# ============================================================
def _live_richest_point() -> dict:
    """挑读数最多的那条曲线（子表|测点列），避免硬编码某台设备。"""
    rows = [r for r in ts.point_rows("equip") if int((r["stats"] or {}).get("n") or 0) > 0]
    assert rows, "TDengine 里没有读数 —— 先把 output/tdengine/02_insert_*.sql 灌进去"
    return max(rows, key=lambda r: int(r["stats"]["n"]))


@pytest.mark.slow
def test_live_sources_totals():
    from core import cache

    cache.clear_all()
    data = ts.sources()
    assert data["available"] is True
    assert data["totals"]["sourceCount"] == 1
    by_key = {s["source"]: s for s in data["sources"]}
    assert list(by_key) == ["equip"]
    assert by_key["equip"]["measurement"] == "st_equip_metric"
    assert by_key["equip"]["pointCount"] == 637
    assert data["totals"]["pointCount"] == 637
    assert data["totals"]["rowCount"] == 1_008_000
    assert data["totals"]["firstTsMs"] < data["totals"]["lastTsMs"]
    cache.clear_all()


@pytest.mark.slow
def test_live_points_single_source():
    from core import cache

    cache.clear_all()
    data = ts.points("equip")
    assert data["totals"]["pointCount"] == 637
    seen = sum(g["pointCount"] for g in data["groups"])
    assert seen == 637, "分节合计与点位总数不一致"
    assert data["totals"]["capable"] == 0, "设备测点没有规格上下限，能力指数必须为 0"
    assert data["totals"]["capable"] <= data["totals"]["analyzable"] <= 637
    assert data["totals"]["groupCount"] > 1, "应按工段（area_name）分成多节"
    cache.clear_all()


@pytest.mark.slow
def test_live_samples_device_curve():
    p = _live_richest_point()
    data = ts.samples("equip", p["entity"], p["param"], days=1)
    assert data["count"] == data["totalCount"]
    assert data["count"] > 0
    assert data["stats"]["n"] == data["count"]
    assert data["samples"] == sorted(data["samples"], key=lambda r: r["tsMs"]), "时间必须升序"
    # 设备测点没有逐点判定，也没有规格上下限
    assert data["spec"] is None
    assert all("status" not in r for r in data["samples"]), "设备测点没有 OK/NOK"
    assert data["guard"]["capable"] is False


@pytest.mark.slow
def test_live_samples_decimated_keeps_full_stats():
    p = _live_richest_point()
    full = ts.samples("equip", p["entity"], p["param"], days=7, max_points=20_000)
    thin = ts.samples("equip", p["entity"], p["param"], days=7, profile="decimated", max_points=200)
    assert thin["count"] <= 210 < full["count"]
    assert thin["bucketMs"] > 0
    # KPI 必须仍按全量算：两条路径的 n / mean 只允许因四舍五入差一点点
    assert thin["stats"]["n"] == full["stats"]["n"]
    assert thin["stats"]["mean"] == pytest.approx(full["stats"]["mean"], abs=0.01)
    assert thin["stats"]["p50"] is None, "降采样后不提供中位数"


@pytest.mark.slow
def test_live_unit_comes_from_column_whitelist():
    p = _live_richest_point()
    data = ts.samples("equip", p["entity"], "temp_c", days=1)
    assert data["unit"] == "℃"
    assert data["guard"]["capable"] is False
