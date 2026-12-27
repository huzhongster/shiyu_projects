# -*- coding: utf-8 -*-
"""tests/test_toolsnet_sql.py —— ``toolsnet_sql`` 工具的白名单与截断行为（离线）。

钉住的不变量（都是"错了就会让模型看到错误数据"的那一类）：

* schema 白名单只开 ``ACDC``：``master`` / ``TNDC_Legacy`` 一律拒绝；
* 表白名单：曲线二进制表 ``Graph``、旧版 ``*Keys``、事件参数表一律拒绝；
* 正确写法 ``JOIN ACDC.ResultTightening rt`` / 不带 schema 前缀 / ``[ACDC].[Tool]``
  都要放行（否则模型改不动查询）；
* ``max_rows`` 被夹到 1..200，并且实现用 ``limit=cap+1`` 探测截断；
* 截断时 ``truncated: true`` 且 ``rows`` 只回 ``cap`` 行；
* 写操作走真实的 ``_assert_readonly``，返回 ``readonly_guard`` 而不是抛异常；
* 依赖不可用 / SQL 报错各走自己的 ``kind``，提示里带可执行的下一步。
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from core.paths import ensure_skill_path
from tools import server_tools as st


@pytest.fixture()
def captured(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """替换 ``toolsnet_db.query``，记录调用并返回伪造行。"""
    ensure_skill_path()
    import toolsnet_db  # noqa: PLC0415

    calls: list[dict[str, Any]] = []

    def fake_query(sql: str, params: Any = None, *, limit: int | None = None):
        calls.append({"sql": sql, "params": params, "limit": limit})
        n = limit if limit else 3
        return [{"i": i} for i in range(n)]

    monkeypatch.setattr(toolsnet_db, "query", fake_query)
    return calls


def _call(payload: dict[str, Any]) -> dict[str, Any]:
    return json.loads(st.toolsnet_sql.invoke(payload))


# ============================================================
# 注册
# ============================================================
def test_tool_registered() -> None:
    names = [getattr(t, "name", "") for t in st.CUSTOM_TOOLS]
    assert "toolsnet_sql" in names


def test_docstring_states_the_three_traps() -> None:
    doc = st.toolsnet_sql.description or ""
    assert "MAX(ResultDateTime)" in doc, "必须写明时间锚点，否则模型会用当前时间"
    assert "LanguageConstant" in doc, "必须写明 OK/NOK 只按文本常量判定"
    assert "ResultToTool" in doc, "必须写明要经 ResultToTool 桥接枪"


# ============================================================
# 白名单
# ============================================================
@pytest.mark.parametrize(
    "sql,expect",
    [
        ("SELECT * FROM master.sys.tables", "master"),
        ("SELECT * FROM TNDC_Legacy.Result", "TNDC_Legacy"),
        ("SELECT * FROM ACDC.Graph", "Graph"),
        ("SELECT * FROM ACDC.UnBoundGraph", "UnBoundGraph"),
        ("SELECT * FROM ACDC.EventParameterFloat", "EventParameterFloat"),
        # 子查询里的 FROM 也要被抓到
        ("SELECT 1 WHERE 1 IN (SELECT ID FROM master.dbo.sysusers)", "master"),
    ],
)
def test_rejects_out_of_whitelist(sql: str, expect: str, captured) -> None:
    out = _call({"sql": sql})
    assert out["ok"] is False
    assert out["kind"] == "table_not_allowed"
    assert expect in out["error"]
    assert captured == [], "被拒的 SQL 不应该真的发到数据库"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT TOP (5) r.ID FROM ACDC.Result r JOIN ACDC.ResultTightening rt "
        "ON rt.ResultID = r.ID",
        "SELECT TOP (5) * FROM Result r JOIN ResultToTool rtt ON rtt.ResultID = r.ID",
        "SELECT TOP (5) * FROM [ACDC].[Tool]",
        "SELECT TOP (5) * FROM ACDC.Tool tl JOIN ACDC.ResultStatusType st ON 1=1",
        "WITH x AS (SELECT ID FROM ACDC.Result) SELECT TOP (1) * FROM x",
    ],
)
def test_accepts_whitelisted_forms(sql: str, captured) -> None:
    out = _call({"sql": sql})
    assert out["ok"] is True, out
    assert len(captured) == 1


# ============================================================
# 行数上限与截断
# ============================================================
@pytest.mark.parametrize("given,expect", [(5, 6), (200, 201), (9999, 201), (0, 2), (-3, 2)])
def test_max_rows_is_clamped(given: int, expect: int, captured) -> None:
    out = _call({"sql": "SELECT TOP (1) ID FROM ACDC.Result", "max_rows": given})
    assert out["ok"] is True
    assert captured[0]["limit"] == expect, "要用 cap+1 探测截断"
    assert out["truncated"] is True, "伪造行数 = limit，必然判为截断"


def test_truncation_trims_rows_and_sets_note(captured) -> None:
    out = _call({"sql": "SELECT TOP (9) ID FROM ACDC.Result", "max_rows": 3})
    assert out["n_rows"] == 3
    assert out["truncated"] is True
    assert "截断" in out["note"]
    assert out["source"] == "toolsnet"


# ============================================================
# 只读守卫 / 错误翻译
# ============================================================
def test_write_statement_blocked_before_connect() -> None:
    """不注入 fake：真实的 ``_assert_readonly`` 会在 connect 之前拦下。"""
    out = _call({"sql": "DELETE FROM ACDC.Result"})
    assert out["ok"] is False
    assert out["kind"] == "readonly_guard"
    assert "SELECT" in out["hint"]


def test_sql_error_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_skill_path()
    import toolsnet_db  # noqa: PLC0415

    def boom(sql: str, params: Any = None, *, limit: int | None = None):
        raise RuntimeError("Invalid column name 'Foo'.")

    monkeypatch.setattr(toolsnet_db, "query", boom)
    out = _call({"sql": "SELECT TOP (1) Foo FROM ACDC.Result"})
    assert out["ok"] is False
    assert out["kind"] == "sql_error"
    assert "列名" in out["hint"] or "column" in out["hint"].lower()


def test_store_unavailable_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    ensure_skill_path()
    import toolsnet_db  # noqa: PLC0415

    class FakeUnavailable(Exception):
        pass

    FakeUnavailable.__name__ = "ToolsNetUnavailable"

    def boom(sql: str, params: Any = None, *, limit: int | None = None):
        raise FakeUnavailable("ODBC driver not found")

    monkeypatch.setattr(toolsnet_db, "query", boom)
    out = _call({"sql": "SELECT TOP (1) ID FROM ACDC.Result"})
    assert out["ok"] is False
    assert out["kind"] == "store_unavailable"
    assert "db_config" in out["hint"] or "pyodbc" in out["hint"]
