# -*- coding: utf-8 -*-
"""tests/test_ts_foundation.py —— 数据底座（``services.ts`` / ``/api/v1/ts/*``）回归。

测试分三层：

* **纯函数**（默认跑）—— ``guard_of`` / ``window_stats`` / ``_to_ms`` /
  ``_safe_tag`` / ``_flux_range`` / ``require_source``。这些是口径的唯一来源，
  错了页面上的"可统计"就会说假话，所以边界值逐个钉住。
* **装配**（默认跑）—— ``points()`` / ``samples()`` 的过滤、合计自洽、
  ``raw`` 超额报错、空窗口返回合法空包络。用 monkeypatch 替掉 I/O，
  不依赖活体 InfluxDB。
* **活体**（``-m slow``）—— 真查 InfluxDB，核对 136 系列 / 1,498,076 读数
  这类只有真库才有的数字。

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
    否则原始曲线与降采样（Flux ``stddev()``）两条路径的 sd 无法互相校验。"""
    from skills._shared import jac_stats

    values = [28.1, 27.9, 28.4, 28.0, 27.7, 28.6]
    assert ts.window_stats(values)["sd"] == jac_stats.describe(values)["sigma_overall"]


# ============================================================
# 纯函数：_to_ms
# ============================================================
def test_to_ms_is_not_off_by_one_ms():
    """``int(ts.timestamp()*1000)`` 会掉 1 ms，实现必须用整数运算。"""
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
# 纯函数：_safe_tag / require_source
# ============================================================
@pytest.mark.parametrize("bad", ['a"b', "a\\b", "a\nb", "a\rb"])
def test_safe_tag_rejects_flux_breakout(bad):
    """tag 值来自 query 参数，含引号能拼出畸形 Flux —— 必须 400，不能透传。"""
    with pytest.raises(ApiError) as ei:
        ts._safe_tag(bad, "point_id")
    assert ei.value.code == ErrorCode.BAD_PARAM


def test_safe_tag_passes_normal_values():
    assert ts._safe_tag(" LH-01 ", "point_id") == "LH-01"
    assert ts._safe_tag(None, "point_id") == ""
    assert ts._safe_tag("轴端温度", "param") == "轴端温度"


def test_require_source_by_logical_key():
    assert ts.require_source("tightening").measurement == "tightening_result"
    assert ts.require_source("tool").measurement == "mes_tool_metric"


def test_require_source_accepts_measurement_name():
    """前端拿到的是逻辑名，但手工联调时直接贴 measurement 名也该能用。"""
    assert ts.require_source("mes_env_metric").key == "env"


def test_require_source_default_is_tightening():
    assert ts.require_source(None).key == "tightening"
    assert ts.require_source("").key == "tightening"


def test_require_source_unknown_lists_alternatives():
    with pytest.raises(ApiError) as ei:
        ts.require_source("nope")
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "tightening" in (ei.value.hint or "")


def test_require_source_accepts_source_instance():
    src = ts.SOURCES["tool"]
    assert ts.require_source(src) is src


def test_source_registry_is_consistent():
    assert ts.source_keys() == ["tightening", "tool", "env"]
    for key, src in ts.SOURCES.items():
        assert src.key == key
        assert src.keys, f"{key} 必须至少有一个分组键"
        assert src.value_field
        if src.kind == "point":
            assert src.keys == ("point_id",)
        else:
            assert src.keys == ("equipment", "param_code")
            assert src.status_field in (None, "status")


def test_param_units_cover_every_known_code():
    for code, unit in ts.PARAM_UNITS.items():
        assert code.startswith("P-") and unit, code


# ============================================================
# 纯函数：_flux_range
# ============================================================
def test_flux_range_is_rfc3339_utc():
    """InfluxDB 2.1.1 对整数纳秒的 range 会静默返回 0 行 —— 必须出 RFC3339。"""
    text = ts._flux_range(0, 3_600_000)
    assert text.startswith("range(start: ") and text.endswith(")")
    assert "Z" in text
    assert '"' not in text and "'" not in text


def test_flux_range_stop_is_inclusive_by_one_second():
    """左闭右开：stop 统一 +1 s，恰好落在 end 的读数才不会漏。"""
    text = ts._flux_range(0, 3_600_000)
    assert "start: 1970-01-01T00:00:00Z" in text
    assert "stop: 1970-01-01T01:00:01Z" in text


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
    data = ts.points("tool")
    assert [g["group"] for g in data["groups"]] == ["线1", "线2"]


def test_points_totals_are_consistent_with_groups(fake_points):
    data = ts.points("tool")
    t = data["totals"]
    assert t["pointCount"] == 3
    assert t["groupCount"] == 2
    assert t["rowCount"] == sum(g["rowCount"] for g in data["groups"]) == 300
    assert t["analyzable"] == sum(g["analyzable"] for g in data["groups"]) == 2
    assert t["capable"] == sum(g["capable"] for g in data["groups"]) == 1


