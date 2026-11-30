# -*- coding: utf-8 -*-
"""core.app_runtime — 运行期符号解析器（组合根共享槽位）。

与 deepagent_plc/core/app_runtime.py 同构，但**去掉了 ``sys.modules["server"]`` 反查**。

源项目用 ``resolve(name)`` 读 server 模块的同名全局，以便白盒测试
``monkeypatch.setattr(server, "...", ...)``。那条路径有两个问题：

  1. 导入顺序脆弱 —— 必须先 import server 才能 resolve；
  2. 循环依赖温床 —— core 依赖 server，而 server 又依赖 core。

本项目改为**显式容器**：``server.py`` 装配完成后调用 ``bind()`` 把符号写进容器，
其余模块用 ``resolve(name, fallback)`` 读。测试要替换时调 ``bind(name, fake)`` 即可，
行为与源项目 monkeypatch 等价，但没有反查。

用法::

    from core import app_runtime

    # server.py 装配期
    app_runtime.bind("agent", agent)
    app_runtime.bind("PROJECT_ROOT", PROJECT_ROOT)

    # 其它模块运行期
    agent = app_runtime.resolve("agent")            # 缺失返回 None
    root = app_runtime.resolve("PROJECT_ROOT", Path("."))
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("changcheng_plc.app_runtime")

_MISSING = object()

# 运行期符号槽位
_SLOTS: dict[str, Any] = {}


def bind(name: str, value: Any) -> None:
    """把符号写入运行期容器（装配期调用；测试可用于打桩）。"""
    _SLOTS[name] = value


def bind_many(mapping: dict[str, Any]) -> None:
    """批量写入。"""
    _SLOTS.update(mapping)


def unbind(name: str) -> None:
    """移除一个符号槽位（测试清理用）。"""
    _SLOTS.pop(name, None)


def clear() -> None:
    """清空全部槽位（测试隔离用）。"""
    _SLOTS.clear()


def resolve(name: str, fallback: Any = None) -> Any:
    """读取运行期符号；未绑定时返回 fallback。"""
    value = _SLOTS.get(name, _MISSING)
    return fallback if value is _MISSING else value


def require(name: str) -> Any:
    """读取运行期符号；未绑定时抛 RuntimeError（用于必须装配的符号）。"""
    value = _SLOTS.get(name, _MISSING)
    if value is _MISSING:
        raise RuntimeError(
            f"运行期符号 '{name}' 未装配。请确认 server.py 已完成 bind()。"
        )
    return value


def has(name: str) -> bool:
    """判断符号是否已装配。"""
    return name in _SLOTS


def snapshot() -> dict[str, str]:
    """已装配符号的名称与类型清单（供 /health 排查，不暴露对象内容）。"""
    return {k: type(v).__name__ for k, v in sorted(_SLOTS.items())}
