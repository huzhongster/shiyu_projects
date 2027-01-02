# -*- coding: utf-8 -*-
"""tests/test_api_live.py —— 活体后端行为回归（需 8012 在跑，标记 slow）。

本文件的用例几乎全部是**本轮已修缺陷的回归钉子**，钉的不是"功能有没有实现"，
而是"错误分支的契约有没有退化"：

| 用例 | 钉住的缺陷 |
|---|---|
| ``test_unimplemented_endpoint_meta`` | 失败包络缺 ``ts``/``timezone``（→ 全部 501 响应都不合格） |
| ``test_path_traversal_forbidden`` | ``HTTPException(403)`` 曾返回业务码 ``40001``（权限问题伪装成参数问题） |
| ``test_method_not_allowed`` | 405 曾经会走到未定义分支抛 ``NameError`` → 500 |

其余端点当前一律 501（Phase B–D 未交付），因此**只断言包络合法**，
不断言业务数据 —— 那是 ``tools/contract_check.py --mode http`` 的职责。
"""
from __future__ import annotations

import pytest

from conftest import assert_envelope

pytestmark = pytest.mark.slow

#: 当前仍返回 501 的代表性端点（Phase C 已交付的域改用真实数据，见 contract_check）
NYI_ENDPOINTS = [
    "/api/v1/trace/links",
    "/api/v1/spc/limits",
    "/api/v1/oee/readiness",
]


def test_health(live) -> None:
    status, payload = live.get("/health")
    assert status == 200
    assert isinstance(payload, dict)
    checks = payload.get("checks") or {}
    assert "llm_key" in checks, f"/health 应含 checks.llm_key：{sorted(checks)}"
    api = checks.get("api_v1") or {}
    assert api.get("n_endpoints", 0) >= 100, f"端点计数异常：{api}"
    assert api.get("missing") == [], f"必备端点缺失：{api.get('missing')}"


def test_ping(live) -> None:
    status, payload = live.get("/api/v1/ping")
    assert status == 200, payload
    assert_envelope(payload, ok=True)


@pytest.mark.parametrize("path", NYI_ENDPOINTS)
def test_unimplemented_endpoint_meta(live, path: str) -> None:
    """501 必须带**完整 meta**（ts/timezone/trace_id）与 50101，而不是空壳。"""
    status, payload = live.get(path)
    assert status == 501, f"{path} 期望 501，实际 {status}"
    meta = assert_envelope(payload, ok=False)
    assert payload["code"] == 50101, payload
    assert meta["timezone"] == "Asia/Shanghai"
    assert payload["error"]["symbol"] == "NOT_IMPLEMENTED"


def test_path_traversal_forbidden(live) -> None:
    """路径穿越：HTTP 403 且业务码必须是 40301（PATH_FORBIDDEN）。"""
    status, payload = live.get("/download?path=../../etc/passwd")
    assert status == 403, payload
    assert_envelope(payload, ok=False)
    assert payload["code"] == 40301, f"权限问题被降级成参数问题：{payload['code']}"


def test_method_not_allowed(live) -> None:
    """错误方法必须是 405，且不能 500（曾因处理器引用未定义函数而 NameError）。"""
    status, payload = live.post("/health")
    assert status == 405, payload
    assert status != 500
    assert isinstance(payload, dict) and payload.get("code"), "405 也要有包络"


def test_unknown_v1_path(live) -> None:
    status, payload = live.get("/api/v1/__no_such_endpoint__")
    assert status == 404
    assert_envelope(payload, ok=False)
    assert payload["code"] == 40401


def test_unknown_dict_keeps_available_list(live) -> None:
    """未知字典名要把**可用清单**带回去，否则调用方只能去翻代码。"""
    status, payload = live.get("/dict/__no_such_dict__")
    assert status == 404
    assert payload["code"] == 40401
    message = str(payload.get("message") or "")
    assert message, "message 不得为空"
    assert "可用" in message or "字典" in message, f"message 未给出可用清单：{message}"


def test_negative_query_param(live) -> None:
    """非法 query 类型要 400 且能定位到参数，不能 500。"""
    status, payload = live.get("/api/v1/spc/series?limit=__not_an_int__")
    assert status in (400, 501), payload
    if status == 400:
        assert_envelope(payload, ok=False)
        assert payload["code"] in (40001,)
