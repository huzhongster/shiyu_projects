"""统一响应封装。

所有 ``/api/v1`` 下的 JSON 接口统一输出 ::

    {"code": 0, "message": "ok", "data": {...}, "traceId": "..."}
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.core.context import get_ctx


def envelope(data: Any, *, code: int = 0, message: str = "ok", trace_id: str | None = None) -> dict:
    return {
        "code": code,
        "message": message,
        "data": data,
        "traceId": trace_id or get_ctx().trace_id,
    }


def is_envelope(body: Any) -> bool:
    return isinstance(body, dict) and "code" in body and "traceId" in body


class EnvelopeRoute(APIRoute):
    """自动把控制器返回值包装成统一响应体。"""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            response = await original(request)
            if response.status_code >= 400:
                return response
            if "application/json" not in response.headers.get("content-type", ""):
                return response
            try:
                body = json.loads(response.body)
            except (ValueError, TypeError):
                return response
            if is_envelope(body):
                return response
            payload = envelope(body, trace_id=getattr(request.state, "trace_id", None))
            headers = {
                key: value
                for key, value in response.headers.items()
                if key.lower() not in {"content-length", "content-type"}
            }
            return JSONResponse(
                content=jsonable_encoder(payload),
                status_code=response.status_code,
                headers=headers,
                background=response.background,
            )

        return handler


__all__ = ["EnvelopeRoute", "envelope", "is_envelope"]
