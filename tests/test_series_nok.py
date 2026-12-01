# -*- coding: utf-8 -*-
"""tests/test_series_nok.py —— 曲线状态的兜底口径（纯函数，不打库）。

## 被修的缺陷

``pair_value_status`` 把 ``(point_id, _time)`` 对齐两条 Flux 结果（``final_torque`` 与 ``ok``），
旧代码在查不到状态行时默认当**合格**：

```python
status = _STATUS_OK if ok_map.get((pid, ts), True) else _STATUS_NOK
```

两条 Flux 只是 ``_field`` 不同，正常情况行集一致；但一旦不一致（``ok`` 侧采集断了、
某批只写了扭矩），结果就是「没判定」在曲线上显示为合格 —— 缺陷方向恰好反了，
而且因为是默认值，日志里一个字都没有。

现在：缺状态行时退回**规格判定**（值在 LSL/USL 内视为合格），并把次数报给调用方，
调用方打 warning。双重缺数（既无状态又无规格）按 NOK 处理。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

# 必须先导入 envelope：``routes.api_v1.__init__`` 会拉起 equipment ->
# ``services.series``，而 ``services.series`` 又反过来 import envelope。
# 直接 ``from services import series`` 会撞上半初始化的模块（ImportError: BUCKET）。
import routes.api_v1.envelope  # noqa: F401

from services import points as points_service
from services import series as series_service

T0 = datetime(2026, 11, 10, 8, 0, tzinfo=timezone.utc)


def _value_row(pid: str, value: float, ts: datetime = T0) -> dict:
    return {"point_id": pid, "pointLine": "总装-车门线", "_time": ts, "_value": value}


def _ok_row(pid: str, ok: int, ts: datetime = T0) -> dict:
    return {"point_id": pid, "_time": ts, "_value": ok}


@pytest.fixture(scope="module")
def point() -> dict:
    """取一个真实点位（带 LSL/USL），避免把限值写死在测试里。"""
    meta = points_service.require_point(points_service.POINT_IDS[0])
    assert meta["lsl"] is not None and meta["usl"] is not None
    return meta


def test_explicit_status_still_wins(point) -> None:
    """有状态行时以 ``ok`` 为准：即使值超规格，ok=1 也显示 OK。"""
    pid = point["point_id"]
    rows, fallback = series_service.pair_value_status(
        [_value_row(pid, float(point["usl"]) + 5.0)],
        [_ok_row(pid, 1)],
    )
    assert fallback == 0
    assert rows[pid][0][2] == series_service._STATUS_OK


def test_ok_zero_is_nok(point) -> None:
    pid = point["point_id"]
    rows, fallback = series_service.pair_value_status([_value_row(pid, 5.0)], [_ok_row(pid, 0)])
    assert fallback == 0
    assert rows[pid][0][2] == series_service._STATUS_NOK


def test_missing_status_uses_spec_and_is_counted(point) -> None:
    """缺状态行：超规格 → NOK；在规格内 → OK。两种情况都要计数上报。"""
    pid = point["point_id"]
    mid = (float(point["lsl"]) + float(point["usl"])) / 2.0

    rows, fallback = series_service.pair_value_status([_value_row(pid, mid)], [])
    assert fallback == 1
    assert rows[pid][0][2] == series_service._STATUS_OK

    bad = float(point["usl"]) + 10.0
    rows, fallback = series_service.pair_value_status([_value_row(pid, bad)], [])
    assert fallback == 1
    assert rows[pid][0][2] == series_service._STATUS_NOK, (
        "缺状态 + 超规格必须报 NOK，不能因为默认值放过去"
    )


def test_missing_status_on_unknown_point_is_nok() -> None:
    """既没状态行、点位又不在主数据里 → 双重缺数，按 NOK 处理。"""
    rows, fallback = series_service.pair_value_status([_value_row("ZZ-99", 1.0)], [])
    assert fallback == 1
    assert rows["ZZ-99"][0][2] == series_service._STATUS_NOK


def test_status_matched_on_time_not_just_point(point) -> None:
    """状态行按 ``_time`` 对齐：同一时刻的别条记录不能借用状态。"""
    pid = point["point_id"]
    other = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
    mid = (float(point["lsl"]) + float(point["usl"])) / 2.0
    rows, fallback = series_service.pair_value_status(
        [_value_row(pid, mid, T0)],
        [_ok_row(pid, 0, other)],
    )
    assert fallback == 1, "时刻对不上就是缺状态，不能串用"
    assert rows[pid][0][2] == series_service._STATUS_OK
