# -*- coding: utf-8 -*-
"""极简 TTL 缓存（进程内、单线程语义足够）。

MES 大表扫描很贵，概览类接口用 60s 缓存；分析类接口用 300s。故意不引入
第三方缓存库 —— 单进程 POC 下没必要，且多进程会各自持有一份，语义更直白。
"""
from __future__ import annotations

import functools
import threading
import time
from typing import Any, Callable

_LOCK = threading.Lock()
_STORE: dict[str, tuple[float, Any]] = {}


def ttl_cache(seconds: int = 60) -> Callable:
    """按「函数名 + 参数」缓存返回值 ``seconds`` 秒。"""

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            key = f"{func.__module__}.{func.__qualname__}|{args!r}|{sorted(kwargs.items())!r}"
            now = time.monotonic()
            with _LOCK:
                hit = _STORE.get(key)
                if hit is not None and hit[0] > now:
                    return hit[1]
            value = func(*args, **kwargs)
            with _LOCK:
                _STORE[key] = (now + seconds, value)
            return value

        wrapper.cache_clear = lambda: clear()  # type: ignore[attr-defined]
        return wrapper

    return decorator


def clear() -> None:
    with _LOCK:
        _STORE.clear()


def stats() -> dict[str, int]:
    with _LOCK:
        now = time.monotonic()
        live = sum(1 for expiry, _ in _STORE.values() if expiry > now)
    return {"entries": len(_STORE), "live": live}
