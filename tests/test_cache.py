# -*- coding: utf-8 -*-
"""tests/test_cache.py —— 进程内 TTL 缓存的边界行为。

## 被修的缺陷

旧实现**只靠 TTL**，没有条目上限：

```python
_STORE[cache_key] = (time.monotonic() + ttl, value)
```

过期条目只在"同一个键再次被读取（被覆盖）"或 ``stats(purge=True)`` 时才消失。
键里带着调用方给的参数（``?days=``、``?start=&end=``、任意 ``point`` 拼写…），
所以键空间实际上是无界的：某个陌生时间窗被查过一次、之后再没人查，
那条记录就**永远**留在字典里。演示环境不会当场崩，但这是"跑几天变慢"的慢性病，
而且没有任何指标能看出来。

现在三条：命中刷新 LRU 位置、写入时先清过期再按 LRU 淘汰、``stats()`` 报出上限。
"""
from __future__ import annotations

import time

import pytest

from core import cache


@pytest.fixture(autouse=True)
def clean():
    """每个用例前后都把全局缓存恢复原样（它是模块级单例）。"""
    cache.clear_all()
    cache.set_maxsize(cache.DEFAULT_MAXSIZE)
    yield
    cache.clear_all()
    cache.set_maxsize(cache.DEFAULT_MAXSIZE)


def test_hit_and_miss_counting() -> None:
    calls = {"n": 0}

    @cache.ttl_cache(60, name="test.cache.hit")
    def slow(x: int) -> int:
        calls["n"] += 1
        return x * 2

    assert slow(2) == 4
    assert slow(2) == 4
    assert calls["n"] == 1, "第二次必须命中缓存"

    assert slow(3) == 6
    assert calls["n"] == 2, "不同参数不能串用"

    row = cache.stats()["buckets"]["test.cache.hit"]
    assert row["hits"] == 1
    assert row["misses"] == 2


def test_refresh_bypasses_cache_but_refills() -> None:
    calls = {"n": 0}

    @cache.ttl_cache(60, name="test.cache.refresh")
    def f(x: int) -> int:
        calls["n"] += 1
        return calls["n"]

    assert f(1) == 1
    assert f(1) == 1
    assert f(1, refresh=True) == 2, "refresh 必须真算"
    assert f(1) == 2, "refresh 的结果要回填缓存"


def test_maxsize_evicts_oldest() -> None:
    cache.set_maxsize(3)
    calls: list[int] = []

    @cache.ttl_cache(60, name="test.cache.maxsize")
    def f(x: int) -> int:
        calls.append(x)
        return x

    for i in range(5):
        f(i)

    assert cache.stats()["entries"] <= 3
    assert cache.stats()["maxsize"] == 3
    # 最早的两个被淘汰，最后三个还在（再调不会重新计算）
    before = len(calls)
    f(4)
    f(3)
    assert len(calls) == before, "最近写入的条目不该被淘汰"
    f(0)
    assert len(calls) == before + 1, "最早的条目应该已经不在了"


def test_hit_refreshes_lru_position() -> None:
    """被频繁读取的键不能被当成\"最早写入\"优先淘汰。"""
    cache.set_maxsize(2)

    @cache.ttl_cache(60, name="test.cache.lru")
    def f(x: int) -> int:
        return x

    f("hot")
    f("cold")
    f("hot")            # 命中 → hot 移到队尾
    f("new")            # 触发淘汰 → 被淘汰的应该是 cold

    cache_stats = cache.stats()["buckets"]["test.cache.lru"]
    hits_before = cache_stats["hits"]
    f("hot")
    assert cache.stats()["buckets"]["test.cache.lru"]["hits"] == hits_before + 1


def test_expired_entry_is_reclaimed_on_write() -> None:
    """过期条目在下次写入时被回收，不依赖有人来 purge。"""
    @cache.ttl_cache(0.02, name="test.cache.expire")
    def f(x: int) -> int:
        return x

    f(1)
    assert cache.stats()["entries"] == 1
    time.sleep(0.05)

    @cache.ttl_cache(60, name="test.cache.expire.other")
    def g(x: int) -> int:
        return x

    g(1)  # 任何一次写入都会顺带清过期
    buckets = cache.stats()["buckets"]
    # 条目已经被清掉（键空间归零，只剩这一次写入的）
    assert cache.stats()["entries"] == 1
    assert "test.cache.expire" in buckets  # 计数器保留（统计用）


def test_clear_prefix_is_domain_scoped() -> None:
    @cache.ttl_cache(60, name="test.cache.a")
    def a(x: int) -> int:
        return x

    @cache.ttl_cache(60, name="test.cache.b")
    def b(x: int) -> int:
        return x

    a(1)
    b(1)
    assert cache.clear_prefix("test.cache.a") == 1
    assert cache.stats()["entries"] == 1, "另一个桶的缓存不能被顺手清掉"


def test_decorated_function_exposes_cache_clear() -> None:
    @cache.ttl_cache(60, name="test.cache.clear")
    def f(x: int) -> int:
        return x

    f(1)
    assert f.cache_name == "test.cache.clear"
    assert f.cache_ttl == 60.0
    assert f.cache_clear() == 1


def test_ttl_zero_is_passthrough() -> None:
    """``ttl<=0`` 表示不缓存（``/spc/*`` 这类必须实时的接口）。"""
    calls = {"n": 0}

    @cache.ttl_cache(0, name="test.cache.none")
    def f(x: int) -> int:
        calls["n"] += 1
        return x

    f(1)
    f(1)
    assert calls["n"] == 2
    assert cache.stats()["entries"] == 0
