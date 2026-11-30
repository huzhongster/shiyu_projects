# -*- coding: utf-8 -*-
"""真实数据库只读连通（``pytest -m db``）。"""
from __future__ import annotations

import pytest

pytestmark = [pytest.mark.db]


def test_schema_counts_match_dictionary(requires_db: None) -> None:
    from subagents.core.sql_guard import run_readonly_sql

    text = str(
        run_readonly_sql(
            "SELECT (SELECT COUNT(*) FROM sys.tables) AS tables, "
            "(SELECT COUNT(*) FROM sys.columns) AS columns"
        )
    )
    assert "153" in text, text[:300]


def test_readonly_account_cannot_write(requires_db: None) -> None:
    from subagents.core.sql_guard import run_readonly_sql

    text = str(run_readonly_sql("DELETE FROM [Pack_BatteryScrew]"))
    assert "被拒绝" in text or "未通过" in text, text[:200]


def test_health_deep_reports_database(client) -> None:
    report = client.get("/health?deep=1").json()
    assert "db" in report, report
    assert report["db"]["probe"]["ok"] is True, report["db"]
