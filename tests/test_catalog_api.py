# -*- coding: utf-8 -*-
"""结构化字典 —— ``catalog_service`` 与仅存的 ``GET /catalog/tables``。

数据字典页面 / 关系推断页面已下线（``/api/v1/dict/*`` 与
``/catalog/{overview,domains,search,tables/{table}}`` 均已删除）。保留本文件是因为
``catalog_service`` 仍是 ``services/spec_store.py``（规格限校验）与质量中心选表的
底层依赖。
"""
from __future__ import annotations

from typing import Any

import pytest

from core.api_errors import ApiError, ErrorCode
from services import catalog_service
from tests.conftest import assert_envelope


# --------------------------------------------------------------------------- #
# 服务层
# --------------------------------------------------------------------------- #
def test_list_tables_returns_briefs() -> None:
    items = catalog_service.list_tables()
    # 返回的是 list[dict]，不是 {"tables": [...]} —— 写错形状会让下游全都拿错
    assert isinstance(items, list) and items
    assert len(items) >= 90
    first = items[0]
    for key in ("table", "comment", "domain", "domain_label", "column_count",
                "primary_keys", "business_key", "is_log"):
        assert key in first, key


def test_list_tables_filters_compose() -> None:
    packed = catalog_service.list_tables(prefix="Pack_")
    assert packed and all(item["table"].startswith("Pack_") for item in packed)

    # 业务域就是表名前缀（Pack / Module / SYS / Factory / Print / LOG / Basic）
    by_domain = catalog_service.list_tables(domain="Pack")
    assert by_domain and all(item["domain"] == "Pack" for item in by_domain)

    by_keyword = catalog_service.list_tables(keyword="screw")
    assert any("screw" in item["table"].lower() for item in by_keyword)


def test_table_detail_exposes_numeric_and_time_columns() -> None:
    detail = catalog_service.table_detail("Pack_BatteryScrew")
    assert detail["table"] == "Pack_BatteryScrew"
    assert detail["columns"]
    # numeric_columns 是**列名字符串列表**，不是列对象
    assert detail["numeric_columns"]
    assert all(isinstance(name, str) for name in detail["numeric_columns"])
    assert any("Torque" in name for name in detail["numeric_columns"])
    assert isinstance(detail["time_columns"], list)
    assert isinstance(detail["enum_columns"], list)


def test_table_detail_without_audit_columns_is_smaller() -> None:
    full = catalog_service.table_detail("Pack_BatteryScrew")
    lean = catalog_service.table_detail("Pack_BatteryScrew", with_audit=False)
    assert len(lean["columns"]) <= len(full["columns"])


def test_unknown_table_raises_40003() -> None:
    with pytest.raises(ApiError) as excinfo:
        catalog_service.table_detail("NoSuchTable")
    assert excinfo.value.code == ErrorCode.UNKNOWN_TABLE


def test_domains_and_stats_agree_on_table_count() -> None:
    domains = catalog_service.domains()
    stats = catalog_service.stats()
    assert sum(item["table_count"] for item in domains) == stats["table_count"]
    assert stats["column_count"] > stats["table_count"]
    assert stats["tables_with_pk"] > 0


def test_search_hits_both_tables_and_columns() -> None:
    payload = catalog_service.search("扭矩")
    assert payload["keyword"] == "扭矩"
    assert payload["total_tables"] + payload["total_columns"] > 0
    for row in payload["columns"][:5]:
        assert {"table", "column", "type", "comment"} <= set(row)


def test_search_requires_a_keyword() -> None:
    with pytest.raises(ApiError) as excinfo:
        catalog_service.search("   ")
    assert excinfo.value.code == ErrorCode.BAD_PARAM


# --------------------------------------------------------------------------- #
# 路由层
# --------------------------------------------------------------------------- #
def test_catalog_routes(client: Any) -> None:
    """只剩下 ``/catalog/tables``：质量中心拿它列真实表。

    字典总览 / 业务域 / 单表详情 / 关键词检索四个端点已随字典与关系推断页面下线，
    服务层函数（``stats`` / ``domains`` / ``search``）仍被 spec_store 与 agent 侧复用，
    所以上面那组服务层用例保持不变。
    """
    tables = assert_envelope(client.get("/api/v1/catalog/tables?prefix=Pack_").json())
    assert isinstance(tables, list) and tables
    assert all("table" in row for row in tables)
