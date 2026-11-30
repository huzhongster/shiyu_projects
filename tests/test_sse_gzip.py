"""SSE 必须绕过 gzip。

回归的现场：`GZipMiddleware` 对流式响应逐帧压缩但从不 flush，几百字节的 SSE 帧
被 GzipFile 攒到流结束才一次发出，前端表现为「回答完毕才显示」。这组测试直接驱动
中间件，断言 SSE 请求的每一帧都被单独透传、没有被压缩。
"""

from __future__ import annotations

import asyncio
import gzip
from typing import Any

from core.sse_gzip import SSEAwareGZipMiddleware, wants_event_stream


def _scope(accept: str) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/chat/stream",
        "raw_path": b"/chat/stream",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"127.0.0.1:8021"),
            (b"accept", accept.encode()),
            (b"accept-encoding", b"gzip, deflate"),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8021),
    }


def _run(accept: str, chunks: list[bytes]) -> list[dict[str, Any]]:
    """让一段 N 帧的响应穿过中间件，收集实际被 send 的消息。"""

    async def app(scope: Any, receive: Any, send: Any) -> None:  # noqa: ANN401
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain; charset=utf-8")],
            }
        )
        for index, chunk in enumerate(chunks):
            await send(
                {
                    "type": "http.response.body",
                    "body": chunk,
                    "more_body": index < len(chunks) - 1,
                }
            )

    captured: list[dict[str, Any]] = []

    async def send(message: dict[str, Any]) -> None:
        captured.append(message)

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    middleware = SSEAwareGZipMiddleware(app, minimum_size=1)
    asyncio.run(middleware(_scope(accept), receive, send))
    return captured


def test_wants_event_stream_matches_accept_header() -> None:
    assert wants_event_stream(_scope("text/event-stream")) is True
    assert wants_event_stream(_scope("text/event-stream; charset=utf-8")) is True
    assert wants_event_stream(_scope("application/json")) is False
    assert wants_event_stream(_scope("*/*")) is False
    # 非 http 作用域（websocket / lifespan）一律不当成 SSE
    assert wants_event_stream({"type": "websocket", "headers": []}) is False


def test_sse_frames_are_passed_through_uncompressed() -> None:
    chunks = [b"data: {\"i\":1}\n\n", b"data: {\"i\":2}\n\n", b"data: {\"i\":3}\n\n"]
    messages = _run("text/event-stream", chunks)

    headers = dict(messages[0]["headers"])
    assert b"content-encoding" not in headers, "SSE 一旦被压缩就会攒到流结束才到达浏览器"

    bodies = messages[1:]
    # 关键断言：帧数一一对应，没有被合并成最后一大坨
    assert len(bodies) == len(chunks)
    assert b"".join(body["body"] for body in bodies) == b"".join(chunks)
    assert bodies[0]["more_body"] is True and bodies[-1]["more_body"] is False


def test_regular_response_is_still_compressed() -> None:
    payload = b'{"rows": []}' * 300
    messages = _run("application/json", [payload])

    headers = dict(messages[0]["headers"])
    assert headers[b"content-encoding"] == b"gzip"
    assert gzip.decompress(messages[-1]["body"]) == payload
