# -*- coding: utf-8 -*-
"""tests/test_envelope.py —— 统一包络与清洗工具的契约（纯离线）。

本文件包含两条**回归钉子**，钉的是本轮真实修复过的缺陷：

1. ``test_error_response_meta_is_complete``
   修复前 ``error_response`` 只放 ``meta={"trace_id": ...}``，骨架期 106/107 个响应
   都是 501 → 等于绝大多数响应的 meta 缺 ``ts``/``timezone``。前端按 ``meta.ts``
   打时间轴、链路追踪按 ``trace_id`` 关联，在错误分支全部拿不到值。
2. ``test_nyi_shape``
   未实现端点必须回 501 + ``50101`` + 明确 phase，而不是 404 —— 404 会被前端
   误读成「接口不存在」并触发路由兜底。
"""
from __future__ import annotations

import json
import re

import pytest

from core.api_errors import ApiError, ErrorCode, bad_param
from routes.api_v1.envelope import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    TZ_NAME,
    as_float,
    clamp_int,
    error_response,
    fail,
    flag,
    fmt_time,
    meta_of,
    nn,
    nn_rows,
    normalize_page,
    nyi,
    ok,
    ok_page,
    parse_time,
    resolve_window,
    round_or_none,
    to_utc_rfc3339,
)

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _body(response) -> dict:
    return json.loads(response.body.decode("utf-8"))


# ============================================================
# 成功包络
# ============================================================
def test_ok_envelope() -> None:
    payload = ok({"a": 1}, trace_id="tid-1", query_ms=12.345)
    assert payload["code"] == 0
    assert payload["data"] == {"a": 1}
    assert set(payload["meta"]) >= {"query_ms", "ts", "trace_id", "cached", "timezone"}
    assert payload["meta"]["trace_id"] == "tid-1"
    assert payload["meta"]["timezone"] == TZ_NAME == "Asia/Shanghai"
    assert payload["meta"]["query_ms"] == 12.35, "query_ms 保留 2 位"
    assert TS_RE.match(payload["meta"]["ts"])


def test_ok_keeps_none_data() -> None:
    """``data=None`` 不被替换成 ``[]``：空结果与"没查到"是两种语义。"""
    assert ok(None)["data"] is None


def test_ok_page_meta() -> None:
    payload = ok_page([{"x": 1}, {"x": 2}], page=2, page_size=2, total=7)
    meta = payload["meta"]
    assert payload["code"] == 0
    assert len(payload["data"]) == 2
    assert (meta["page"], meta["page_size"], meta["total"], meta["pages"]) == (2, 2, 7, 4)


def test_meta_of_extra_merge() -> None:
    meta = meta_of(trace_id="t", extra={"source": "mysql", "stale": True})
    assert meta["source"] == "mysql" and meta["stale"] is True
    assert TS_RE.match(meta["ts"])


# ============================================================
# 失败包络（回归钉子）
# ============================================================
def test_error_response_meta_is_complete() -> None:
    """失败包络的 meta 必须与成功包络同形 —— 不能只有 trace_id。"""
    response = fail(ErrorCode.BAD_PARAM, "参数不合法")
    assert response["code"] == int(ErrorCode.BAD_PARAM)

    resp = error_response(bad_param("limit 越界"), trace_id="tid-fail")
    assert resp.status_code == 400
    body = _body(resp)
    meta = body["meta"]
    for key in ("query_ms", "ts", "trace_id", "cached", "timezone"):
        assert key in meta, f"失败包络 meta 缺 {key}：{sorted(meta)}"
    assert TS_RE.match(meta["ts"]), meta["ts"]
    assert meta["timezone"] == "Asia/Shanghai"
    assert meta["trace_id"] == "tid-fail"
    assert body["data"] is None
    assert body["error"]["symbol"] == "BAD_PARAM"


def test_error_response_accepts_plain_exception() -> None:
    """未捕获的普通异常也要变成合法包络（500 + INTERNAL），不能漏出堆栈页。"""
    resp = error_response(RuntimeError("boom"))
    assert resp.status_code == 500
    body = _body(resp)
    assert body["code"] == int(ErrorCode.INTERNAL)
    assert "boom" in body["message"]
    assert body["meta"]["timezone"] == "Asia/Shanghai"


def test_nyi_shape() -> None:
    resp = nyi("/api/v1/spc/package", phase="B")
    assert resp.status_code == 501
    body = _body(resp)
    assert body["code"] == int(ErrorCode.NOT_IMPLEMENTED) == 50101
    assert "B" in body["message"]
    # 旧写法是 `assert body["error"]["phase"] if "phase" in ... else True` ——
    # 三元表达式的取值是「取到就 assert，取不到就 assert True」，后者永真，
    # 于是 phase 字段整个丢了也不会红。这里改成真断言，并且断言的是
    # **结构化字段** `error.detail.phase`（前端靠它显示「建设中（Phase C）」，
    # 而不是正则去扒中文句子）。
    assert body["error"]["detail"]["phase"] == "B", f"501 必须带 error.detail.phase，实际 {body['error']}"
    assert body["meta"]["ts"], "501 也必须带 ts"


