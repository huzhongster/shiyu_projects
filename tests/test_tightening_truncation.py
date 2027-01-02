# -*- coding: utf-8 -*-
"""tests/test_tightening_truncation.py —— 取数上限截断（不碰真库）。

## 这里钉的三件事

1. **多取一行探测**：``_fetch_rows`` 必须用 ``TOP (limit + 1)``，
   这样判断"超没超限"不额外多一次往返；少取一行就会把"正好等于上限"
   误判成"没超限"，多取两行纯属浪费。
2. **超限不报错**：截断后仍然返回最近 ``limit`` 条并出图，
   同时在响应里给 ``truncation`` 块说明"你看到的是哪一段"。
   这比直接 422 更贴合现场用法，但必须让用户**知情**。
3. **口径不外溢**：``stats``（全车间聚合）与 ``detail``（分页）本来就不吃
   原始行，响应里不该出现 ``truncation`` —— 否则前端会给它们挂一条
   永远不触发的黄条。

全部用 monkeypatch 替掉数据源，因此不需要 SQL Server / pyodbc。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest

from services import tightening as tw

SERIAL = "C6460834"
BASE = datetime(2025, 12, 1, 8, 0, 0)


def _fake_rows(n: int) -> list[dict[str, Any]]:
    """按分钟递增造 n 行原始结果（时间升序，与真实返回顺序一致）。"""
    return [
        {
            "ts": BASE + timedelta(minutes=i),
            "torque": 50.0 + (i % 7) * 0.3,
            "angle": 45.0 + (i % 5) * 0.2,
            "rundown": 2700.0 + (i % 11) * 5.0,
            "statusConst": "OK" if i % 4 else "NOK",
        }
        for i in range(n)
    ]


@pytest.fixture()
def patched(monkeypatch):
    """把数据源与机器相关调用全部替掉，返回一个可变配置。"""
    state: dict[str, Any] = {"rows": [], "params": None, "limit": 100}

    def fake_query_all(sql: str, params: Any = None):
        state["params"] = params
        if "TOP (?)" in sql and "ACDC.ResultTightening" in sql and "SerialNumber = ?" in sql:
            return list(state["rows"])
        return []

    monkeypatch.setattr(tw.tn, "query_all", fake_query_all)
    monkeypatch.setattr(tw.tn, "query_one", lambda sql, params=None: None)
    monkeypatch.setattr(tw, "data_window", lambda: {
        "min": "2024-10-06 18:22:04",
        "max": "2026-10-31 15:16:39",
        "count": 100000,
        "defaultHours": 24,
        "anchor": "max(ResultDateTime)",
        "source": "ACDC.Result",
    })
    monkeypatch.setattr(tw, "_resolve_serial", lambda serial=None: SERIAL)
    monkeypatch.setattr(tw, "_tool_meta", lambda serial: {
        "serial": serial, "name": "枪 " + serial, "maxTorque": 60.0,
    })
    monkeypatch.setattr(tw, "_tool_capacity", lambda serial: None)
    monkeypatch.setattr(tw, "limits_of", lambda *a, **k: {
        "lsl": 40.0, "usl": 60.0, "target": 50.0, "source": "config",
        "coverage": 1.0, "programs": 1, "n": 100,
    })
    monkeypatch.setattr(tw, "_max_raw_rows", lambda cfg=None: state["limit"])
    return state


# ============================================================
# 配置与探测
# ============================================================
def test_limit_comes_from_conf_file() -> None:
    """上限读的是 ``series.maxRawRows``，不是代码里的死常量。"""
    cfg = tw.spc.load_limits()
    assert (cfg.get("series") or {}).get("maxRawRows") == 20000
    assert tw._max_raw_rows(cfg) == 20000


def test_fetch_rows_requests_limit_plus_one(patched) -> None:
    """``TOP`` 参数必须是 ``limit + 1``（一次往返同时完成取数与超限判断）。"""
    patched["rows"] = _fake_rows(10)
    rows, meta = tw._fetch_rows(SERIAL, "2025-12-01 00:00:00", "2025-12-02 00:00:00")
    assert patched["params"][0] == patched["limit"] + 1
    assert meta["truncated"] is False
    assert meta["returned"] == len(rows) == 10


# ============================================================
# series
# ============================================================
def test_series_truncates_but_still_returns_data(patched) -> None:
    """超限时返回最近 limit 条 + 黄条信息，**不抛错**。"""
    patched["limit"] = 100
    patched["rows"] = _fake_rows(101)          # 探测到 101 条 → 超限
    data = tw.series(
        serial=SERIAL, metric="torque", hours=24, refresh=True,
    )

    trunc = data["truncation"]
    assert trunc["truncated"] is True
    assert trunc["kind"] == "too_many_points"
    assert trunc["limit"] == 100
    assert trunc["returned"] == 100
    assert trunc["message"], "黄条必须有人话文案"
    assert trunc["hint"]
    # 保留最近 100 条：最老的那一条（索引 0）应被丢掉
    assert trunc["effectiveStart"] == (BASE + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    assert trunc["effectiveEnd"] == (BASE + timedelta(minutes=100)).strftime("%Y-%m-%d %H:%M:%S")
    # range.start 仍是"用户请求的区间起点"，effectiveStart 才是真实覆盖起点
    assert data["range"]["effectiveStart"] == trunc["effectiveStart"]
    assert data["range"]["effectiveStart"] != data["range"]["start"]
    # 图照样有声
    assert data["metrics"]["torque"]["n"] > 0
    assert any("截断" in n for n in data["notes"])


def test_series_within_limit_has_no_truncation(patched) -> None:
    """正好等于上限不算截断（边界不能误报）。"""
    patched["limit"] = 100
    patched["rows"] = _fake_rows(100)
    data = tw.series(serial=SERIAL, metric="torque", hours=24, refresh=True)

    trunc = data["truncation"]
    assert trunc["truncated"] is False
    assert trunc["message"] == ""
    assert not any("截断" in n for n in data["notes"])
    assert data["range"]["effectiveStart"] == (BASE).strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# cpk / spc：截断后结论降级为"仅供参考"
# ============================================================
def test_cpk_marks_capability_provisional(patched) -> None:
    patched["limit"] = 100
    patched["rows"] = _fake_rows(101)
    data = tw.cpk(serial=SERIAL, metric="torque", hours=24, refresh=True)

    assert data["truncation"]["truncated"] is True
    assert data["provisional"] is True
    assert "截断" in data["provisionalReason"]
    assert data["summary"]["torque"]["provisional"] is True


def test_spc_chart_marks_control_limits_provisional(patched) -> None:
    patched["limit"] = 100
    patched["rows"] = _fake_rows(101)
    data = tw.spc_chart(serial=SERIAL, metric="torque", hours=24, refresh=True)

    assert data["truncation"]["truncated"] is True
    assert data["charts"]["torque"]["provisional"] is True
    # 控制图本身仍然出得来（有 UCL/LCL 与点）
    assert data["charts"]["torque"]["ucl"] is not None


# ============================================================
# stats / detail 不吃原始行 → 不该出现 truncation
# ============================================================
def test_stats_has_no_truncation_block(patched, monkeypatch) -> None:
    monkeypatch.setattr(tw, "filters", lambda refresh=False: {"tools": []})
    data = tw.stats(metric="torque", hours=24, refresh=True)
    assert "truncation" not in data
