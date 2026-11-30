# -*- coding: utf-8 -*-
"""日期窗口工具 —— 用量统计与人效接口共用的一套「默认窗口 / 校验 / 分桶」规则。

## 为什么单独抽

``/api/usage/*`` 与 ``/api/ai-efficiency/*`` 是两套接口，但**日期语义必须一致**：
两端都含、只给一端时另一端按默认天数回推、跨度上限、非法日期报错文案。
抄两遍迟早写成两种行为，所以只留一份。

## 时间戳格式

库里两种格式并存，都按「前 10 位是日期」处理，不去解析时间部分：

* ``usage_events.ts``            → ``2026-11-25T10:00:00``（``T`` 分隔）
* ``ai_efficiency_record.created_at`` → ``2026-11-25 10:00:00``（空格分隔）

区间统一用**左闭右开**（``>= start 00:00:00`` 且 ``< 次日 00:00:00``），
这样能用上 ``ts`` / ``created_at`` 上的索引，``substr()`` 会把索引废掉。
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

__all__ = [
    "MAX_SPAN_DAYS",
    "DateRangeError",
    "today",
    "parse_date",
    "resolve_range",
    "next_day",
    "day_start",
    "iso_week_label",
    "period_key",
]

#: 单次查询允许的最大跨度（约 3 年）。再大就不是「看趋势」而是导全库了。
MAX_SPAN_DAYS = 1098


class DateRangeError(ValueError):
    """日期参数不合法 —— 路由层转成 400。"""


def today() -> date:
    """服务进程本地日期（与 ``usage_events.ts`` 的生成方式一致）。"""
    return datetime.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d").date()


def parse_date(value: str | None, field: str = "date") -> date | None:
    """``YYYY-MM-DD`` / ``YYYY-MM-DD HH:MM:SS`` / ``YYYY-MM-DDTHH:MM:SS`` → ``date``。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    head = text[:10]
    try:
        return datetime.strptime(head, "%Y-%m-%d").date()
    except ValueError as exc:
        raise DateRangeError(f"{field} 格式应为 YYYY-MM-DD") from exc


def resolve_range(
    start: str | None,
    end: str | None,
    default_days: int = 30,
    *,
    max_span: int = MAX_SPAN_DAYS,
) -> tuple[date, date]:
    """把两个可选日期补成闭区间。

    * 都没给 → ``[今天-(default_days-1), 今天]``
    * 只给 ``start`` → ``end = 今天``
    * 只给 ``end``   → ``start = end-(default_days-1)``
    """
    span = max(int(default_days or 1), 1)
    tail = parse_date(end, "end_date")
    head = parse_date(start, "start_date")
    anchor = today()
    if head is None and tail is None:
        tail = anchor
        head = tail - timedelta(days=span - 1)
    elif head is None:
        assert tail is not None
        head = tail - timedelta(days=span - 1)
    elif tail is None:
        tail = anchor
    if head > tail:
        raise DateRangeError("start_date 不能晚于 end_date")
    if (tail - head).days + 1 > max_span:
        raise DateRangeError(f"时间跨度不能超过 {max_span} 天")
    return head, tail


def next_day(value: date) -> date:
    return value + timedelta(days=1)


def day_start(value: date) -> str:
    """``date`` → ``YYYY-MM-DD 00:00:00``（``created_at`` 用）。"""
    return f"{value.isoformat()} 00:00:00"


def day_start_iso(value: date) -> str:
    """``date`` → ``YYYY-MM-DD T00:00:00``（``usage_events.ts`` 用）。"""
    return f"{value.isoformat()}T00:00:00"


def iso_week_label(value: date) -> str:
    """ISO 周标签 ``2026-W45``（周一为首日，跨年/53 周正确）。"""
    year, week, _ = value.isocalendar()
    return f"{year}-W{week:02d}"


def period_key(value: date, granularity: str) -> str:
    """按粒度出桶键。``hour`` 只在自定义窗口用，日聚合没有小时概念。"""
    if granularity == "month":
        return value.strftime("%Y-%m")
    if granularity == "week":
        return iso_week_label(value)
    return value.isoformat()
