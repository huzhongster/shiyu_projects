# -*- coding: utf-8 -*-
"""路由包。``system_routes`` 与 ``chat_routes`` 由 ``server.py`` 装配；
``api_v1`` 是**确定性**接口集合（不经过 LLM，可离线测试）。
"""
from __future__ import annotations

from . import chat_routes, system_routes

__all__ = ["chat_routes", "system_routes"]
