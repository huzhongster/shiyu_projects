# -*- coding: utf-8 -*-
"""core.cache —— 进程内 TTL 缓存（供 ``/api/v1`` 大包接口使用）。

## 为什么不是 Redis

单进程、单实例、读多写零、QPS 个位数。引入 Redis 只会多一个要运维的故障点。
本模块用一把 ``RLock`` + 一个 dict，命中耗时 < 1µs，足够把
``/overview/kpi``（7 表 JOIN）、``/knowledge/package``（4,478 节点）、
``/datahub/govern``（跑技能脚本 0.5–2s）这些慢接口压到常量级。

## 用法

    from core.cache import ttl_cache

    @ttl_cache(60)                       # 秒
    def overview_kpi(days: int = 0):
        ...

    overview_kpi(days=0)                 # 首次真算
    overview_kpi(days=0)                 # 命中缓存
    overview_kpi(days=0, refresh=True)   # 绕过缓存并回填（前端 ?refresh=1 直通到这里）

``refresh=True`` **不会**被写进缓存键，因此 ``?refresh=1`` 与不带参数命中同一条目。

## 前端契约

``GET ...?refresh=1`` 必须绕过 TTL（``routes/api_v1/envelope.py`` 的
``flag(request, "refresh")`` 解析后透传）。TTL 约定：overview 60s、
supplier / equipment / knowledge / datahub 300s、spc **0（不缓存）**。

## 线程安全

FastAPI 的 ``def``（非 ``async def``）端点跑在 threadpool 里，同一函数会被
多个线程同时调用。所有读写都在 ``_LOCK`` 内，缓存值本身**不做深拷贝**：
调用方必须把返回值当只读（本项目所有 service 都返回新构造的 dict，天然满足）。
"""
from __future__ import annotations

import functools
import json
import threading
import time
from typing import Any, Callable, TypeVar

__all__ = [
    "ttl_cache",
    "cached",
    "clear_all",
    "clear_prefix",
    "invalidate",
    "set_maxsize",
    "stats",
    "cache_info",
]

F = TypeVar("F", bound=Callable[..., Any])

# key(bucket) -> (expire_at_monotonic, value)
_STORE: dict[str, tuple[float, Any]] = {}
# bucket -> {"hits": n, "misses": n, "sets": n, "skips": n}
_STAT: dict[str, dict[str, int]] = {}
_LOCK = threading.RLock()

_COUNTERS = ("hits", "misses", "sets", "skips")

#: 缓存条目上限。
#:
#: 旧实现**只靠 TTL**：过期条目只在被同一键重新读取（覆盖）或 ``stats(purge=True)``
#: 时才消失。而键里带的是请求参数 —— ``?days=`` / ``?start=&end=`` 这种由调用方
#: 决定的窗口会造出无限多个键，每个至少活到 TTL 到期；再也没有人请求第二次的键
#: （典型：某个陌生的时间窗查了一次）就**永远**躺在字典里。
#: 内网演示环境不会当场 OOM，但这属于"跑几天就变慢"的慢性病，而且没有任何信号。
DEFAULT_MAXSIZE = 1024
_MAXSIZE = DEFAULT_MAXSIZE


def set_maxsize(n: int) -> int:
    """设置条目上限（<=0 表示不限制），返回生效值。"""
    global _MAXSIZE
    with _LOCK:
        _MAXSIZE = max(0, int(n or 0))
        _evict_locked()
    return _MAXSIZE


def _evict_locked() -> int:
    """回收量：先清过期，再按 LRU 顺序淘汰。调用方需已持锁。"""
    now = time.monotonic()
    dead = [k for k, (exp, _) in _STORE.items() if exp <= now]
    for k in dead:
        _STORE.pop(k, None)
    removed = len(dead)
    if _MAXSIZE > 0:
        while len(_STORE) > _MAXSIZE:
            _STORE.pop(next(iter(_STORE)), None)
            removed += 1
    return removed


# ============================================================
# 内部工具
# ============================================================
def _bump(bucket: str, field: str, n: int = 1) -> None:
    row = _STAT.setdefault(bucket, {k: 0 for k in _COUNTERS})
    row[field] = row.get(field, 0) + n


def _freeze(value: Any) -> str:
    """把任意参数压成稳定字符串（用于缓存键）。

    ``json.dumps`` + ``sort_keys`` 保证 ``{"a":1,"b":2}`` 与 ``{"b":2,"a":1}``
    得到同一个键；不可序列化对象（``datetime`` 等）用 ``str()`` 兜底，
    因而不同 ``datetime`` 实例只要文本一致就共享缓存 —— 这正是期望行为。
    """
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):  # pragma: no cover - 极端兜底
        return repr(value)


