# -*- coding: utf-8 -*-
"""tests/test_skill_devices.py —— jac-tdengine-skill devices 子命令。

Agent 过去没有“device_code → 子表名”的入口，只能手写
``SELECT DISTINCT tbname, device_code ...``。devices 就是补这个洞：
不连库、毫秒级、明确返回复用码的全部实例。
"""
from __future__ import annotations

from core.skill_bridge import run_script


def test_devices_by_reused_code() -> None:
    res = run_script("jac-tdengine-skill", ["devices", "--code", "EAU103FAN061_MA1"])
    assert res["ok"] is True
    data = res["data"]
    assert data["count"] == 3
    assert data["total"] == 3
    assert {d["tbname"] for d in data["devices"]} == {
        "d_spmt02_eau103fan061_ma1",
        "d_spts02_eau103fan061_ma1",
        "d_spzt02_eau103fan061_ma1",
    }
    assert all(d["device_code"] == "EAU103FAN061_MA1" for d in data["devices"])


def test_devices_by_uid() -> None:
    res = run_script("jac-tdengine-skill", [
        "devices", "--uid", "SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1",
    ])
    assert res["ok"] is True
    data = res["data"]
    assert data["count"] == 1
    assert data["devices"][0]["tbname"] == "d_spmt02_eau103fan061_ma1"


def test_devices_unknown_is_bad_input() -> None:
    res = run_script("jac-tdengine-skill", ["devices", "--code", "NOPE-NOT-A-DEVICE"])
    assert res["ok"] is False
    assert res["kind"] == "bad_input"
    assert "EAU103FAN061_MA1" in res["error"]
