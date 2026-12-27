# -*- coding: utf-8 -*-
"""services.warning_context —— 当前请求的预警工单业务域上下文。

默认 ``paint``，兼容既有涂装接口与服务测试；其它业务域（车门拧紧 / 供应商 /
整改超期）通过 ``domain=...`` 在路由依赖中切换，所有底层查询/动作表按上下文选择。
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

from services.warning_domains import DOMAINS, PIPELINE_DOMAIN

_ALLOWED = tuple(DOMAINS.keys())
_DOMAIN: ContextVar[str] = ContextVar("warning_domain", default=PIPELINE_DOMAIN)


def current_domain() -> str:
    dom = str(_DOMAIN.get() or PIPELINE_DOMAIN)
    return dom if dom in DOMAINS else PIPELINE_DOMAIN


def set_domain(domain: str):
    dom = str(domain or PIPELINE_DOMAIN).strip().lower()
    if dom not in _ALLOWED:
        dom = PIPELINE_DOMAIN
    return _DOMAIN.set(dom)


def reset_domain(token) -> None:
    _DOMAIN.reset(token)


@contextmanager
def use_domain(domain: str) -> Iterator[str]:
    token = set_domain(domain)
    try:
        yield current_domain()
    finally:
        reset_domain(token)


async def warning_domain_middleware(request, call_next):
    """在异步请求上下文里设置 domain，Safe 跨线程池传播到同步端点。"""
    domain = request.query_params.get("domain") or PIPELINE_DOMAIN
    token = set_domain(domain)
    try:
        return await call_next(request)
    finally:
        reset_domain(token)
