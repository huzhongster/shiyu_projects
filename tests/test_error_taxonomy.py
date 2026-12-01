# -*- coding: utf-8 -*-
"""tests/test_error_taxonomy.py —— 错误码表的**自洽性**（纯离线，不连库不联网）。

这一层的价值：``core/api_errors.py`` 是全站 107 个端点的错误语义真相源，
但它一旦改错，症状极其分散（某个端点忽然返回 400 而不是 403、前端某个错误
分支永远不触发）。把"码表必须满足的代数性质"写成断言，改错时立刻定位。
"""
from __future__ import annotations

import pytest

from core.api_errors import (
    DEFAULT_HINTS,
    HTTP_STATUS,
    HTTP_STATUS_TO_CODE,
    ApiError,
    ErrorCode,
    code_for_http_status,
    default_hint,
    http_status_of,
    is_ok,
    symbol_of,
)


def test_code_table_has_no_duplicates() -> None:
    values = [int(c) for c in ErrorCode]
    assert len(values) == len(set(values)), "存在重复错误码"
    assert int(ErrorCode.OK) == 0


def test_every_code_has_http_status_and_hint() -> None:
    missing_status = [c.name for c in ErrorCode if int(c) not in HTTP_STATUS]
    missing_hint = [c.name for c in ErrorCode if c is not ErrorCode.OK and not DEFAULT_HINTS.get(int(c))]
    assert not missing_status, f"缺 HTTP 映射：{missing_status}"
    assert not missing_hint, f"缺默认 hint：{missing_hint}"


def test_code_prefix_matches_http_class() -> None:
    """4xxxx 必须落 4xx、5xxxx 必须落 5xx —— 段位与状态类必须同侧。

    这条不是形式主义：前端 http.js 用 ``resp.ok`` 决定"要不要读 body"，
    若 5xxxx 配了 400，浏览器/网关会把它当调用方问题，重试逻辑就错了。
    """
    bad: list[str] = []
    for code in ErrorCode:
        if code is ErrorCode.OK:
            continue
        status = http_status_of(int(code))
        if int(code) // 10000 == 4 and not (400 <= status < 500):
            bad.append(f"{code.name}={int(code)} → {status}")
        if int(code) // 10000 == 5 and not (500 <= status < 600):
            bad.append(f"{code.name}={int(code)} → {status}")
    assert not bad, f"码段与状态类不同侧：{bad}"


def test_unknown_code_falls_back_to_500() -> None:
    assert http_status_of(99999) == 500
    assert http_status_of("not-a-number") == 500
    # None 是**例外**：旧端点（/health /meta …）返回裸 JSON，本来就没有 code，
    # 所以 ``int(None or 0)`` 得到 0 → 200。不是静默成功，是“无码即无错”。
    assert http_status_of(None) == 200
    assert symbol_of(99999) == "UNKNOWN"
    assert default_hint(99999) == ""


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (400, ErrorCode.BAD_PARAM),
        (401, ErrorCode.UNAUTHORIZED),
        (403, ErrorCode.PATH_FORBIDDEN),
        (404, ErrorCode.NOT_FOUND),
        (405, ErrorCode.BAD_PARAM),  # 未登记 → 4xx → BAD_PARAM
        (409, ErrorCode.CONFLICT),
        (422, ErrorCode.UNPROCESSABLE),
        (429, ErrorCode.RATE_LIMITED),
        (500, ErrorCode.INTERNAL),
        (501, ErrorCode.NOT_IMPLEMENTED),
        (503, ErrorCode.STORE_UNAVAILABLE),
        (418, ErrorCode.BAD_PARAM),  # 未登记 4xx
        (599, ErrorCode.INTERNAL),  # 未登记 5xx
    ],
)
def test_http_status_to_code(status: int, expected: ErrorCode) -> None:
    """反查表必须让「HTTP 403 + 业务码 40001」这种矛盾不再可能出现。

    修复前的实现是把所有非 404/503 的 ``HTTPException`` 一律塞成 BAD_PARAM，
    于是路径穿越被拒（403）在响应体里写着 40001「参数错误」。
    """
    assert code_for_http_status(status) is expected


def test_http_status_to_code_reverse_consistency() -> None:
    """反查表里的每一项都必须真的映射回同一个 HTTP 状态（双向一致）。"""
    bad = [f"{s}→{c.name}→{http_status_of(int(c))}" for s, c in HTTP_STATUS_TO_CODE.items() if http_status_of(int(c)) != s]
    assert not bad, f"反查表与正查表不一致：{bad}"


def test_is_ok_accepts_frontend_convention() -> None:
    # http.js 里 code 为 0 或 200 都放行；None 视作 0（无码 = 无错）
    assert is_ok(0) and is_ok(200) and is_ok(None)
    assert not is_ok(40001) and not is_ok("x")


def test_api_error_defaults_and_override() -> None:
    err = ApiError(ErrorCode.PATH_FORBIDDEN, "只允许白名单目录")
    assert err.http_status == 403
    assert err.hint == default_hint(ErrorCode.PATH_FORBIDDEN)
    assert err.symbol == "PATH_FORBIDDEN"

    downgraded = ApiError(ErrorCode.NOT_FOUND, "空结果", http_status=200)
    assert downgraded.http_status == 200, "允许显式覆盖状态（空结果降级）"


def test_api_error_payload_shape() -> None:
    """失败包络的硬约束：``data`` 必须存在且为 null，``error`` 段必须齐全。"""
    payload = ApiError(ErrorCode.UNKNOWN_POINT, "点位不存在", detail={"point": "LH-99"}).to_payload(trace_id="tid-123")
    assert payload["code"] == int(ErrorCode.UNKNOWN_POINT)
    assert payload["data"] is None
    assert payload["message"] == "点位不存在"
    assert payload["error"]["symbol"] == "UNKNOWN_POINT"
    assert payload["error"]["detail"] == {"point": "LH-99"}
    assert payload["meta"]["trace_id"] == "tid-123"
