# -*- coding: utf-8 -*-
"""tests/test_equipment_resolver.py —— 设备身份解析（device_code / uid / tbname）。

这一层是 Agent 与 API 共用的唯一映射来源：``device_code`` 会跨区域复用，
解析结果必须是**列表**，多解由调用方决定报歧义还是继续消歧，不能在这里静默取第一个。
"""
from __future__ import annotations

import jac_dict


def test_resolve_by_subtable() -> None:
    hits = jac_dict.resolve_equipment("d_spmt02_eau103fan061_ma1")
    assert [h["subtable_name"] for h in hits] == ["d_spmt02_eau103fan061_ma1"]
    assert hits[0]["uid"] == "SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1"
    assert hits[0]["device_code"] == "EAU103FAN061_MA1"


def test_resolve_by_uid_accepts_slash_and_pipe() -> None:
    by_slash = jac_dict.resolve_equipment("SPMT02/SPMT02-RCP01-VSE01/EAU103FAN061_MA1")
    by_pipe = jac_dict.resolve_equipment("SPMT02|SPMT02-RCP01-VSE01|EAU103FAN061_MA1")
    assert [h["subtable_name"] for h in by_slash] == ["d_spmt02_eau103fan061_ma1"]
    assert [h["subtable_name"] for h in by_pipe] == ["d_spmt02_eau103fan061_ma1"]


def test_resolve_reused_device_code_returns_all_instances() -> None:
    hits = jac_dict.resolve_equipment("EAU103FAN061_MA1")
    assert [h["subtable_name"] for h in hits] == [
        "d_spmt02_eau103fan061_ma1",
        "d_spts02_eau103fan061_ma1",
        "d_spzt02_eau103fan061_ma1",
    ]


def test_resolve_device_code_with_four_instances() -> None:
    hits = jac_dict.resolve_equipment("EAU104FAN061_MA1")
    assert len(hits) == 4
    assert "d_spts02_eau104fan061_ma1_2" in [h["subtable_name"] for h in hits]


def test_resolve_same_area_suffix_tables() -> None:
    first = jac_dict.resolve_equipment("d_spgm01_asu605fan061_ma1")
    second = jac_dict.resolve_equipment("d_spgm01_asu605fan061_ma1_2")
    assert [h["subtable_name"] for h in first] == ["d_spgm01_asu605fan061_ma1"]
    assert [h["subtable_name"] for h in second] == ["d_spgm01_asu605fan061_ma1_2"]


def test_resolve_chinese_device_uses_p_crc32() -> None:
    hits = jac_dict.resolve_equipment("p_08f93212")
    assert len(hits) == 1
    assert hits[0]["device_name"] == "超滤循环泵2"
    assert hits[0]["device_code"] == "超滤循环泵2"


def test_resolve_unknown_returns_empty() -> None:
    assert jac_dict.resolve_equipment("NOPE-NOT-A-DEVICE") == []
    assert jac_dict.resolve_equipment("") == []
