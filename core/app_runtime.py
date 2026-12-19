# -*- coding: utf-8 -*-
"""core.app_runtime — 运行期符号解析器（组合根共享槽位）。

背景：server.py 从 4500+ 行单体入口收缩为装配层后，`agent`、`_llm_instance`、
`PROJECT_ROOT`、`_check_quota_or_raise` 等符号仍需"以 server 模块全局为准"，以便：

  1. 既有白盒测试通过 ``monkeypatch.setattr(server, "<name>", ...)`` 注入替身；
  2. 运行期热替换（例如切换 LLM 实例、临时替换 Agent）。

因此拆分出去的模块统一用 ``resolve("<name>", <本地默认值>)`` 读取这些符号：
优先返回 server 模块的同名全局，取不到时退回本地默认实现。
后续若把测试改为按新模块 patch，可直接删除本解析器。
"""
from __future__ import annotations

import sys
from typing import Any

_MISSING = object()


def resolve(name: str, fallback: Any = None) -> Any:
    """优先取 server 模块同名全局，否则返回 fallback。"""
    mod = sys.modules.get("server")
    if mod is not None:
        value = getattr(mod, name, _MISSING)
        if value is not _MISSING:
            return value
    return fallback
