# -*- coding: utf-8 -*-
"""tools —— Agent 可调用工具。

    server_tools.py   取数与分析工具（LangChain ``@tool``），装配进 create_deep_agent
    gen_dictionary.py 字典生成器（离线脚本，不是工具）

``gen_dictionary.py`` 是**离线生成器**，刻意不导出：它写 ``dict/`` 与 ``conf/``，
属于构建期产物，绝不能暴露给模型调用。
"""
from __future__ import annotations

__all__: list[str] = []
