# -*- coding: utf-8 -*-
"""tests/test_ts_tool_identity.py —— ts_query / ts_profile 的设备身份契约。

重点钉住三件事：
1. ``device``（device_code）命中多张子表时**报歧义**，不能静默合并；
2. ``entity``（子表名/uid）解析成唯一 ``tbname`` 后再拼 SQL；
3. 错误提示必须带实际 TDengine 地址，不能写死 127.0.0.1。
"""
from __future__ import annotations

import json

import jac_ts
import pytest

from tools import server_tools


def _invoke(tool, **kwargs) -> dict:
    return json.loads(tool.invoke(kwargs))


def test_device_code_ambiguity_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    # 歧义分支在取数前返回，不需要活体 TDengine
    out = _invoke(server_tools.ts_query, metric="vib_mm_s", device="EAU103FAN061_MA1")
    assert out["ok"] is False
    assert out["kind"] == "ambiguous_device"
    assert len(out["candidates"]) == 3
    assert {c["tbname"] for c in out["candidates"]} == {
        "d_spmt02_eau103fan061_ma1",
        "d_spts02_eau103fan061_ma1",
        "d_spzt02_eau103fan061_ma1",
    }


def test_ts_profile_propagates_ambiguity() -> None:
    out = _invoke(server_tools.ts_profile, metric="vib_mm_s", device="EAU103FAN061_MA1")
    assert out["ok"] is False
    assert out["kind"] == "ambiguous_device"
    assert len(out["candidates"]) == 3


def test_entity_and_device_are_mutually_exclusive() -> None:
    out = _invoke(server_tools.ts_query, metric="vib_mm_s",
                  entity="d_spmt02_eau103fan061_ma1", device="EAU103FAN061_MA1")
    assert out["ok"] is False
    assert out["kind"] == "bad_input"
    assert "只能给一个" in out["error"]


def test_unknown_entity_points_to_devices_command() -> None:
    out = _invoke(server_tools.ts_query, metric="vib_mm_s", entity="NOPE-NOT-A-DEVICE")
    assert out["ok"] is False
    assert out["kind"] == "bad_input"
    assert "devices" in out["error"]


def test_entity_tbname_filters_by_tbname(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def fake_query(sql: str, **_kw):
        seen.append(sql)
        return []

    monkeypatch.setattr(jac_ts, "td_query", fake_query)
    out = _invoke(server_tools.ts_query, metric="vib_mm_s",
                  entity="d_spmt02_eau103fan061_ma1",
                  start="2026-08-13", end="2026-08-13")
    assert out["ok"] is True
    assert out["filters"]["resolved_tbname"] == "d_spmt02_eau103fan061_ma1"
    assert any("tbname = 'd_spmt02_eau103fan061_ma1'" in sql for sql in seen)


def test_device_plus_area_disambiguates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jac_ts, "td_query", lambda *_a, **_k: [])
    out = _invoke(server_tools.ts_query, metric="vib_mm_s",
                  device="EAU103FAN061_MA1", area="SPMT02",
                  start="2026-08-13", end="2026-08-13")
    assert out["ok"] is True
    assert out["filters"]["resolved_tbname"] == "d_spmt02_eau103fan061_ma1"


def test_uid_resolves_to_one_subtable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jac_ts, "td_query", lambda *_a, **_k: [])
    out = _invoke(server_tools.ts_profile, metric="vib_mm_s",
                  entity="SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1",
                  start="2026-08-13", end="2026-08-13")
    assert out["ok"] is True
    assert out["filters"]["resolved_tbname"] == "d_spmt02_eau103fan061_ma1"


def test_empty_result_hint_mentions_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jac_ts, "td_query", lambda *_a, **_k: [])
    out = _invoke(server_tools.ts_query, metric="vib_mm_s",
                  entity="d_spmt02_eau103fan061_ma1",
                  start="2026-08-13", end="2026-08-13")
    assert out["ok"] is True
    assert out["n"] == 0
    assert "devices" in out["hint"]


def test_store_error_hint_uses_actual_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jac_ts, "td_config",
                        lambda: {"url": "http://example.invalid:6041", "database": "paint_ts"})

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(jac_ts, "td_query", boom)
    out = _invoke(server_tools.ts_query, metric="vib_mm_s",
                  entity="d_spmt02_eau103fan061_ma1",
                  start="2026-08-13", end="2026-08-13")
    assert out["ok"] is False
    assert out["kind"] == "store_error"
    assert "http://example.invalid:6041" in out["hint"]
    assert "127.0.0.1" not in out["hint"]


def test_days_means_exact_calendar_days(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jac_ts, "td_query",
                        lambda *_a, **_k: [{"t": "2026-08-13T23:59:00.000+08:00"}])
    start, end = server_tools._as_date_default("", "", days=5)
    assert start.isoformat() == "2026-08-09"
    assert end.isoformat() == "2026-08-13"


def test_inverted_window_is_bad_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jac_ts, "td_query", lambda *_a, **_k: [])
    out = _invoke(server_tools.ts_query, metric="vib_mm_s",
                  entity="d_spmt02_eau103fan061_ma1",
                  start="2026-08-13", end="2026-08-07")
    assert out["ok"] is False
    assert out["kind"] == "bad_input"
    assert "时间窗反了" in out["error"]
