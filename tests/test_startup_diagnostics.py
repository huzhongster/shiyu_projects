# -*- coding: utf-8 -*-
"""启动诊断的单元测试：阶段台账、探测开关、失败不抛出。"""
from __future__ import annotations

import logging

import pytest

from core.startup_diagnostics import StartupReport, run_startup_probes


def test_startup_report_records_phases_and_status() -> None:
    report = StartupReport(env="test")
    with report.phase("demo"):
        pass
    result = report.finish()
    assert result["status"] == "OK"
    assert result["phases"][0]["name"] == "demo"
    assert result["phases"][0]["status"] == "OK"
    assert result["phases"][0]["elapsed_ms"] >= 0


def test_startup_report_marks_degraded() -> None:
    report = StartupReport(env="test")
    report.mark("probe", "DEGRADED", 12.3, "tdengine failed")
    result = report.finish()
    assert result["status"] == "DEGRADED"
    assert "tdengine" in result["phases"][0]["detail"]


def test_run_startup_probes_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_STARTUP_PROBE", "0")
    result = run_startup_probes()
    assert result["ok"] is True
    assert result["skipped"] is True


def test_run_startup_probes_never_raises_on_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAC_STARTUP_PROBE", "1")
    import core.config_manager as cm

    def _boom(*args, **kwargs):
        raise RuntimeError("config broken")

    monkeypatch.setattr(cm, "get_db_config", _boom)
    result = run_startup_probes()
    assert result["ok"] is False
    assert result["skipped"] is False


def test_startup_phase_logs_exception(caplog: pytest.LogCaptureFixture) -> None:
    report = StartupReport(env="test")
    with caplog.at_level(logging.ERROR, logger="jac_s800.startup"):
        with pytest.raises(RuntimeError):
            with report.phase("boom"):
                raise RuntimeError("kaboom")
    assert any("boom" in record.message for record in caplog.records)
    assert report.as_dict()["status"] == "DEGRADED"
