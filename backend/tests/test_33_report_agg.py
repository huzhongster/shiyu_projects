"""``tools.report_agg`` 判负口径的单元测试（不连库）。

工具本身是只读 CLI，扫描真实租户数据；这里只锁住「哪些不平该判负」这条判定：

* 真实单号不平 → 失败；
* 只命中 DEMO/SEED/MOCK/SAMPLE 单号 → 仅记录为历史种子，不失败；
* 容差之内视为一致。
"""

from __future__ import annotations

from decimal import Decimal

from tools.report_agg import _diff_check, is_legacy


def test_is_legacy_marks_seed_documents() -> None:
    assert is_legacy("WO-DEMO-001")
    assert is_legacy("po2024_seed_3")
    assert is_legacy("MOCK-SO-7")
    assert not is_legacy("WO202610310001")
    assert not is_legacy(None)


def test_real_mismatch_fails() -> None:
    check = _diff_check(
        "勾稽",
        {1: Decimal("10"), 2: Decimal("20")},
        {1: Decimal("10"), 2: Decimal("21")},
        no_map={1: "PO20260101", 2: "PO20260102"},
    )
    assert check.ok is False
    assert "PO20260102" in check.detail
    assert check.legacy == []


def test_seed_mismatch_reported_but_not_failed() -> None:
    check = _diff_check(
        "勾稽",
        {1: Decimal("10"), 2: Decimal("20")},
        {1: Decimal("10"), 2: Decimal("21")},
        no_map={1: "PO20260101", 2: "WO-DEMO-009"},
    )
    assert check.ok is True
    assert len(check.legacy) == 1
    assert "历史种子" in check.detail


def test_within_tolerance_passes() -> None:
    check = _diff_check("勾稽", {1: Decimal("1")}, {1: Decimal("1.00005")})
    assert check.ok is True
    assert check.legacy == []
