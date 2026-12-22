"""进程内固定窗口限流器。

单实例部署场景足够用；多实例需换成 Redis 原子计数（见 AGENTS.md 遗留事项）。
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict

from app.core.errors import RateLimitedError


class FixedWindowLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, window_seconds: int = 60) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._hits[key]
            # 就地裁剪过期记录，避免字典无限增长
            if bucket and bucket[0] < cutoff:
                self._hits[key] = bucket = [t for t in bucket if t >= cutoff]
            if len(bucket) >= limit:
                retry_after = int(window_seconds - (now - bucket[0])) + 1
                raise RateLimitedError(
                    f"请求过于频繁，请在 {max(retry_after, 1)} 秒后重试",
                    details={"retry_after_seconds": max(retry_after, 1)},
                )
            bucket.append(now)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


limiter = FixedWindowLimiter()