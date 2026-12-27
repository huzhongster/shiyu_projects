# -*- coding: utf-8 -*-
"""routes —— HTTP 接口层。

    system_routes.py  /health /meta /dict/{name} /skills /download
    chat_routes.py    /chat（一次性） /chat/stream（SSE 流式）

约定：

- 路由层**只做协议转换**（HTTP ↔ 领域对象），不含业务口径。取数口径在
  ``skills/_shared/``，装配在 ``server.py``，本层只负责把请求翻译成 Agent 调用、
  把 Agent 的事件流翻译成 SSE。
- 所有跨模块共享对象（agent、版本号、路径）都经 ``core.app_runtime`` 解析，
  路由不反向 import ``server``，避免循环依赖。
"""
from __future__ import annotations

__all__: list[str] = []
