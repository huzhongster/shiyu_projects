"""进程内 SSE 事件代理：订阅/发布，含心跳与慢消费者保护。"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.core.logging import get_logger

log = get_logger("app.realtime")

HEARTBEAT_SECONDS = 15
MAX_QUEUE = 200


@dataclass
class Subscriber:
    id: str
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=MAX_QUEUE))
    created_at: float = field(default_factory=time.monotonic)
    dropped: int = 0

    def offer(self, event: dict[str, Any]) -> None:
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            # 慢消费者：丢弃最旧事件，保证连接不阻塞生产者
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(event)
            except Exception:  # pragma: no cover
                pass
            self.dropped += 1


class EventBroker:
    """单进程事件总线。多实例部署时应替换为 Redis Pub/Sub 或 MQ。"""

    def __init__(self) -> None:
        self._subscribers: dict[str, Subscriber] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._recent: deque[dict[str, Any]] = deque(maxlen=50)

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    # ---------------------------------------------------------- 订阅管理
    def subscribe(self) -> Subscriber:
        sub = Subscriber(id=uuid.uuid4().hex[:12])
        self._subscribers[sub.id] = sub
        log.info("sse_subscribe", extra={"subscriber": sub.id, "total": len(self._subscribers)})
        return sub

    def unsubscribe(self, sub: Subscriber) -> None:
        self._subscribers.pop(sub.id, None)
        log.info("sse_unsubscribe", extra={"subscriber": sub.id, "total": len(self._subscribers)})

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        return list(self._recent)[-limit:]

    # ---------------------------------------------------------- 发布
    def publish_sync(self, event_type: str, data: dict[str, Any]) -> None:
        """在同步代码（请求处理器/服务层）中调用，线程安全地投递到事件循环。"""
        event = {
            "type": event_type,
            "ts": time.time(),
            "data": data,
        }
        self._recent.append(event)
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None

        if running is loop:
            # 已在事件循环线程内，直接分发
            self._dispatch(event)
        else:
            loop.call_soon_threadsafe(self._dispatch, event)

    async def publish(self, event_type: str, data: dict[str, Any]) -> None:
        self.publish_sync(event_type, data)

    def _dispatch(self, event: dict[str, Any]) -> None:
        for sub in list(self._subscribers.values()):
            sub.offer(event)


broker = EventBroker()


def encode_sse(event: dict[str, Any]) -> str:
    payload = json.dumps(event, ensure_ascii=False, default=str)
    return f"event: {event['type']}\ndata: {payload}\n\n"


def encode_heartbeat() -> str:
    return f": heartbeat {int(time.time())}\n\n"
