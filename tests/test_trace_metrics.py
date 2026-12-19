# -*- coding: utf-8 -*-
"""tests/test_trace_metrics.py —— 批次追溯的计数口径（注入假 DB，不打库）。

## 被修的两个缺陷

**1. 批次车辆数取 ``max``（``lots()``）**

``_LOT_SQL`` 按 ``(batch_no, equipment_id)`` 分组，那里的 ``COUNT(DISTINCT vin)``
只是"这台设备看到的车"。旧代码把各工具的数字取 ``max`` 当批次车辆数：

```python
item["vehicles"] = max(item["vehicles"], int(row.get("vins") or 0))
```

POC 数据集里每个工具都恰好覆盖全部 VIN，所以碰巧对；一旦有工具只打到部分车辆
（换枪、分线、设备停用），结果就会少报，且毫无征兆。正确口径是单独按批次
``COUNT(DISTINCT vin)`` 聚合一次。

**2. ``by_lot()`` 的 ``stats`` 是截断前的长度，明细是截断后的**

旧代码查询拉 ``hops*1000`` 行、输出又截到 ``hops*200``：每档白拉 800 行，
而且 ``stats.vehicles`` 既不是批次真实车辆数（会被查询上限截住），
也和表格行数对不上 —— 页面写「涉及 1716 台」，下面只列 600 行。
现在总量走单独聚合（全量真值），明细给预算内的前 N 台，
并用 ``shown`` / ``truncated`` 把"这是前缀"说出来。
"""
from __future__ import annotations

import pytest

from routes.api_v1 import envelope as _envelope  # noqa: F401  （保持导入顺序，见 test_series_nok）
from services import trace as trace_service

class FakeDB:
    """按 SQL 特征分发的假 ``jac_db``。"""

    def __init__(self, per_tool, per_lot, per_vin, totals, lot_rows):
        self.per_tool = per_tool
        self.per_lot = per_lot
        self.per_vin = per_vin
        self.totals = totals
        self.lot_rows = lot_rows
        self.seen_limits: list[int | None] = []

    def query(self, sql, params=None, limit=None):
        if "GROUP BY batch_no, equipment_id" in sql:
            return list(self.per_tool)
        if "GROUP BY batch_no" in sql:
            return list(self.per_lot)
        if "GROUP BY vin" in sql:
            self.seen_limits.append(limit)
            return list(self.per_vin)[: (limit if limit else len(self.per_vin))]
        if "mes_trace_link" in sql:
            return list(self.lot_rows)
        raise AssertionError(f"未预期的 SQL: {sql}")

    def query_one(self, sql, params=None):
        if "COUNT(DISTINCT vin)" in sql:
            return dict(self.totals)
        if "mes_material_bom" in sql:
            return {"material_no": "BOM-MQ-001", "material_name": "色漆",
                    "level_code": "T1", "supplier_code": "SUP-001", "supplier_name": "样例供应商"}
        raise AssertionError(f"未预期的 SQL: {sql}")


@pytest.fixture()
def fake_db(monkeypatch):
    """3 个工具都只看到 10 台车，但批次真实有 12 台（另 2 台只被第 4 个工具打到）。"""
    db = FakeDB(
        per_tool=[
            {"batch_no": "LOT-A", "equipment_id": "EQ-01", "n": 100, "vins": 10,
             "t0": "2026-11-01 08:00:00", "t1": "2026-11-01 09:00:00"},
            {"batch_no": "LOT-A", "equipment_id": "EQ-02", "n": 90, "vins": 10,
             "t0": "2026-11-01 08:10:00", "t1": "2026-11-01 09:10:00"},
            # 换枪后的工具只覆盖 2 台车 —— 旧实现直接把它 max 掉
            {"batch_no": "LOT-A", "equipment_id": "EQ-03", "n": 8, "vins": 2,
             "t0": "2026-11-01 08:20:00", "t1": "2026-11-01 09:20:00"},
        ],
        per_lot=[{"batch_no": "LOT-A", "vins": 12}],
        per_vin=[
            {"vin": f"LJ1S800A26M00{i:04d}", "total": 3, "nok": 3 - (i % 3),
             "t0": "2026-11-01 08:00:00", "t1": "2026-11-01 09:00:00"}
            for i in range(250)
        ],
        totals={"vehicles": 1716, "nok_vehicles": 57, "nok_records": 129},
        lot_rows=[],
    )
    monkeypatch.setattr(trace_service, "jac_db", db)
    monkeypatch.setattr(trace_service, "jac_graph", type(
        "G", (), {
            "run": staticmethod(lambda *a, **k: []),
            "batch_material": staticmethod(lambda *a, **k: []),
            "batch_supplier": staticmethod(lambda *a, **k: []),
        }
    )())
    # 车辆主数据 / 缺陷事件 / 链路文案与本用例无关，直接给空值，
    # 免得为了凑假 SQL 把断言写成"假 DB 的形状"。
    monkeypatch.setattr(trace_service, "_vehicle_meta", lambda vins: {})
    monkeypatch.setattr(trace_service, "_defects_of", lambda vins: {})
    monkeypatch.setattr(trace_service, "batch_chain", lambda lot=None: {})
    trace_service.lots.cache_clear()
    return db


def test_lot_vehicle_count_is_distinct_not_max_of_tools(fake_db) -> None:
    """批次车辆数 = 真实 distinct VIN（12），而不是各工具的最大值（10）。"""
    rows = {x["lot"]: x for x in trace_service.lots()}
    assert rows["LOT-A"]["vehicles"] == 12
    # 记录数仍然按工具累加（这条本来就对，防止改坏）
    assert rows["LOT-A"]["records"] == 198
    assert rows["LOT-A"]["equipment"] == ["EQ-01", "EQ-02", "EQ-03"]


def test_by_lot_reports_true_totals_and_marks_prefix(fake_db) -> None:
    """总量是全量真值，明细是前 N 台，且显式标注 truncated。"""
    out = trace_service.by_lot("LOT-A", hops=1)

    stats = out["stats"]
    assert stats["vehicles"] == 1716, "总量不能取明细行数，也不能被查询上限截住"
    assert stats["nokVehicles"] == 57
    assert stats["nokRecords"] == 129
    assert stats["shown"] == 200, "hops=1 → 每档 200 台"
    assert stats["truncated"] is True
    assert stats["defectsPartial"] is True
    assert len(out["vehicles"]) == stats["shown"]


def test_by_lot_does_not_overfetch(fake_db) -> None:
    """查询上限必须等于输出上限，不许多拉再丢（旧实现多拉 5 倍）。"""
    trace_service.by_lot("LOT-A", hops=2)
    assert fake_db.seen_limits == [400]


def test_by_lot_small_lot_not_marked_truncated(fake_db) -> None:
    """明细 >= 总量时不能误标 truncated。"""
    fake_db.per_vin = fake_db.per_vin[:5]
    fake_db.totals = {"vehicles": 5, "nok_vehicles": 1, "nok_records": 2}
    out = trace_service.by_lot("LOT-A", hops=3)
    assert out["stats"] == {
        "vehicles": 5,
        "nokVehicles": 1,
        "nokRecords": 2,
        "shown": 5,
        "truncated": False,
        "defects": 0,
        "defectsPartial": False,
    }
