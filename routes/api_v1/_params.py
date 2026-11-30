# -*- coding: utf-8 -*-
"""路由层公共参数校验。

这些规则属于「HTTP 参数怎么读」，不属于「业务怎么算」，所以放在路由层，
供 ``plan`` / ``downtime`` 共用 —— 同一组参数在两个模块里不该有两种解释。
"""
from __future__ import annotations

from core.api_errors import ApiError, ErrorCode


def pick_span(start: str = "", window: str = "") -> str:
    """合并 ``start`` 与 ``window`` 两个互斥的入参，返回服务层要的左端值。

    ``start`` 是**绝对时刻**，``window`` 是**相对跨度**，两者都能定窗口左端，
    同时给就是「你到底想按哪个」的歧义。以前写的是 ``start or window``：
    ``window`` 被静默丢掉，用户填的 -7d 不生效，页面上还看不出是参数问题。
    这里改成显式报错，把歧义还给调用方。
    """
    begin = str(start or "").strip()
    span = str(window or "").strip()
    if begin and span:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "start 与 window 互斥，只能给一个",
            hint="要固定日期就传 start（并同时给 stop）；要相对窗口就只传 window，如 window=-7d。",
        )
    return begin or span