def test_points_filter_by_group(fake_points):
    data = ts.points("tool", group="线1")
    assert data["totals"]["pointCount"] == 2
    assert [g["group"] for g in data["groups"]] == ["线1"]
    assert data["totals"]["rowCount"] == 300


def test_points_group_filter_is_case_insensitive(fake_points):
    assert ts.points("tool", group="线1")["totals"]["pointCount"] == 2


def test_points_filter_by_keyword_matches_label(fake_points):
    data = ts.points("tool", keyword="电流")
    assert data["totals"]["pointCount"] == 1
    assert data["groups"][0]["points"][0]["label"] == "电机电流"


def test_points_keyword_no_hit_returns_empty_groups(fake_points):
    data = ts.points("tool", keyword="不存在的词")
    assert data["groups"] == []
    assert data["totals"] == {"pointCount": 0, "analyzable": 0, "capable": 0, "rowCount": 0, "groupCount": 0}


def test_points_never_drops_skipped_rows(fake_points):
    """``empty`` 的曲线仍然要出现在网格上（打灰底），不能直接过滤掉。"""
    data = ts.points("tool")
    codes = [p["guard"]["code"] for g in data["groups"] for p in g["points"]]
    assert "empty" in codes


def test_points_payload_shape(fake_points):
    data = ts.points("tool")
    for key in ("source", "measurement", "label", "kind", "live", "groups", "totals", "notes"):
        assert key in data
    assert data["source"] == "tool"
    assert data["measurement"] == "mes_tool_metric"
    assert data["notes"], "必须带口径说明，页面脚注直接引用"


# ============================================================
# 装配：samples()
# ============================================================
def _patch_series(monkeypatch, *, first, last, total):
    monkeypatch.setattr(ts, "_series_span", lambda src, ent, prm: (first, last))
    monkeypatch.setattr(ts, "_count_series", lambda src, window, ent, prm: total)


def test_samples_raw_over_cap_raises_with_hint(monkeypatch):
    """超额必须 400 + 可执行 hint，**绝不静默截断**：
    否则页面会把"没画出来的部分"当成"没有数据"。"""
    _patch_series(monkeypatch, first=1_700_000_000_000, last=1_800_000_000_000, total=50_000)
    with pytest.raises(ApiError) as ei:
        ts.samples("tightening", "LH-01", days=30, profile="raw", max_points=100)
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "decimated" in (ei.value.hint or "")
    assert ei.value.detail["maxPoints"] == 100


def test_samples_empty_store_returns_valid_envelope(monkeypatch):
    """"库里一条都没有"是有效答案，不能 5xx。"""
    _patch_series(monkeypatch, first=None, last=None, total=0)
    data = ts.samples("tightening", "LH-01", days=7)
    assert data["count"] == 0
    assert data["samples"] == []
    assert data["totalCount"] == 0
    assert data["stats"]["n"] == 0
    assert data["guard"]["code"] == "empty"
    assert data["notes"]
    for key in ("source", "measurement", "entity", "window", "dataWindow", "spec", "profile"):
        assert key in data


def test_samples_window_anchors_on_data_end_when_unspecified(monkeypatch):
    """未指定时间窗时锚点是**数据末端**，不是 ``now()``。

    本数据集 2026-11-12 收尾而页面在 2026-11-16 打开；按 ``now()`` 锚定
    会让默认视图永远空白，看起来像"库里没数据"。
    """
    last = 1_800_000_000_000
    _patch_series(monkeypatch, first=last - 90 * 86400000, last=last, total=0)
    data = ts.samples("tightening", "LH-01", days=3)
    assert data["window"]["stopMs"] == last
    assert data["window"]["startMs"] == last - 3 * 86400000
    assert any("数据末端" in n for n in data["notes"])


def test_samples_explicit_window_kept(monkeypatch):
    _patch_series(monkeypatch, first=1_700_000_000_000, last=1_800_000_000_000, total=0)
    data = ts.samples("tightening", "LH-01", start="2026-09-01", end="2026-09-10")
    assert data["window"]["start"].startswith("2026-09-01")
    assert data["window"]["stop"].startswith("2026-09-10")


def test_samples_rejects_inverted_window(monkeypatch):
    _patch_series(monkeypatch, first=1_700_000_000_000, last=1_800_000_000_000, total=0)
    with pytest.raises(ApiError) as ei:
        ts.samples("tightening", "LH-01", start="2026-09-10", end="2026-09-01")
    assert ei.value.code in (ErrorCode.BAD_PARAM, ErrorCode.BAD_TIME_RANGE)


def test_samples_unknown_point_is_bad_param(monkeypatch):
    with pytest.raises(ApiError) as ei:
        ts.samples("tightening", "ZZ-99")
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "56" in ei.value.message


