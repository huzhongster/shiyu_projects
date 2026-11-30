# -*- coding: utf-8 -*-
"""规格限种子表自检 —— 别让「下限比上限大」这种错在质量页上才被发现。

``tools/seed_spec_limits.py`` 里的限值是硬编码的业务口径（工艺卡 + 实测分布），
写错一个数不会有任何测试失败，只会在质量页显示一个荒唐的 Cpk。这里只做纯结构
校验：不连库、不发 HTTP，改坏了立刻红。
"""
from __future__ import annotations

from tools.seed_spec_limits import RETIRED, SPECS


def test_specs_have_enough_items() -> None:
    """覆盖主要工位的 10+ 条关键特性，太少说明被误删了。"""
    assert len(SPECS) >= 10


def test_spec_keys_are_unique() -> None:
    keys = [(table, column) for table, column, *_ in SPECS]
    assert len(keys) == len(set(keys))


def test_bounds_and_target_are_consistent() -> None:
    for table, column, lsl, usl, target, _unit, _note in SPECS:
        assert lsl < usl, f"{table}.{column} 下限 {lsl} 不小于上限 {usl}"
        if target is not None:
            assert lsl <= target <= usl, f"{table}.{column} 目标值 {target} 不在限内"


def test_units_are_declared() -> None:
    """比值类允许空单位，其余必须写单位（页面上要显示）。"""
    missing = [
        f"{table}.{column}"
        for table, column, _lsl, _usl, _target, unit, _note in SPECS
        if not unit and column not in {"GlueRatio"}
    ]
    assert not missing, f"缺单位：{missing}"


def test_notes_point_at_source() -> None:
    for table, column, _lsl, _usl, _target, _unit, note in SPECS:
        assert note.strip(), f"{table}.{column} 没写限值出处"


def test_retired_keys_are_not_reseeded() -> None:
    """下架（列不是数值类型）的规格不能又出现在种子表里。"""
    keys = {(table, column) for table, column, *_ in SPECS}
    assert not keys.intersection(set(RETIRED))


def test_glue_ratio_uses_current_process_window() -> None:
    """涂胶 A/B 比例必须用 Pack_StationParamInfo 的 0.85~1.17。"""
    item = next(
        row for row in SPECS
        if row[0] == "Pack_GlueData" and row[1] == "GlueRatio"
    )
    assert item[2:5] == (0.85, 1.17, None)
    assert item[5] == "体积比"


def test_mock_global_limits_are_not_reseeded() -> None:
    """这些旧 mock 全局限值无法表达工位差异，已停用，不能被种子脚本重新写入。"""
    keys = {(table, column) for table, column, *_ in SPECS}
    retired = {
        ("Pack_BatteryScrew", "Torque"),
        ("Pack_BatteryScrew", "Angle"),
        ("Pack_GlueData", "GlueWidth"),
        ("Pack_GlueData", "GlueVolume"),
        ("Pack_Welding", "WeldPressure"),
        ("Pack_PoleCleaning", "CleanPower"),
        ("Pack_WaterCleaningData", "CleanDistance"),
    }
    assert not keys.intersection(retired), f"旧 mock 限值又被写回种子表：{keys & retired}"