# ============================================================
# 时间工具
# ============================================================
@pytest.mark.parametrize(
    "raw",
    ["2026-11-12", "2026-11-12 08:30", "2026-11-12 08:30:00", "2026-11-12T08:30:00", "2026/11/12"],
)
def test_parse_time_accepts_common_formats(raw: str) -> None:
    dt = parse_time(raw)
    assert dt is not None and dt.year == 2026 and dt.month == 11 and dt.day == 12


def test_parse_time_rejects_garbage() -> None:
    assert parse_time("not-a-date") is None
    assert parse_time(None) is None
    assert parse_time(None, default=None) is None


def test_fmt_time_roundtrip() -> None:
    dt = parse_time("2026-11-12 08:30:00")
    assert fmt_time(dt) == "2026-11-12 08:30:00"
    assert TS_RE.match(fmt_time(dt))
    assert fmt_time(None) is None


def test_to_utc_rfc3339() -> None:
    """InfluxDB 的 ``range(start:)`` 只认 RFC3339 字符串；整数纳秒会静默返回 0 行。"""
    out = to_utc_rfc3339("2026-11-12 08:30:00")
    assert out is not None and out.endswith("Z") and out.startswith("2026-11-12T")


# ============================================================
# 清洗工具
# ============================================================
@pytest.mark.parametrize("token", [None, "", "   ", "\\N", "NULL", "null", "None", "-"])
def test_nn_cleans_null_tokens(token) -> None:
    assert nn(token, default="D") == "D"


def test_nn_keeps_real_value() -> None:
    assert nn("  TQ-011 ") == "TQ-011"
    assert nn(0) == 0  # 0 不是空值


def test_nn_rows_strips_leading_spaces() -> None:
    """源数据 ``mes_equipment.resource_type`` 带前导空格，比较枚举前必须 strip。"""
    rows = nn_rows([{"resource_type": "  工具 ", "note": "\\N"}])
    assert rows == [{"resource_type": "工具", "note": None}]


def test_as_float_and_round() -> None:
    assert as_float("1.5") == 1.5
    assert as_float("\\N") is None
    assert as_float("nan") is None
    assert as_float("inf") is None
    assert round_or_none("1.23456", 2) == 1.23
    assert round_or_none(None) is None


def test_clamp_int() -> None:
    assert clamp_int("5", 1) == 5
    assert clamp_int("abc", 7) == 7
    assert clamp_int(0, 10, lo=1) == 1
    assert clamp_int(10_000, 10, hi=500) == 500


@pytest.mark.parametrize(("raw", "expected"), [(1, True), ("true", True), ("是", True), (0, False), ("0", False), ("", False)])
def test_flag(raw, expected: bool) -> None:
    assert flag(raw) is expected


def test_normalize_page_bounds() -> None:
    # 非法值回退默认；合法值原样；page 下限 1，page_size 上限 MAX_PAGE_SIZE
    assert normalize_page("abc", "abc") == (1, DEFAULT_PAGE_SIZE)
    assert normalize_page(0, 0) == (1, 1), "0 被下限抬到 1，不是回退默认"
    assert normalize_page("3", "50") == (3, 50)
    assert normalize_page(1, 99_999)[1] == MAX_PAGE_SIZE == 500


def test_resolve_window_rejects_inverted_range() -> None:
    """时间窗倒挂必须 40002，不能放它下去拼出空 range 打到 Influx。

    修复前：``GET /spc/series?point=LH-01&start=2026-11-10&end=2026-11-01``
    直接把倒挂窗口传给 Flux，Influx 回 ``cannot query an empty range``，
    接口最终 500。参数写反是**调用方**的错误，回 500 会让人误以为是服务端 bug，
    且 500 在监控里会污染错误率。
    """
    with pytest.raises(ApiError) as ctx:
        resolve_window("2026-11-10", "2026-11-01")
    assert ctx.value.code == ErrorCode.BAD_TIME_RANGE
    assert ctx.value.http_status == 400
    # detail 里要带出两头的时间，否则调用方看不出是哪一端写反了
    assert set(ctx.value.detail) == {"start", "end"}

    # 正常窗口不受影响（同日、以及 start == end 都算合法）
    assert resolve_window("2026-11-01", "2026-11-10").days == 0
    assert resolve_window("2026-11-05", "2026-11-05").start is not None
