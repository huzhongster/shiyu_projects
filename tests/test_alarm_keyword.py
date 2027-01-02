# -*- coding: utf-8 -*-
"""tests/test_alarm_keyword.py —— 报警中心关键字搜索的**字段覆盖**回归。

问题来源（用户报障）
--------------------
「RW001/RW008 派工单在巡检那里的工单对应关系找不到。」
排查发现两个坑：

1. 前端搜索框的占位符写的是「点位 / 设备 / 工单 / 供应商 / 标题」，
   但 :func:`services.alarm._match` 的关键字只拼了 ``title/point/source/id``，
   真实的工单号（``RW001``）搜出来是 **0 条**。
2. 故事型报警的工单号存在 ``action.rw``（``"RW001/RW008"``），
   顶层 ``rw`` 一直是 ``None``，所以列表「关联工单」列永远显示 ``—``。

这里用纯函数钉住：只要工单号/供应商/批次出现在报警对象里，
关键字就必须能命中，且大小写不敏感。
"""
from __future__ import annotations

from services.alarm import _match

#: ALM-S1 的最小形状（取自 /api/v1/alarm/list 的真实响应）
ALM_S1 = {
    "id": "ALM-S1",
    "level": "红灯",
    "source": "SPC判异",
    "title": "面漆色差连续超上限",
    "point": "MQ-03",
    "points": [],
    "status": "已闭环",
    "time": "2026-11-03 10:05:00",
    "pool": "mes",
    "rw": "RW001/RW008",
    "rootCause": {"supplier": "苏州颜料化工", "cause": "施工黏度超标"},
    "trace": {"batch": "LOT-MQ-2610-B", "equipment": "EAU102FAN061_MA1"},
    "action": {"rw": "RW001/RW008"},
}


def _hit(kw: str, item: dict | None = None) -> bool:
    return _match(
        item or ALM_S1,
        level=None,
        status=None,
        point=None,
        source=None,
        start=None,
        end=None,
        keyword=kw,
        pool=None,
    )


def test_work_order_number_is_searchable():
    """两张工单号都能搜到同一条报警（多单合并写法 RW001/RW008）。"""
    assert _hit("RW001")
    assert _hit("RW008")
    assert not _hit("RW999")


def test_keyword_is_case_insensitive():
    """用户手打小写 rw001 也该命中。"""
    assert _hit("rw001")


def test_action_rw_counts_even_without_top_level_rw():
    """顶层 rw 缺失时仍按 action.rw 命中（过渡期的老响应形状）。"""
    item = {**ALM_S1}
    item.pop("rw")
    assert _hit("RW008", item)
    assert _hit("RW008", {**item, "action": {"rw": "RW001/RW008"}})


def test_supplier_and_batch_are_searchable():
    """占位符承诺的「供应商」也要兑现。"""
    assert _hit("苏州")
    assert _hit("LOT-MQ-2610-B")
    assert _hit("EAU102")


def test_filters_still_reject_other_items():
    """关键字不能因为放宽而误命中别的报警。"""
    assert not _hit("EAU102", {**ALM_S1, "trace": {"batch": "LOT-1", "equipment": "EAU999"}})
