# -*- coding: utf-8 -*-
"""tests/test_iqc_metrics.py —— IQC 合格率的口径（纯函数，注入假数据）。

## 被修的缺陷

旧实现：

```python
"pass": len(items) - ng,
"passRate": (len(items) - ng) / len(items) * 100,
```

``RESULTS = ("合格", "不合格", "让步接收", "待检")`` —— 减去「不合格」之后，
**「待检」和「让步接收」都被算成了合格**。一批还没检验的料在看板上等于质量很好，
供应商排名就会被「送检但从不判定」刷上去。

正确口径：分母只用**已判定**（合格 + 不合格）的批次，另外三个桶单独可见。

这些用例全部注入内存数据（不打库、不依赖种子），所以既快又不会因为
重新生成 POC 数据而失效。
"""
from __future__ import annotations

import pytest

from services import iqc


def _row(supplier: str, result: str, date: str = "2026-11-10", material: str = "M-1") -> dict:
    return {
        "no": f"IQC-{supplier}-{result}-{date}",
        "supplier": supplier,
        "material": material,
        "batch": "B-1",
        "item": "施工黏度",
        "date": date,
        "result": result,
    }


@pytest.fixture()
def fake_rows(monkeypatch):
    """把 ``_rows()`` 换成内存数据（``stats`` 里读的是模块全局，所以能生效）。"""
    rows: list[dict] = []
    monkeypatch.setattr(iqc, "_rows", lambda: rows)
    return rows


def test_pending_and_concession_are_not_passes(fake_rows) -> None:
    """3 合格 / 1 不合格 / 2 待检 / 1 让步接收 → 合格率 75.0，而不是 85.7。"""
    fake_rows.extend([
        _row("S1", "合格"), _row("S1", "合格"), _row("S1", "合格"),
        _row("S1", "不合格"),
        _row("S1", "待检"), _row("S1", "待检"),
        _row("S1", "让步接收"),
    ])
    out = iqc.stats()

    assert out["total"] == 7
    assert out["ok"] == 3
    assert out["ng"] == 1
    assert out["pending"] == 2
    assert out["concession"] == 1
    assert out["decided"] == 4
    assert out["pass"] == 3, "pass 必须是真合格数，不是 total-ng"
    assert out["passRate"] == pytest.approx(75.0)
    assert out["passRateBasis"] == "decided"


def test_supplier_slot_uses_same_denominator(fake_rows) -> None:
    """按供应商切分时口径必须一致（不能总量一套、分表另一套）。"""
    fake_rows.extend([
        _row("S1", "合格"), _row("S1", "待检"), _row("S1", "待检"),
        _row("S2", "不合格"), _row("S2", "合格"),
    ])
    out = iqc.stats()
    by = {s["supplier"]: s for s in out["bySupplier"]}

    assert by["S1"]["total"] == 3
    assert by["S1"]["decided"] == 1
    assert by["S1"]["pending"] == 2
    assert by["S1"]["passRate"] == pytest.approx(100.0), "唯一已判定的是合格"

    assert by["S2"]["passRate"] == pytest.approx(50.0)
    assert by["S2"]["ng"] == 1


def test_group_by_month_uses_same_denominator(fake_rows) -> None:
    fake_rows.extend([
        _row("S1", "合格", "2026-10-05"),
        _row("S1", "不合格", "2026-10-06"),
        _row("S1", "待检", "2026-11-06"),
    ])
    out = iqc.stats(group_by="month")
    groups = {g["key"]: g for g in out["groups"]}

    assert groups["2026-10"]["passRate"] == pytest.approx(50.0)
    # 11 月只有一张待检单：没有已判定批次 → 0.0，且 decided 必须是 0，
    # 不能拿 total=1 当分母算出 100%
    assert groups["2026-11"]["decided"] == 0
    assert groups["2026-11"]["passRate"] == pytest.approx(0.0)


def test_all_pending_yields_zero_not_hundred(fake_rows) -> None:
    """全待检：合格率 0.0（不是 100%），分母为 0 时不能拿 total 顶上。"""
    fake_rows.extend([_row("S1", "待检"), _row("S1", "待检")])
    out = iqc.stats()
    assert out["decided"] == 0
    assert out["passRate"] == pytest.approx(0.0)


def test_unknown_result_goes_to_pending_bucket(fake_rows) -> None:
    """未识别的结果不能算合格 —— 保守地归入 pending。"""
    fake_rows.extend([_row("S1", "复检中"), _row("S1", "合格")])
    out = iqc.stats()
    assert out["ok"] == 1
    assert out["pending"] == 1
    assert out["decided"] == 1
    assert out["passRate"] == pytest.approx(100.0)
