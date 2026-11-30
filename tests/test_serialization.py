# -*- coding: utf-8 -*-
"""结果集序列化 + 统一信封的形状契约（**零外部依赖**，裸跑必须全绿）。

这两层是所有新接口的公共底座：序列化错了前端拿到 500，信封错了前端要写两套
错误处理。所以断言集中在「形状」而不是具体数值上。
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import uuid
from typing import Any

import pytest

from core.api_errors import ApiError, ErrorCode
from core.serialization import (
    infer_column_types,
    jsonable,
    jsonable_row,
    result_payload,
    rows_to_dicts,
)
from routes.api_v1.envelope import fail, ok, ok_page


# --------------------------------------------------------------------------- #
# jsonable：单值类型收敛
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "value",
    [
        decimal.Decimal("12.35"),
        decimal.Decimal("12"),
        decimal.Decimal("1234567890123456789.123456"),
        dt.datetime(2026, 1, 2, 3, 4, 5),
        dt.date(2026, 1, 2),
        dt.time(3, 4, 5),
        dt.timedelta(seconds=90),
        uuid.UUID(int=0),
        b"\x00\x01\x02",
        [b"a", None],
        {"k": decimal.Decimal("1.5")},
        float("nan"),
    ],
)
def test_jsonable_output_is_always_encodable(value: Any) -> None:
    """一个怪值不能毁掉整个结果集：任何输入都必须能 json.dumps。"""
    json.dumps(jsonable(value))


def test_decimal_keeps_precision() -> None:
    assert jsonable(decimal.Decimal("12")) == 12
    assert jsonable(decimal.Decimal("12.35")) == 12.35
    # 有效位数太多时给字符串，float 会丢精度
    huge = jsonable(decimal.Decimal("1234567890123456789.123456"))
    assert isinstance(huge, str)


def test_temporal_types_become_iso_strings() -> None:
    assert jsonable(dt.datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05"
    assert jsonable(dt.date(2026, 1, 2)) == "2026-01-02"
    assert jsonable(dt.timedelta(seconds=90)) == 90.0


def test_bytes_are_base64_or_truncated_placeholder() -> None:
    assert jsonable(b"\x00\x01\x02") == "AAEC"
    # 超过预算的 blob 只给占位符，不能把响应撑爆
    placeholder = jsonable(b"x" * 100, bytes_budget=10)
    assert "omitted" in placeholder


# --------------------------------------------------------------------------- #
# rows_to_dicts / infer_column_types
# --------------------------------------------------------------------------- #
def test_rows_to_dicts_pads_missing_cells_with_none() -> None:
    """驱动不该给出长短不一的行，但真给了也不能因为缺列就丢键。"""
    rows = rows_to_dicts(["A", "B"], [("x",)])
    assert rows == [{"A": "x", "B": None}]


def test_jsonable_row_uses_declared_headers() -> None:
    assert jsonable_row(["A", "B"], (decimal.Decimal("1"), "y")) == {"A": 1, "B": "y"}


def test_infer_column_types_signals_all_null() -> None:
    types = {item["name"]: item for item in infer_column_types(["A", "B"], [{"A": None, "B": 0}])}
    # 「整列没值」≠「整列是 0」：前者 null + all_null，后者 number
    assert types["A"]["type"] == "null" and types["A"]["all_null"] is True
    assert types["B"]["type"] == "number" and types["B"]["nullable"] is False


def test_infer_column_types_downgrades_mixed_columns() -> None:
    rows = [{"A": 1}, {"A": "x"}]
    assert infer_column_types(["A"], rows)[0]["type"] == "str"
    # number + bool 还算数值，不该降级
    assert infer_column_types(["B"], [{"B": 1}, {"B": True}])[0]["type"] == "number"
    assert infer_column_types(["C"], [{"C": None}, {"C": "s"}])[0]["nullable"] is True


# --------------------------------------------------------------------------- #
# result_payload
# --------------------------------------------------------------------------- #
def test_result_payload_shape() -> None:
    payload = result_payload(
        ["Code", "Torque"],
        [("P001", decimal.Decimal("9.98"))],
        truncated=True,
        latency_ms=12,
        driver="pymssql",
        sql="SELECT 1",
    )
    for key in ("columns", "column_types", "rows", "row_count", "truncated",
                "latency_ms", "driver", "sql"):
        assert key in payload, key
    assert payload["rows"] == [{"Code": "P001", "Torque": 9.98}]
    assert payload["row_count"] == 1
    assert payload["truncated"] is True
    json.dumps(payload)


# --------------------------------------------------------------------------- #
# 信封
# --------------------------------------------------------------------------- #
def test_ok_always_carries_data() -> None:
    assert ok()["data"] is None
    assert "data" in ok()
    payload = ok([1, 2])
    assert payload["code"] == 0 and payload["message"] == "ok"
    assert payload["data"] == [1, 2]
    # meta 有内容才出现，避免每个响应都塞一个空对象
    assert "meta" not in ok()


def test_ok_page_carries_paging_meta() -> None:
    payload = ok_page([1, 2], total=5, page=2, size=2)
    assert payload["data"] == [1, 2]
    assert payload["meta"]["total"] == 5
    assert payload["meta"]["page"] == 2 and payload["meta"]["size"] == 2


def test_fail_uses_null_data_and_error_block() -> None:
    error = fail(ApiError(ErrorCode.SQL_FORBIDDEN, "不许写", hint="只读", detail="DELETE"))
    assert error["code"] == 40301
    assert error["data"] is None
    assert error["error"]["symbol"] == "SQL_FORBIDDEN"
    assert error["error"]["hint"] == "只读"
    assert error["message"] == "不许写"


def test_default_http_status_mapping() -> None:
    """错误码自带 HTTP 状态，路由里不用每次手写 status_code。"""
    assert ApiError(ErrorCode.SQL_FORBIDDEN, "x").http_status == 403
    assert ApiError(ErrorCode.NOT_FOUND, "x").http_status == 404
    assert ApiError(ErrorCode.STORE_UNAVAILABLE, "x").http_status == 503
    assert ApiError(ErrorCode.BAD_PARAM, "x", http_status=422).http_status == 422