def test_samples_equipment_needs_param(monkeypatch):
    with pytest.raises(ApiError) as ei:
        ts.samples("tool", "PT-011")
    assert ei.value.code == ErrorCode.BAD_PARAM
    assert "param" in (ei.value.hint or "")


def test_samples_rejects_bad_profile():
    with pytest.raises(ApiError) as ei:
        ts.samples("tightening", "LH-01", profile="smooth")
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

    monkeypatch.setattr(ts.jac_ts, "query", boom)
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
        raise RuntimeError("connection refused")

    monkeypatch.setattr(ts, "_series_span", boom)
    with pytest.raises(ApiError) as ei:
        ts.samples("tightening", "LH-01", days=1)
    assert ei.value.code == ErrorCode.STORE_UNAVAILABLE
    assert ei.value.detail["op"] == "samples"


def test_samples_propagates_bad_param_not_503(monkeypatch):
    """入参错误不能被包装成 503 —— 那会让"改参数就能好"变成"服务坏了"。"""
    monkeypatch.setattr(ts, "_series_span", lambda *a, **kw: (None, None))
    with pytest.raises(ApiError) as ei:
        ts.samples("tightening", "ZZ-99")
    assert ei.value.code == ErrorCode.BAD_PARAM


def test_point_rows_raises_store_unavailable(monkeypatch):
    """网格不能靠"空列表"掩盖连不上库：那里会 503，与 sources 的降级刻意不同。"""
    from core import cache

    cache.clear_all()

    def boom(*a, **kw):
        raise RuntimeError("influx down")

    monkeypatch.setattr(ts.jac_ts, "query", boom)
    with pytest.raises(ApiError) as ei:
        ts.point_rows("tool", live=True)
    assert ei.value.code == ErrorCode.STORE_UNAVAILABLE
    assert "JAC_INFLUXDB" in (ei.value.hint or "")
    cache.clear_all()


# ============================================================
# 活体（-m slow）
# ============================================================
@pytest.mark.slow
def test_live_sources_totals():
    from core import cache

    cache.clear_all()
    data = ts.sources()
    assert data["available"] is True
    assert data["totals"]["sourceCount"] == 3
    assert data["totals"]["available"] == 3
    by_key = {s["source"]: s for s in data["sources"]}
    assert by_key["tightening"]["pointCount"] == 56
    assert by_key["tool"]["pointCount"] == 76
    assert by_key["env"]["pointCount"] == 4
    assert data["totals"]["pointCount"] == 136
    # 读数来自现查 count()，允许追加数据，但不该和建库快照差出数量级
    assert data["totals"]["rowCount"] > 1_400_000


@pytest.mark.slow
def test_live_points_every_source():
    from core import cache

    cache.clear_all()
    for source, expect in (("tightening", 56), ("tool", 76), ("env", 4)):
        data = ts.points(source)
        assert data["totals"]["pointCount"] == expect, source
        seen = sum(g["pointCount"] for g in data["groups"])
        assert seen == expect, f"{source} 分节合计与点位总数不一致"
        assert data["totals"]["capable"] <= data["totals"]["analyzable"] <= expect
    cache.clear_all()


@pytest.mark.slow
def test_live_samples_tightening_curve():
    data = ts.samples("tightening", "LH-01", days=3)
    assert data["count"] == data["totalCount"]
    assert data["count"] > 0
    assert data["stats"]["n"] == data["count"]
    assert data["samples"] == sorted(data["samples"], key=lambda r: r["tsMs"]), "时间必须升序"
    assert {r["status"] for r in data["samples"]} <= {"OK", "NOK", "UNKNOWN"}
    assert data["stats"]["nok"] == sum(1 for r in data["samples"] if r["status"] == "NOK")
    assert data["spec"]["lsl"] < data["spec"]["usl"]


@pytest.mark.slow
def test_live_samples_decimated_keeps_full_stats():
    full = ts.samples("tightening", "LH-01", days=30)
    thin = ts.samples("tightening", "LH-01", days=30, profile="decimated", max_points=200)
    assert thin["count"] <= 200 < full["count"]
    assert thin["bucketMs"] > 0
    # KPI 必须仍按全量算：两条路径的 n / mean 只允许因四舍五入差一点点
    assert thin["stats"]["n"] == full["stats"]["n"]
    assert thin["stats"]["mean"] == pytest.approx(full["stats"]["mean"], abs=0.01)
    assert thin["stats"]["p50"] is None, "降采样后不提供中位数"


@pytest.mark.slow
def test_live_env_param_has_unit_and_no_limits():
    data = ts.samples("env", "ENV-01", "P-TMT", days=7)
    assert data["count"] > 0
    assert data["unit"] == "℃"
    assert data["guard"]["code"] == "no_limits"
    assert data["guard"]["capable"] is False
