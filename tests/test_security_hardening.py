# -*- coding: utf-8 -*-
"""安全回归：SQL 守卫、下载白名单、CORS、健康信息与附件 disposition。"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "skills" / "_shared") not in sys.path:
    sys.path.insert(0, str(ROOT / "skills" / "_shared"))

import dbkit  # noqa: E402
from subagents.core import sql_guard  # noqa: E402


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * INTO [Pack_Copy] FROM [Pack_BatteryScrew]",
        "SELECT '--' AS x; DELETE FROM [Pack_Route]",
        "SELECT '/*' AS x; DELETE FROM [Pack_Route]",
        "SELECT * FROM [Pack_BatteryScrew], [Pack_NotARealTable]",
        "SELECT 1; -- comment\n DELETE FROM [Pack_Route]",
    ],
)
def test_sql_guard_blocks_known_bypasses(sql: str) -> None:
    for guard in (dbkit.guard, sql_guard.validate_sql):
        result = guard(sql)
        assert result.ok is False, f"{guard.__module__} 放过了：{sql}"
        assert result.errors


def test_sql_guard_allows_normal_select_with_quoted_comment_marker() -> None:
    sql = "SELECT '--not a comment' AS note FROM [Pack_Route]"
    assert dbkit.guard(sql).ok is True
    assert sql_guard.validate_sql(sql).ok is True


def test_download_rejects_data_backup_and_sqlite(client: Any, project_root: Path) -> None:
    backup = project_root / "data" / "backup" / "_security_probe.bak"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_bytes(b"not a real backup")
    try:
        response = client.get("/download", params={"path": str(backup)})
        assert response.status_code == 403, response.text
    finally:
        backup.unlink(missing_ok=True)

    sqlite = project_root / "data" / "store" / "service.sqlite3"
    if sqlite.exists():
        response = client.get("/download", params={"path": str(sqlite)})
        assert response.status_code == 403, response.text


def test_data_health_does_not_expose_password_or_connection(client: Any) -> None:
    response = client.get("/api/v1/data/health")
    assert response.status_code == 200, response.text
    payload = response.json()["data"]
    config = payload.get("config") or {}
    assert "password" not in config
    assert "connection" not in config


def test_wildcard_cors_does_not_enable_credentials(client: Any) -> None:
    response = client.options(
        "/health",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    # 通配源 + credentials 是浏览器规范禁止的组合；必须没有 credentials 头。
    assert response.headers.get("access-control-allow-credentials") is None


def test_html_attachment_is_never_inline() -> None:
    from routes.api_v1.portal import _content_disposition_type

    assert _content_disposition_type(Path("report.html"), True) == "attachment"
    assert _content_disposition_type(Path("report.htm"), True) == "attachment"
    assert _content_disposition_type(Path("photo.png"), True) == "inline"
    assert _content_disposition_type(Path("photo.png"), False) == "attachment"


def test_tools_contain_no_hardcoded_password() -> None:
    for name in ("dump_db.py", "list_prod_tables.py"):
        source = (ROOT / "tools" / name).read_text(encoding="utf-8")
        assert "Read@123456" not in source, name
        assert "172.19.133.110" not in source, name