def _make_key(bucket: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    return f"{bucket}#{_freeze(args)}#{_freeze(kwargs)}"


# ============================================================
# 装饰器
# ============================================================
def ttl_cache(ttl: float, *, name: str | None = None, key_prefix: str | None = None) -> Callable[[F], F]:
    """TTL 缓存装饰器。

    Args:
        ttl: 存活秒数。``<= 0`` 表示**不缓存**（装饰器退化为恒等包装，
            用于 ``/spc/*`` 这类必须实时的接口，保持代码形状一致）。
        name: 缓存桶名，默认 ``<模块>.<函数名>``，供 ``stats()`` 与定向清理用。

    Returns:
        包装后的函数，额外带三个属性：``cache_ttl`` / ``cache_name`` / ``cache_clear()``。
    """
    ttl = float(ttl or 0)

    def decorator(fn: F) -> F:
        bucket = name or key_prefix or f"{fn.__module__}.{fn.__qualname__}"

        if ttl <= 0:
            # 不缓存：保留属性以便 /health 展示与统一调用方式
            @functools.wraps(fn)
            def passthrough(*args: Any, **kwargs: Any) -> Any:
                kwargs.pop("refresh", None)
                return fn(*args, **kwargs)

            passthrough.cache_ttl = 0.0            # type: ignore[attr-defined]
            passthrough.cache_name = bucket        # type: ignore[attr-defined]
            passthrough.cache_clear = lambda: clear_prefix(bucket)  # type: ignore[attr-defined]
            return passthrough  # type: ignore[return-value]

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            refresh = bool(kwargs.pop("refresh", False))
            try:
                cache_key = _make_key(bucket, args, kwargs)
            except Exception:  # noqa: BLE001 - 键构造失败就别缓存了
                _bump(bucket, "skips")
                return fn(*args, **kwargs)

            if not refresh:
                now = time.monotonic()
                with _LOCK:
                    hit = _STORE.get(cache_key)
                    if hit is not None and hit[0] > now:
                        _bump(bucket, "hits")
                        # 命中即刷新 LRU 位置（dict 有序，pop+set 就是移到队尾）。
                        # 不做这步，淘汰的会变成"最早写入"而不是"最久未用"，
                        # 而每次请求都会用到的那几个键恰好最早写入 —— 先把热数据赶走。
                        _STORE[cache_key] = _STORE.pop(cache_key)
                        return hit[1]
                _bump(bucket, "misses")

            value = fn(*args, **kwargs)
            with _LOCK:
                _STORE.pop(cache_key, None)
                _STORE[cache_key] = (time.monotonic() + ttl, value)
                _evict_locked()
            _bump(bucket, "sets")
            return value

        wrapper.cache_ttl = ttl              # type: ignore[attr-defined]
        wrapper.cache_name = bucket          # type: ignore[attr-defined]
        wrapper.cache_clear = lambda: clear_prefix(bucket)  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]

    return decorator


#: ``@ttl_cache`` 的别名，便于在不同风格的文件里选读起来顺手的那个。
cached = ttl_cache


# ============================================================
# 运维接口
# ============================================================
def clear_all() -> int:
    """清空全部缓存，返回清掉的条目数。"""
    with _LOCK:
        n = len(_STORE)
        _STORE.clear()
    return n


def clear_prefix(prefix: str) -> int:
    """清空某个桶（或桶前缀）下的缓存，返回清掉的条目数。"""
    with _LOCK:
        keys = [k for k in _STORE if k.startswith(prefix)]
        for k in keys:
            _STORE.pop(k, None)
    return len(keys)


def invalidate(*args: Any, bucket: str | None = None, **kwargs: Any) -> bool:
    """精确失效某一次调用对应的缓存条目（写操作后调用）。"""
    if not bucket:
        return False
    key = _make_key(bucket, args, kwargs)
    with _LOCK:
        return _STORE.pop(key, None) is not None


def _purge_expired() -> int:
    now = time.monotonic()
    with _LOCK:
        dead = [k for k, (exp, _) in _STORE.items() if exp <= now]
        for k in dead:
            _STORE.pop(k, None)
    return len(dead)


def stats(*, purge: bool = False) -> dict[str, Any]:
    """缓存运行状况（供 ``/health`` 与排障）。

    Args:
        purge: 先清理过期条目再统计（会短暂持锁，``/health`` 走轻量路径不必开）。
    """
    if purge:
        _purge_expired()
    with _LOCK:
        entries = len(_STORE)
        rows = {b: dict(v) for b, v in _STAT.items()}
    hits = sum(r.get("hits", 0) for r in rows.values())
    misses = sum(r.get("misses", 0) for r in rows.values())
    total = hits + misses
    return {
        "entries": entries,
        "maxsize": _MAXSIZE,
        "hits": hits,
        "misses": misses,
        "hitRate": round(hits / total, 4) if total else 0.0,
        "buckets": rows,
    }


#: ``stats()`` 的别名（命名与 functools.lru_cache 的 ``cache_info`` 对齐）。
cache_info = stats
