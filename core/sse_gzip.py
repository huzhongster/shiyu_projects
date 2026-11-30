"""压缩中间件的 SSE 例外。

## 为什么需要这个文件（这是一次真实故障的修复）

Starlette 的 `GZipMiddleware` 对流式响应是**逐帧压缩但从不 flush** 的：

```python
# starlette/middleware/gzip.py（简化）
body = message.get("body", b"")
self.gzip_file.write(body)                  # 写进 GzipFile 内部缓冲
message["body"] = self.gzip_buffer.getvalue()   # 只取「已经压出来的字节」
await self.send(message)
```

`gzip.GzipFile` 自己还有一层 deflate 缓冲，几十~几百字节的 SSE 帧远不足以让它
吐出字节，只有流结束时 `close()` 才会把整段刷出来。结果：

- 后端**确实**在逐 token 发（`curl -N --compressed` 之外看不出问题）；
- 浏览器收到的却是「回答结束才一次性到达的一大坨」；
- pytest 用 `TestClient` 会把整个 body 解压后再断言，所以测试全绿也发现不了。

对普通 JSON / 下载响应没有影响（它们本来就一次性结束），所以这个例外只针对
`Accept: text/event-stream`：命中就整条流原样透传，不压缩、不缓冲。

反向代理侧还有一层缓冲（nginx 的 `proxy_buffering`），那一层由响应头
`X-Accel-Buffering: no` 关闭，见 `core/chat_runtime.sse_headers()`。
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

#: 命中这个 Accept 片段就跳压缩（EventSource 与手写 fetch 都会带）
SSE_ACCEPT = "text/event-stream"


def wants_event_stream(scope: Scope) -> bool:
    """请求是否在要一条 SSE 流。"""
    if scope.get("type") != "http":
        return False
    return SSE_ACCEPT in Headers(scope=scope).get("accept", "").lower()


class SSEAwareGZipMiddleware(GZipMiddleware):
    """`GZipMiddleware` 的子类：SSE 请求不压缩，其余行为完全继承。"""

    def __init__(self, app: ASGIApp, minimum_size: int = 500, compresslevel: int = 9) -> None:
        super().__init__(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if wants_event_stream(scope):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


__all__ = ["SSEAwareGZipMiddleware", "SSE_ACCEPT", "wants_event_stream"]
