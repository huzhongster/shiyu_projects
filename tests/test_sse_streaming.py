# -*- coding: utf-8 -*-
"""tests/test_sse_streaming.py —— 流式接口不能被 gzip 缓冲（回归钉子）。

背景
----
``server.py`` 全局挂了 ``GZipMiddleware``。Starlette 的 gzip 走的是 zlib 流式
压缩：它只在内部缓冲攒够若干 KB 时才吐一次。SSE 的单帧 ``data: {...}\\n\\n``
往往只有几十字节（``token`` 帧甚至只有 1–3 字节），于是浏览器会在
"正在连接问答引擎…"上干等十几秒，然后**一次性刷出整段回答**，流式形同虚设。

实测（优化前 / 优化后，同一后端、同一问题）：
* 优化前：``content-encoding: gzip``，浏览器端长度 11 → 1594 一次性跳变；
* 优化后：``content-encoding: identity``，200 ms 一帧连续增长（9.6s→15.8s 共
  40 个采样点长度阶梯上升）。

修复方式：所有 ``text/event-stream`` 响应统一带 ``Content-Encoding: identity``，
Starlette 的 GZipResponder 见到响应已有该头就原样透传。本文件把这个约定钉死。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.gzip import GZipMiddleware

ROOT = Path(__file__).resolve().parents[1]


def test_sse_headers_contract() -> None:
    """``sse_headers()`` 必须同时给出 identity / no-transform / no-buffer。"""
    from core.chat_runtime import sse_headers

    h = {k.lower(): v for k, v in sse_headers().items()}
    assert h["content-encoding"] == "identity", "缺少 identity 就会被 GZipMiddleware 缓冲"
    assert "no-transform" in h["cache-control"]
    assert "no-cache" in h["cache-control"]
    assert h["x-accel-buffering"] == "no"


def test_gzip_middleware_skips_identity_stream() -> None:
    """带 identity 头的 SSE 在 GZipMiddleware 下必须逐帧透传（不被压缩）。"""
    from core.chat_runtime import sse, sse_headers

    app = FastAPI()
    app.add_middleware(GZipMiddleware, minimum_size=1)  # 故意压低阈值，逼它压缩

    @app.get("/stream")
    def stream():  # noqa: ANN202
        def gen():  # noqa: ANN202
            for i in range(5):
                yield sse({"type": "token", "content": str(i)})

        return StreamingResponse(gen(), media_type="text/event-stream", headers=sse_headers())

    with TestClient(app) as client:
        # TestClient/httpx 默认发 Accept-Encoding: gzip, deflate —— 正是浏览器行为
        resp = client.get("/stream", headers={"Accept-Encoding": "gzip"})
        assert resp.status_code == 200
        assert resp.headers["content-encoding"] == "identity"
        # 内容必须是可逐帧解析的明文，而不是一坨 gzip 字节
        frames = [f for f in re.split(r"\r?\n\r?\n", resp.text) if f.strip()]
        assert len(frames) == 5, resp.text
        assert all(f.startswith("data: ") for f in frames)


def test_gzip_middleware_would_buffer_without_identity() -> None:
    """反证：普通流式响应**不带** identity 头就会被压成 gzip（否则上一条用例没意义）。

    Starlette ≥ 1.0 的 ``GZipMiddleware`` 默认把 ``text/event-stream`` 放进
    ``DEFAULT_EXCLUDED_CONTENT_TYPES``，SSE 不再被压缩——所以这里改用
    ``text/plain`` 才逼得出压缩。这不代表 identity 头可以去掉：中间代理/CDN
    未必有同样的豁免，头仍是我们自己的显式保证。
    """
    app = FastAPI()
    app.add_middleware(GZipMiddleware, minimum_size=1)

    @app.get("/plain")
    def plain():  # noqa: ANN202
        def gen():  # noqa: ANN202
            for i in range(5):
                yield f"data: {i}\n\n"

        return StreamingResponse(gen(), media_type="text/plain")

    with TestClient(app) as client:
        resp = client.get("/plain", headers={"Accept-Encoding": "gzip"})
        assert resp.headers["content-encoding"] == "gzip", "Starlette 版本行为变了？请重新评估本用例"

    # 同一份内容带上 identity 头则必须原样透传
    app2 = FastAPI()
    app2.add_middleware(GZipMiddleware, minimum_size=1)

    @app2.get("/plain")
    def plain2():  # noqa: ANN202
        def gen():  # noqa: ANN202
            for i in range(5):
                yield f"data: {i}\n\n"

        return StreamingResponse(
            gen(), media_type="text/plain", headers={"content-encoding": "identity"}
        )

    with TestClient(app2) as client:
        resp = client.get("/plain", headers={"Accept-Encoding": "gzip"})
        assert resp.headers["content-encoding"] == "identity"
        assert resp.text.startswith("data: 0")


@pytest.mark.parametrize(
    "rel_path, need",
    [
        ("routes/api_v1/qa_routes.py", "sse_headers()"),
        ("routes/chat_routes.py", "sse_headers()"),
    ],
)
def test_stream_routes_use_shared_headers(rel_path: str, need: str) -> None:
    """所有 SSE 端点都必须走 ``sse_headers()``，不许各写各的头。"""
    src = (ROOT / rel_path).read_text(encoding="utf-8")
    assert "text/event-stream" in src
    assert need in src, f"{rel_path} 的流式响应没有使用 core.chat_runtime.sse_headers()"
    # 反向检查：不允许再出现手写的 content-encoding: identity 兜底
    assert "Content-Encoding\": \"identity\"" not in src
