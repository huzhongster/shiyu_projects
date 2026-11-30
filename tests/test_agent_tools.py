# -*- coding: utf-8 -*-
"""新领域工具的离线契约：不连库，用 monkeypatch 锁定输出语义。

重点不是排版，而是三条不能退化的规则：

* 空数据源必须说「空」，不能变成 0；
* OEE 门禁不允许时，整值必须是「—」；
* 追溯分段失败只能标记该段缺失，不能伪造完整链路。
"""
from __future__ import annotations

from typing import Any

import pytest

from subagents.tools import TOOL_REGISTRY


def _call(name: str, **kwargs: Any) -> str:
    return TOOL_REGISTRY[name].invoke(kwargs)


def test_quality_ops_overview_uses_service_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import quality_ops_service

    payload = {
        "window": {"start": "2026-11-01 00:00:00", "stop": "2026-11-02 00:00:00", "hours": 24, "days": 1},
        "eol": {"packs": 10, "fpy": 0.8, "finalYield": 0.9, "retestRate": 0.2, "firstNg": 2},
        "screw": {"points": 100, "pointFirstPass": 0.99, "pointFinalPass": 0.995, "packFirstPass": 0.7, "firstNgPacks": 3},
        "welding": {"packs": 10, "pointNgRate": 0.02, "finalNgPackRate": 0.1, "finalNgPacks": 1},
        "glue": {"packs": 10, "ngRate": 0.0, "specMismatch": False},
        "quality": {"empty": False},
    }
    monkeypatch.setattr(quality_ops_service, "overview", lambda **_: payload)
    text = _call("quality_ops_overview", window="-1d")
    assert "首测通过率 80.00%" in text
    assert "点级首测 99.00%" in text
    assert "规格限错配 否" in text


def test_quality_ops_empty_state_is_not_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import quality_ops_service

    payload = {
        "window": {"start": "a", "stop": "b", "hours": 1, "days": 0},
        "eol": {"packs": 0},
        "screw": {"points": 0},
        "welding": {"packs": 0},
        "glue": {"packs": 0},
        "quality": {"empty": True},
    }
    monkeypatch.setattr(quality_ops_service, "overview", lambda **_: payload)
    text = _call("quality_ops_overview")
    assert "数据源" in text and "为空" in text
    assert "0 不良" in text


def test_quality_tool_failure_is_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import quality_ops_service

    def fail(**_):
        raise RuntimeError("db down")

    monkeypatch.setattr(quality_ops_service, "eol_quality", fail)
    text = _call("eol_quality")
    assert "取数失败" in text
    assert "不要在没有数据的情况下编造指标" in text


def test_oee_gate_blocks_whole_value(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import oee_service

    payload = {
        "window": {"start": "a", "stop": "b", "hours": 24},
        "device": "P0260A",
        "source": "inferred",
        "staleWarning": None,
        "oee": {"allowed": False, "text": "缺少必要数据，OEE 整值不可输出", "reason": "可用率缺数据", "elementsReady": 2, "elementsTotal": 3, "blockers": ["可用率缺数据"]},
        "elements": [
            {"name": "可用率", "value": None, "statusText": "阻塞", "source": "inferred", "missing": ["停机事件"]},
            {"name": "性能率", "value": 1.0, "statusText": "实测"},
            {"name": "质量率", "value": 1.0, "statusText": "实测"},
        ],
        "availability": {"runSec": 0, "windowSec": 86400, "downSec": 86400},
        "downtime": {"totals": {"count": 0}},
        "caveats": ["推断"],
    }
    monkeypatch.setattr(oee_service, "readiness", lambda **_: payload)
    text = _call("oee_readiness")
    assert "OEE 整值" in text
    assert "不可输出" in text
    assert "可用率：—" in text
    assert "推断" in text


def test_oee_loss_tree_keeps_unquantified_as_dash(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import oee_service

    payload = {
        "quantifiedCount": 5,
        "attributedCount": 4,
        "quantifiedHours": 1.5,
        "coverage": 0.5,
        "source": "inferred",
        "nodes": [
            {"no": 3, "name": "小停机与空转", "elementName": "性能率", "text": "1.50 h", "count": 5, "quantified": True, "attributed": True},
            {"no": 6, "name": "启动与爬坡损失", "elementName": "质量率", "text": "—", "count": None, "quantified": False, "attributed": False},
        ],
        "caveat": "不可量化不等于 0",
    }
    monkeypatch.setattr(oee_service, "loss_tree", lambda **_: payload)
    text = _call("oee_loss_tree")
    assert "启动与爬坡损失" in text
    assert "| 6 | 启动与爬坡损失" in text and "| — |" in text
    assert "不可量化" in text


def test_data_source_status_reports_empty_alarm_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import data_service
    from subagents.tools import platform_tools

    platform_tools._COUNT_CACHE.clear()
    monkeypatch.setattr(
        data_service,
        "available",
        lambda: {"configured": True, "drivers": ["pymssql"], "reason": ""},
    )
    monkeypatch.setattr(
        data_service,
        "query",
        lambda sql, max_rows=1: {
            "rows": [
                {"table_name": "Pack_EquipmentAlarmLog", "rows": 0},
                {"table_name": "Pack_ButtonCallRecord", "rows": 0},
            ]
        },
    )
    text = _call(
        "data_source_status",
        tables="Pack_EquipmentAlarmLog,Pack_ButtonCallRecord",
    )
    assert "Pack_EquipmentAlarmLog" in text
    assert "空表" in text
    assert "当前库没有报警事件" in text
    assert "推断" in text


def test_trace_pack_profile_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import data_service

    def fake_query(sql: str, max_rows: int = 20) -> dict[str, Any]:
        if "Pack_BatteryPackInfo" in sql:
            return {"rows": [{"BatteryPackCode": "P1", "BatteryPackType": "T", "WorkOrderCode": "WO", "PackStatus": 1, "CurrentStationCode": "P0310A"}]}
        if "Pack_StationCrossInfo" in sql:
            return {"rows": [{"StationCode": "P0310A", "InBoundTime": "t1", "OutBoundTime": "t2", "InBoundResult": 1, "OutBoundResult": 1}]}
        if "Pack_RouteProcessLifeCycle" in sql:
            return {"rows": [{"StationCode": "P0310A", "ProcessName": "下线", "ProcessOrder": 3, "StepLevel": 0, "Result": 2, "CycleSeconds": 1, "EndTime": "t3"}]}
        if "Pack_BatteryMaterial" in sql:
            return {"rows": [{"MaterialName": "上盖", "MaterialSerialNo": "M1", "LotNo": "", "Quantity": 0, "StationCode": "P0250A"}]}
        if "UNION ALL" in sql:
            return {"rows": [{"TestTable": "Pack_TestEOL", "TestResult": "OK", "StartTime": "t4", "EndTime": "t5", "StationCode": "P0310A", "ProgramNo": "F"}]}
        if "LOG_OperationLog" in sql:
            return {"rows": [{"CreateTime": "t6", "LogType": 1, "Message": "出站请求成功"}]}
        return {"rows": []}

    monkeypatch.setattr(data_service, "query", fake_query)
    text = _call("trace_pack_profile", battery_pack_code="P1", limit=5)
    for section in ("主档", "过站", "工序完成", "物料绑定", "测试事件", "操作日志"):
        assert f"### {section}" in text
    assert "Pack_TestEOL" in text
    assert "候选 Pack" not in text  # 电池包 profile 不输出模组候选段


def test_trace_pack_profile_rejects_bad_code() -> None:
    text = _call("trace_pack_profile", battery_pack_code="P1; DROP TABLE x")
    assert "参数不合法" in text
