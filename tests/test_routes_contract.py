# -*- coding: utf-8 -*-
"""HTTP 契约：登记表 ↔ OpenAPI ↔ 真实响应三层对齐。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from routes.api_v1.envelope import REQUIRED_ENDPOINTS
from tests.conftest import assert_envelope


def test_every_required_endpoint_is_in_openapi(openapi: dict[str, Any]) -> None:
    paths = openapi["paths"]
    missing = [
        f"{method} {path}"
        for method, path in REQUIRED_ENDPOINTS
        if path not in paths or method.lower() not in paths[path]
    ]
    assert not missing, f"未注册的契约端点：{missing}"


def test_openapi_documents_the_envelope(openapi: dict[str, Any]) -> None:
    assert openapi["info"]["title"]
    assert "/api/v1/meta" in openapi["paths"]


# 端到端可打的 GET 用例（路径, 期望 data 关键字）
GET_CASES = [
    ("/api/v1/meta", "service"),
    ("/api/v1/tools", "run_readonly_sql"),
    ("/api/v1/tools/validate_mes_sql", "args"),
    ("/api/v1/skills", "fmg-mes-dict"),
    ("/api/v1/subagents", "mes-"),
    ("/api/v1/queries/oee", "SELECT"),
    ("/api/v1/queries/dashboard?domain=quality", "FPY"),
    ("/api/v1/queries/integration", "SELECT"),
    # --- 表清单（质量中心选表；字典/关系推断页面已下线）---
    ("/api/v1/catalog/tables?prefix=Pack_", "Pack_"),
    # --- 数据 / 导出 ---
    ("/api/v1/data/health", "drivers"),
    ("/api/v1/exports", ""),
    # --- 规范限 / 过程能力 ---
    ("/api/v1/quality/specifications", ""),
    ("/api/v1/quality/specifications/coverage", ""),
    ("/api/v1/quality/capability/dashboard", ""),
    ("/api/v1/quality/overview", "uncovered_tables"),
    # --- 用量 / 人效 ---
    ("/api/v1/usage/summary?days=7", "totals"),
    ("/api/v1/usage/trend?days=7", ""),
    ("/api/v1/usage/pricing", "currency"),
    ("/api/v1/usage/cost?days=7", ""),
    ("/api/v1/efficiency/summary?days=7", "assumptions"),
    ("/api/v1/efficiency/threads?days=7", ""),
    ("/api/v1/efficiency/hourly?days=7", ""),
    # --- 会话 / 附件 ---
    ("/api/v1/conversations", ""),
    ("/api/v1/portal/limits", ""),
]


@pytest.mark.parametrize("path,keyword", GET_CASES)
def test_get_endpoints(client: Any, path: str, keyword: str) -> None:
    response = client.get(path)
    assert response.status_code == 200, response.text
    data = assert_envelope(response.json())
    assert keyword in str(data), f"{path} 返回里没看到 {keyword}"


POST_CASES = [
    ("/api/v1/tools/build_mes_select", {"table": "Pack_BatteryScrew", "top": 5}, "SELECT"),
    ("/api/v1/trace/pack", {"code": "MOCK-CODE-000001"}, "SELECT"),
    ("/api/v1/trace/module", {"code": "M0001"}, "SELECT"),
    ("/api/v1/quality/fpy", {"test_table": "Pack_TestEOL"}, "Pack_TestEOL"),
    ("/api/v1/scaffold/entity", {"table": "Pack_BatteryScrew", "language": "python"}, "class"),
    ("/api/v1/ddl/impact", {"table": "Pack_BatteryScrew", "column": "Torque"}, "影响面"),
    ("/api/v1/ddl/migration", {"table": "Pack_BatteryScrew", "change": "add column Remark2"},
     "迁移"),
    ("/api/v1/skills/fmg-mes-dict/run", {"argv": ["stats"]}, "表"),
]


@pytest.mark.parametrize("path,body,keyword", POST_CASES)
def test_post_endpoints(client: Any, path: str, body: dict[str, Any], keyword: str) -> None:
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    data = assert_envelope(response.json())
    assert keyword in str(data), f"{path} 返回里没看到 {keyword}"


ERROR_CASES = [
    ("GET", "/api/v1/nope", None, 404, 40401),
    ("POST", "/api/v1/tools/nope", {}, 400, 40001),
    ("POST", "/api/v1/tools/describe_mes_table", {"table": "X", "bogus": 1}, 400, 40001),
    ("POST", "/api/v1/skills/nope/run", {}, 400, 40005),
    # 只读守卫在**连库之前**就把写操作拦住，所以这条用例不需要数据库
    ("POST", "/api/v1/data/query", {"sql": "DELETE FROM Pack_BatteryScrew"}, 403, 40301),
    ("POST", "/api/v1/data/query", {"sql": ""}, 422, 40001),
    ("POST", "/api/v1/quality/specifications", {"table": "X", "column": "Y"}, 400, 40001),
    ("GET", "/api/v1/quality/specifications/Pack_BatteryScrew/NoSuchColumn", None, 404, 40401),
    ("POST", "/api/v1/conversations/batch-delete", {"thread_ids": []}, 422, 40001),
    ("GET", "/api/v1/conversations/no-such-thread-xyz", None, 404, 40401),
    ("GET", "/api/v1/exports/no-such-batch-xyz", None, 404, 40401),
]


def test_sop_only_skill_run_is_422(client: Any, monkeypatch: Any) -> None:
    """SOP-only 技能被要求执行 → 422，而不是 500。

    现在 22 个技能全都有脚本，只能临时把一个技能伪装成「没有脚本」来覆盖这条分支。
    """
    from core.skill_bridge import Skill
    from routes.api_v1 import skills as skills_route

    fake = Skill(name="fmg-mes-trace", description="伪装成纯 SOP 技能", directory=Path("."))
    assert fake.has_script is False
    monkeypatch.setattr(skills_route, "discover_skills", lambda: [fake])

    response = client.post("/api/v1/skills/fmg-mes-trace/run", json={})
    assert response.status_code == 422, response.text
    error = assert_envelope(response.json(), code=42201)
    assert error["symbol"]


@pytest.mark.parametrize("method,path,body,status,code", ERROR_CASES)
def test_error_envelope(client: Any, method: str, path: str, body: Any, status: int, code: int) -> None:
    response = client.request(method, path, json=body) if body is not None else client.request(method, path)
    assert response.status_code == status, response.text
    error = assert_envelope(response.json(), code=code)
    assert error["symbol"]


def test_system_routes(client: Any) -> None:
    index = client.get("/")
    assert index.status_code == 200
    assert index.json()["service"]

    health = client.get("/health").json()
    assert health["ok"] is True
    assert "agent" in health

    skills = client.get("/skills").json()
    assert skills["total"] >= 20
    assert skills["executable"] >= 1

    subagents = client.get("/subagents").json()
    assert subagents


def test_download_guard(client: Any, project_root: Any) -> None:
    forbidden = client.get("/download", params={"path": "/etc/passwd"})
    assert forbidden.status_code == 403
    assert_envelope(forbidden.json(), code=40302)

    # data/ 根目录已从下载白名单移除；仅项目 tmp/ 仍允许（报告/导出由各自目录覆盖）。
    inside = project_root / "tmp" / "_contract_probe.txt"
    inside.parent.mkdir(parents=True, exist_ok=True)
    inside.write_text("ok", encoding="utf-8")
    try:
        allowed = client.get("/download", params={"path": str(inside)})
        assert allowed.status_code == 200
        assert allowed.text == "ok"
    finally:
        inside.unlink(missing_ok=True)


def test_conversation_detail_messages_is_a_list(client: Any) -> None:
    """``messages`` 必须是**历史消息数组**，不能被统计里的条数覆盖。

    曾经 ``get_thread`` 最后展开 ``thread_stats()``，而统计里也有一个 ``messages``
    （int），把数组整段盖掉 —— 前端拿到数字，历史记录直接消失。这里钉死类型。
    """
    listing = client.get("/api/v1/conversations", params={"limit": 1})
    assert listing.status_code == 200
    threads = assert_envelope(listing.json())
    if not threads:
        pytest.skip("没有历史会话可查")

    thread_id = threads[0]["thread_id"]
    detail = client.get(f"/api/v1/conversations/{thread_id}")
    assert detail.status_code == 200, detail.text
    data = assert_envelope(detail.json())

    assert isinstance(data["messages"], list), data["messages"]
    assert data["count"] == len(data["messages"])
    assert isinstance(data["turns"], int)
    for message in data["messages"]:
        assert set(message) >= {"ts", "role", "content"}, message
