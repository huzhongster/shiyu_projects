# -*- coding: utf-8 -*-
"""``/api/v1/data/*`` 与 ``/api/v1/exports/*`` —— 需要真实只读库（``-m db``）。

这些用例只读 MES 库（业务上是硬约束：只读账号，写不进去），导出落在
``data/exports/``，用例结束自己删批次，**不往仓库里留垃圾**。
"""
from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import assert_envelope

pytestmark = [pytest.mark.db]

TABLE = "Pack_BatteryScrew"
SQL = f"SELECT TOP 20 * FROM {TABLE}"


# --------------------------------------------------------------------------- #
# /data
# --------------------------------------------------------------------------- #
def test_data_health_exposes_no_secret(client: Any, requires_db: None) -> None:
    """探针要能被前端频繁轮询，所以不打库、也**绝不回显口令**。"""
    data = assert_envelope(client.get("/api/v1/data/health").json())
    assert data["configured"] is True
    assert data["drivers"], data
    assert "password" not in str(data).lower()


def test_query_returns_typed_result_set(client: Any, requires_db: None) -> None:
    response = client.post("/api/v1/data/query", json={"sql": SQL, "title": "冒烟"})
    data = assert_envelope(response.json())
    for key in ("columns", "column_types", "rows", "row_count", "truncated", "driver", "sql"):
        assert key in data, key
    assert data["row_count"] == len(data["rows"])
    assert [item["name"] for item in data["column_types"]] == data["columns"]
    assert data["title"] == "冒烟"


def test_query_reports_truncation(client: Any, requires_db: None) -> None:
    """截断必须是显式标记 —— 前端据此提示「结果不完整」，而不是静默少几行。"""
    response = client.post("/api/v1/data/query", json={"sql": SQL, "max_rows": 3})
    data = assert_envelope(response.json())
    assert data["row_count"] <= 3
    assert data["truncated"] is True


def test_write_sql_is_rejected(client: Any, requires_db: None) -> None:
    for sql in (
        f"DELETE FROM {TABLE}",
        f"UPDATE {TABLE} SET Torque = 0",
        "DROP TABLE Pack_BatteryScrew",
    ):
        response = client.post("/api/v1/data/query", json={"sql": sql})
        assert response.status_code == 403, (sql, response.text)
        assert_envelope(response.json(), code=40301)


def test_bad_column_is_a_fixable_40001(client: Any, requires_db: None) -> None:
    """列名写错属于「用户可修」，要和 503（环境问题）区分开，并且必须给 hint。"""
    response = client.post(
        "/api/v1/data/query",
        json={"sql": f"SELECT NoSuchColumn123 FROM {TABLE}"},
    )
    assert response.status_code == 400, response.text
    error = assert_envelope(response.json(), code=40001)
    assert error["hint"]


def test_profile_and_sample(client: Any, requires_db: None) -> None:
    profiled = assert_envelope(
        client.post("/api/v1/data/profile", json={"sql": SQL, "top_values": 3}).json()
    )
    assert profiled["columns"]
    for item in profiled["columns"]:
        assert "column" in item and "top_values" in item
    # 常量列 / 全空列必须显式列出：它们意味着数据源没采集，而不是真实的 0
    assert isinstance(profiled["constant_columns"], list)
    assert isinstance(profiled["all_null_columns"], list)

    sampled = assert_envelope(client.get(f"/api/v1/data/sample/{TABLE}?n=5").json())
    assert sampled["row_count"] <= 5
    assert sampled["columns"]
    assert sampled["table_meta"]["table"] == TABLE


def test_bundle_keeps_going_when_one_statement_fails(client: Any, requires_db: None) -> None:
    """批量接口的常态是「部分成功」：一条错不该让整页报错。"""
    payload = {"sqls": [SQL, f"SELECT NoSuchColumn123 FROM {TABLE}"], "stop_on_error": False}
    data = assert_envelope(client.post("/api/v1/data/bundle", json=payload).json())
    assert data["statement_count"] == 2
    assert data["ok_count"] == 1
    assert data["failed_count"] == 1
    assert data["statements"][1]["ok"] is False
    assert data["statements"][1]["error"]


# --------------------------------------------------------------------------- #
# 导出（自带清理）
# --------------------------------------------------------------------------- #
def test_export_batch_lifecycle(client: Any, requires_db: None) -> None:
    created = assert_envelope(
        client.post(
            "/api/v1/data/export",
            json={"sql": SQL, "tag": "pytest", "filename": "pytest_export", "max_rows": 10},
        ).json()
    )
    batch = created["batch"]
    try:
        assert created["total_rows"] <= 10
        listing = assert_envelope(client.get("/api/v1/exports").json())
        assert any(item["batch"] == batch for item in listing)

        detail = assert_envelope(client.get(f"/api/v1/exports/{batch}").json())
        assert detail["files"] and detail["files"][0]["sha256"]
        assert detail["files"][0]["download_url"].startswith("/api/v1/exports/")

        download = client.get(detail["files"][0]["download_url"])
        assert download.status_code == 200
        assert "attachment" in download.headers.get("content-disposition", "")
        # 带 BOM 的 UTF-8：不然后 Excel 打开中文表头就是乱码
        assert download.content.startswith(b"\xef\xbb\xbf")
    finally:
        client.delete(f"/api/v1/exports/{batch}")

    gone = client.get(f"/api/v1/exports/{batch}")
    assert_envelope(gone.json(), code=40401)


def test_export_rejects_write_sql(client: Any, requires_db: None) -> None:
    response = client.post("/api/v1/data/export", json={"sql": f"DELETE FROM {TABLE}"})
    assert response.status_code == 403, response.text
    assert_envelope(response.json(), code=40301)
