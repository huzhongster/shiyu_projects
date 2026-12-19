# -*- coding: utf-8 -*-
"""
Xbar-R 子组控制图单元测试
==========================
验证子组切分、A2/D3/D4/d2 系数表与控制限数学计算
（mock 掉 InfluxDB 取数，DB 层由 conftest 全局 mock）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(PROJECT_ROOT), str(PROJECT_ROOT / "skills" / "_shared"),
           str(PROJECT_ROOT / "skills" / "seat-device-query" / "scripts"),
           str(PROJECT_ROOT / "skills" / "influxdb-skill" / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from quality_control import spc_calculator  # noqa: E402
from quality_control.spc_calculator import (  # noqa: E402
    XBAR_R_CONSTANTS,
    calculate_xbar_r_limits,
    split_subgroups,
)


class TestSplitSubgroups:
    def test_split_exact_multiple(self):
        assert split_subgroups([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 5) == [
            [1, 2, 3, 4, 5], [6, 7, 8, 9, 10],
        ]

    def test_remainder_dropped(self):
        # 12 个点 → 2 组，余 2 丢弃
        assert split_subgroups(list(range(1, 13)), 5) == [
            [1, 2, 3, 4, 5], [6, 7, 8, 9, 10],
        ]

    def test_custom_size(self):
        assert split_subgroups(list(range(1, 8)), 7) == [[1, 2, 3, 4, 5, 6, 7]]

    def test_empty(self):
        assert split_subgroups([], 5) == []

    def test_less_than_subgroup(self):
        assert split_subgroups([1, 2, 3], 5) == []


class TestConstants:
    def test_n5_known_values(self):
        c = XBAR_R_CONSTANTS[5]
        assert c["A2"] == pytest.approx(0.577, abs=0.001)
        assert c["D3"] == pytest.approx(0.0, abs=0.001)
        assert c["D4"] == pytest.approx(2.114, abs=0.001)
        assert c["d2"] == pytest.approx(2.326, abs=0.001)

    def test_covered_sizes(self):
        for n in range(2, 11):
            assert {"A2", "D3", "D4", "d2"} <= set(XBAR_R_CONSTANTS[n])


class TestCalculateXbarRLimits:
    @pytest.fixture()
    def linear_series(self, monkeypatch):
        """55 个线性递增点 → 11 个子组（n=5）。

        子组 g: 值 5g+1..5g+5 → xbar=5g+3, r=4
        xbar_cl = mean(3,8,...,53) = 28, r_cl = 4
        """
        values = [float(i) for i in range(1, 56)]
        monkeypatch.setattr(
            spc_calculator, "fetch_field_samples", lambda *a, **k: list(values)
        )
        return values

    def test_limits_math(self, linear_series, monkeypatch):
        monkeypatch.setattr(
            spc_calculator.quality_repo, "save_spc_xbar_r_limit", lambda d: 42
        )
        result = calculate_xbar_r_limits(
            "FS02", "weld_current_a", "seat_line_data",
            window="-30d", subgroup_size=5, source="manual",
        )
        assert result["success"] is True
        assert result["subgroup_size"] == 5
        assert result["subgroup_count"] == 11
        assert result["sample_size"] == 55
        assert result["record_id"] == 42

        # Xbar: CL=28, UCL=28+A2*4, LCL=28-A2*4
        assert result["xbar_cl"] == pytest.approx(28.0, abs=1e-4)
        assert result["xbar_ucl"] == pytest.approx(28 + 0.577 * 4, abs=1e-3)
        assert result["xbar_lcl"] == pytest.approx(28 - 0.577 * 4, abs=1e-3)
        # R: CL=4, UCL=D4*4, LCL=D3*4=0
        assert result["r_cl"] == pytest.approx(4.0, abs=1e-4)
        assert result["r_ucl"] == pytest.approx(2.114 * 4, abs=1e-3)
        assert result["r_lcl"] == pytest.approx(0.0, abs=1e-6)
        # σ̂ = R̄/d2
        assert result["sigma_est"] == pytest.approx(4 / 2.326, abs=1e-3)

    def test_insufficient_subgroups(self, monkeypatch):
        # 45 个点 → 9 个子组（n=5）< MIN_SUBGROUP_COUNT=10
        monkeypatch.setattr(
            spc_calculator, "fetch_field_samples",
            lambda *a, **k: [float(i) for i in range(1, 46)],
        )
        result = calculate_xbar_r_limits(
            "FS02", "weld_current_a", "seat_line_data", subgroup_size=5
        )
        assert result["success"] is False
        assert "子组不足" in result["error"]

    def test_unsupported_subgroup_size(self, monkeypatch):
        result = calculate_xbar_r_limits(
            "FS02", "weld_current_a", "seat_line_data", subgroup_size=11
        )
        assert result["success"] is False
        assert "不支持的子组大小" in result["error"]
