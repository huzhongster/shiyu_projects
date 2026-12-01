"""缓存抽象：Redis 优先，未配置时降级为进程内实现（本地开发/测试）。"""

from __future__ import annotations

import time
from typing import Any

from app.core.config import settings

try:  # pragma: no cover
    from redis.asyncio import Redis
except ImportError:  # pragma: no cover
    Redis = None  # type: ignore[assignment]


class InMemoryCache:
    """最小可用实现：TTL + 前缀删除 + 计数器。"""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, float | None]] = {}

    def _alive(self, key: str) -> bool:
        item = self._data.get(key)
        if item is None:
            return False
        _, expire_at = item
        if expire_at is not None and expire_at < time.time():
            self._data.pop(key, None)
            return False
        return True

    async def get(self, key: str) -> str | None:
        return self._data[key][0] if self._alive(key) else None

    async def set(self, key: str, value: str, ttl: int | None = None) -> None:
        self._data[key] = (value, time.time() + ttl if ttl else None)

    async def setnx(self, key: str, value: str, ttl: int | None = None) -> bool:
        if self._alive(key):
            return False
        await self.set(key, value, ttl)
        return True

    async def delete(self, *keys: str) -> int:
        return sum(1 for k in keys if self._data.pop(k, None) is not None)

    async def delete_prefix(self, prefix: str) -> int:
        targets = [k for k in list(self._data) if k.startswith(prefix)]
        return await self.delete(*targets)

    async def incr(self, key: str, ttl: int | None = None) -> int:
        current = int(await self.get(key) or 0) + 1
        expire_at = self._data.get(key, (None, None))[1]
        self._data[key] = (str(current), expire_at or (time.time() + ttl if ttl else None))
        return current

    async def expire(self, key: str, ttl: int) -> None:
        if self._alive(key):
            self._data[key] = (self._data[key][0], time.time() + ttl)

    async def close(self) -> None:
        self._data.clear()


class RedisCache:
    def __init__(self, url: str) -> None:
        assert Redis is not None, "redis 未安装"
        self._client: Any = Redis.from_url(url, decode_responses=True)

    async def get(self, key: str) -> str | None:
        return await self._client.get(key)

    async def set(self, key: str, value: str, ttl: int | None = None) -> None:
        await self._client.set(key, value, ex=ttl)

    async def setnx(self, key: str, value: str, ttl: int | None = None) -> bool:
        return bool(await self._client.set(key, value, ex=ttl, nx=True))

    async def delete(self, *keys: str) -> int:
        return int(await self._client.delete(*keys)) if keys else 0

    async def delete_prefix(self, prefix: str) -> int:
        removed = 0
        async for key in self._client.scan_iter(match=f"{prefix}*"):
            removed += await self.delete(key)
        return removed

    async def incr(self, key: str, ttl: int | None = None) -> int:
        value = int(await self._client.incr(key))
        if value == 1 and ttl:
            await self._client.expire(key, ttl)
        return value

    async def expire(self, key: str, ttl: int) -> None:
        await self._client.expire(key, ttl)

    async def close(self) -> None:
        await self._client.close()


_cache: InMemoryCache | RedisCache | None = None


def get_cache() -> InMemoryCache | RedisCache:
    global _cache
    if _cache is None:
        if settings.redis_url and Redis is not None:
            try:
                _cache = RedisCache(settings.redis_url)
            except Exception:  # pragma: no cover - 连接失败降级
                _cache = InMemoryCache()
        else:
            _cache = InMemoryCache()
    return _cache


def set_cache(cache: InMemoryCache | RedisCache | None) -> None:
    global _cache
    _cache = cache


# --------------------------------------------------------------------- 键约定
def perm_key(tenant_id: int, user_id: int) -> str:
    return f"perm:{tenant_id}:{user_id}"


def idle_key(tenant_id: int, key: str) -> str:
    return f"idem:{tenant_id}:{key}"


def rate_key(scope: str, ident: str) -> str:
    return f"rate:{scope}:{ident}"


async def invalidate_tenant_permissions(tenant_id: int) -> int:
    return await get_cache().delete_prefix(f"perm:{tenant_id}:")
