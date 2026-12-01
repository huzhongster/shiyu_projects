"""幂等键中间件：``Idempotency-Key`` 请求头 → 24 小时内重放首次响应。

设计要点
--------
* **位置**：作为中间件放在限流之后、业务路由之前，因此对全部写接口生效，
  无需在每个路由上挂依赖，也不会漏掉后续新增的接口。
* **作用域**：``scope = METHOD:path``，即同一个 key 用在不同接口上互不影响，
  与 ``docs/02 §1.9`` 的"一个 key 绑定一次请求"一致。
* **状态机**：先写入 ``IN_PROGRESS`` 抢占，成功后写 ``DONE`` + 响应体；
  并发同 key 的第二请求直接得到 ``40903``（IDEMPOTENT_IN_PROGRESS），
  避免两次业务写入。
* **只缓存成功响应**：``code != 0`` 的失败结果不落库，客户端可修正后重试。
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from sqlalchemy import select
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.core.errors import ErrorCode
from app.infra.db import get_session_factory
from app.models.system import IdempotencyKey

HEADER = "Idempotency-Key"
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_TTL = dt.timedelta(hours=24)
_MAX_KEY_LEN = 128


def _error(code: int, message: str, trace_id: str, detail: Any = None) -> JSONResponse:
    data = {"detail": detail} if detail is not None else None
    body = {"code": code, "message": message, "data": data, "traceId": trace_id}
    return JSONResponse(body, status_code=code // 100)


def _tenant_of(request: Request) -> tuple[int, int] | None:
    """从 Bearer 令牌取 ``(tenant_id, user_id)``；解析失败返回 ``None``。"""

    from app.core.security import decode_token
    from app.core.errors import AppError

    raw = request.headers.get("authorization") or ""
    scheme, _, token = raw.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        claims = decode_token(token.strip(), expected_type="access")
    except AppError:
        return None
    tenant_id = int(claims.get("tid") or 0)
    user_id = int(claims.get("sub") or 0)
    if not tenant_id or not user_id:
        return None
    return tenant_id, user_id


async def _load(tenant_id: int, key: str, scope: str) -> IdempotencyKey | None:
    session = get_session_factory()()
    try:
        stmt = select(IdempotencyKey).where(
            IdempotencyKey.tenant_id == tenant_id,
            IdempotencyKey.key == key,
            IdempotencyKey.scope == scope,
        )
        row = (await session.execute(stmt.limit(1))).scalars().first()
        if row is not None:
            session.expunge(row)
        return row
    finally:
        await session.close()


async def _claim(tenant_id: int, key: str, scope: str, expire_at: dt.datetime) -> bool:
    """抢占幂等键；已存在（无论状态）返回 ``False``。"""

    session = get_session_factory()()
    try:
        exists = (await session.execute(
            select(IdempotencyKey.id).where(
                IdempotencyKey.tenant_id == tenant_id,
                IdempotencyKey.key == key,
                IdempotencyKey.scope == scope,
            ).limit(1)
        )).scalar()
        if exists is not None:
            return False
        session.add(IdempotencyKey(
            tenant_id=tenant_id, key=key, scope=scope,
            status="IN_PROGRESS", expire_at=expire_at,
        ))
        await session.commit()
        return True
    finally:
        await session.close()


async def _finish(tenant_id: int, key: str, scope: str, body: dict) -> None:
    session = get_session_factory()()
    try:
        stmt = select(IdempotencyKey).where(
            IdempotencyKey.tenant_id == tenant_id,
            IdempotencyKey.key == key,
            IdempotencyKey.scope == scope,
        )
        row = (await session.execute(stmt.limit(1))).scalars().first()
        if row is None:
            return
        row.status = "DONE"
        row.response = body
        row.expire_at = dt.datetime.now() + _TTL
        await session.commit()
    finally:
        await session.close()


async def _release(tenant_id: int, key: str, scope: str) -> None:
    """业务失败时释放键，允许客户端用同一个 key 重试。"""

    session = get_session_factory()()
    try:
        stmt = select(IdempotencyKey).where(
            IdempotencyKey.tenant_id == tenant_id,
            IdempotencyKey.key == key,
            IdempotencyKey.scope == scope,
        )
        row = (await session.execute(stmt.limit(1))).scalars().first()
        if row is not None and row.status == "IN_PROGRESS":
            await session.delete(row)
            await session.commit()
    finally:
        await session.close()


def _expired(row: IdempotencyKey) -> bool:
    return row.expire_at is not None and row.expire_at <= dt.datetime.now()


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """写接口幂等：命中未过期的已完成记录时直接回放首次响应。"""

    async def dispatch(self, request: Request, call_next):
        key = (request.headers.get(HEADER) or "").strip()
        if not key or request.method not in _WRITE_METHODS:
            return await call_next(request)
        trace_id = getattr(request.state, "trace_id", "")
        if len(key) > _MAX_KEY_LEN:
            return _error(ErrorCode.VALIDATION, "Idempotency-Key 过长",
                          trace_id, {"maxLength": _MAX_KEY_LEN})
        identity = _tenant_of(request)
        if identity is None:  # 未认证请求交给下游返回 401
            return await call_next(request)
        tenant_id, _user_id = identity
        scope = f"{request.method}:{request.url.path}"

        row = await _load(tenant_id, key, scope)
        if row is not None:
            if not _expired(row) and row.status == "DONE" and row.response:
                replay = dict(row.response)
                replay["traceId"] = trace_id or replay.get("traceId")
                return JSONResponse(
                    replay, status_code=int(replay.get("code", 0)) // 100
                )
            if not _expired(row) and row.status == "IN_PROGRESS":
                return _error(ErrorCode.IDEMPOTENT_IN_PROGRESS,
                              "相同幂等键的请求正在处理中", trace_id,
                              {"key": key, "scope": scope})
            await _release(tenant_id, key, scope)  # 过期记录清除后重新抢占

        if not await _claim(tenant_id, key, scope, dt.datetime.now() + _TTL):
            return _error(ErrorCode.IDEMPOTENT_IN_PROGRESS,
                          "相同幂等键的请求正在处理中", trace_id,
                          {"key": key, "scope": scope})

        response = await call_next(request)
        body_chunks = [chunk async for chunk in response.body_iterator]
        payload = b"".join(body_chunks)
        parsed: dict | None = None
        if response.headers.get("content-type", "").startswith("application/json"):
            try:
                parsed = json.loads(payload)
            except ValueError:
                parsed = None
        if isinstance(parsed, dict) and parsed.get("code") == 0:
            await _finish(tenant_id, key, scope, parsed)
        else:
            await _release(tenant_id, key, scope)

        from starlette.responses import Response

        return Response(content=payload, status_code=response.status_code,
                        headers=dict(response.headers),
                        media_type=response.media_type)


__all__ = ["IdempotencyMiddleware", "HEADER"]
