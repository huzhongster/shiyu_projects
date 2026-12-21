# -*- coding: utf-8 -*-
"""tests/test_series_nok.py —— 曲线状态的兜底口径（纯函数，不打库）。

## 被修的缺陷

``status_of`` 做行级合格判定，旧实现另取一路 ``ok`` 字段按时间对齐，
查不到状态行时默认当**合格**：

```python
status = _STATUS_OK if ok_map.get((pid, ts), True) else _STATUS_NOK
```

一旦判定侧采集断了（某批只写了实测值、没写判定），结果就是「没判定」在曲线上
显示为合格 —— 缺陷方向恰好反了，而且因为是默认值，日志里一个字都没有。

现在：状态列与实测值在**同一行**（``mes_paint_param_result.status_code``），
不需要跨查询对齐；状态缺失时退回**规格判定**（值在 LSL/USL 内视为合格）。
双重缺数（既无状态又无规格）按 NOK 处理。
"""
from __future__ import annotations

import pytest

# 必须先导入 envelope：``routes.api_v1.__init__`` 会拉起 equipment ->
# ``services.series``，而 ``services.series`` 又反过来 import envelope。
# 直接 ``from services import series`` 会撞上半初始化的模块（ImportError: BUCKET）。
import routes.api_v1.envelope  # noqa: F401

from services import points as points_service
from services import series as series_service


@pytest.fixture(scope="module")
def point() -> dict:
    """取一个真实点位（带 LSL/USL），避免把限值写死在测试里。"""
    meta = points_service.require_point(points_service.POINT_IDS[0])
    assert meta["lsl"] is not None and meta["usl"] is not None
    return meta


def test_explicit_status_still_wins(point) -> None:
    """有状态列时以它为准：即使值超规格，``OK`` 也显示 OK。"""
    pid = point["point_id"]
    value = float(point["usl"]) + 5.0
    assert series_service.status_of(pid, value, "OK") == series_service._STATUS_OK


def test_explicit_nok(point) -> None:
    pid = point["point_id"]
    assert series_service.status_of(pid, 5.0, "NOK") == series_service._STATUS_NOK


def test_status_column_is_case_and_space_insensitive(point) -> None:
    """库里的枚举带空格/小写是常态（源数据前导空格事故），必须归一后再比。"""
    pid = point["point_id"]
    value = float(point["usl"]) + 5.0
    assert series_service.status_of(pid, value, " ok ") == series_service._STATUS_OK
    assert series_service.status_of(pid, value, "nok") == series_service._STATUS_NOK


def test_missing_status_uses_spec(point) -> None:
    """缺状态：超规格 → NOK；在规格内 → OK。绝不能默认合格。"""
    pid = point["point_id"]
    mid = (float(point["lsl"]) + float(point["usl"])) / 2.0
    assert series_service.status_of(pid, mid, None) == series_service._STATUS_OK

    bad = float(point["usl"]) + 10.0
    assert series_service.status_of(pid, bad, None) == series_service._STATUS_NOK, (
        "缺状态 + 超规格必须报 NOK，不能因为默认值放过去"
    )


def test_invalid_status_code_falls_back_to_spec(point) -> None:
    """"\\N" / 空串 / 其它脏码都不是判定结果，必须退回规格判定。"""
    pid = point["point_id"]
    bad = float(point["usl"]) + 10.0
    for dirty in (None, "", "   ", "\\N", "NULL", "??"):
        assert series_service.status_of(pid, bad, dirty) == series_service._STATUS_NOK, dirty


def test_missing_status_on_unknown_point_is_nok() -> None:
    """既没状态、点位又不在主数据里 → 双重缺数，按 NOK 处理。"""
    assert series_service.status_of("ZZ-99", 1.0, None) == series_service._STATUS_NOK


def test_non_numeric_value_is_nok(point) -> None:
    """值不是数字时不能抛 TypeError 冒成 500；按 NOK 报。"""
    pid = point["point_id"]
    assert series_service.status_of(pid, None, None) == series_service._STATUS_NOK
