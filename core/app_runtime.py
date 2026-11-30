# -*- coding: utf-8 -*-
"""显式符号容器。

启动时把 ``agent`` / 模型名 / 工具名列表等绑进这里，路由层用 ``resolve()``
取。**禁止 ``import server``** —— 那会让模块被加载两次（一次作 ``__main__``、
一次作 ``server``），出现两个 ``agent`` 实例与循环导入。
"""
from __future__ import annotations

from typing import Any

_SLOTS: dict[str, Any] = {}


def bind(name: str, value: Any) -> None:
    _SLOTS[name] = value


def bind_many(mapping: dict[str, Any]) -> None:
    _SLOTS.update(mapping)


def resolve(name: str, fallback: Any = None) -> Any:
    return _SLOTS.get(name, fallback)


def require(name: str) -> Any:
    if name not in _SLOTS:
        raise RuntimeError(f"运行期符号未绑定：{name}")
    return _SLOTS[name]


def snapshot() -> dict[str, Any]:
    """给 ``/health`` 与测试用的只读快照（浅拷贝）。"""
    return dict(_SLOTS)


def clear() -> None:
    _SLOTS.clear()
