"""开放平台（IF-09~IF-22）：应用、鉴权、限流、幂等与调用审计。

两种鉴权模式（见 :meth:`OpenPlatformService.authenticate`）：

1. **Bearer Token**：``POST /open/v1/auth/token``（``appKey`` + ``appSecret``）
   换 2 小时有效、``scope=OPEN`` 的 JWT，claim 里带 ``app``（应用 id）与
   ``av``（密钥版本，轮换后旧 token 自动失效）。
2. **HMAC 头签名**：``X-Api-Key`` / ``X-Timestamp`` / ``X-Nonce`` /
   ``X-Signature``，签名串见 :func:`signature_base`，时间窗默认 300 秒，
   ``nonce`` 落库防重放。

限流：按 ``api_log`` 统计最近 1 小时调用次数，超限返回 ``42901`` 并带
``Retry-After``（PRD IF-09）。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets
from typing import Any, Mapping

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.security import create_token, decode_token
from app.models.open_platform import OpenApp
from app.repositories.open_platform_repo import (
    OpenAppRepo,
    OpenIdempotencyRepo,
    OpenNonceRepo,
)
from app.repositories.platform_repo import ApiLogRepo
from app.schemas.serializer import page_payload, serialize_row
from app.services.base import BaseService
from app.services.webhook_service import EVENTS

settings = get_settings()

#: 可授权范围（PRD IF-09~IF-20 按业务域切分；``*`` 表示全部）
SCOPES: dict[str, str] = {
    "*": "全部权限",
    "product:read": "产品与 BOM 读取",
    "inventory:read": "库存与批次查询",
    "order:read": "销售订单读取",
    "order:write": "销售订单写入",
    "purchase:write": "采购订单写入",
    "workorder:read": "生产工单读取",
    "workorder:write": "生产工单写入",
    "report:write": "生产报工写入",
    "quality:write": "质检结果写入",
    "trace:read": "批次追溯查询",
    "finance:read": "应收应付查询",
    "webhook:write": "Webhook 订阅",
}

#: 应用状态
APP_STATUSES = ("ACTIVE", "DISABLED")

_HOUR = dt.timedelta(hours=1)


def signature_base(method: str, path: str, timestamp: str, nonce: str, body: bytes) -> str:
    """IF-09 签名串：``METHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nsha256(body)``。"""
    digest = hashlib.sha256(body or b"").hexdigest()
    return "\n".join([method.upper(), path, timestamp, nonce, digest])


def sign_request(secret: str, method: str, path: str, timestamp: str,
                 nonce: str, body: bytes = b"") -> str:
    base = signature_base(method, path, timestamp, nonce, body)
    return hmac.new(str(secret).encode("utf-8"), base.encode("utf-8"),
                    hashlib.sha256).hexdigest()


def _hint(secret: str) -> str:
    return f"****{secret[-4:]}" if len(secret) > 4 else "****"


class OpenPlatformService(BaseService):
    """开放平台应用管理与请求鉴权。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.apps = OpenAppRepo(session)
        self.nonces = OpenNonceRepo(session)
        self.idems = OpenIdempotencyRepo(session)
        self.logs = ApiLogRepo(session)

    # ------------------------------------------------------------------ 元数据
    @staticmethod
    def meta() -> dict[str, Any]:
        return {
            "enabled": bool(settings.open_api_enabled),
            "scopes": [{"code": code, "name": name} for code, name in SCOPES.items()],
            "events": [{"code": code, "name": name} for code, name in EVENTS.items()],
            "tokenTtlSeconds": int(settings.open_api_token_hours) * 3600,
            "clockSkewSeconds": int(settings.open_api_clock_skew_seconds),
            "defaultRateLimitPerHour": int(settings.open_api_rate_per_hour),
            "signature": "HMAC-SHA256(secret, METHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nsha256(body))",
            "headers": {
                "X-Api-Key": "应用 appKey",
                "X-Timestamp": "Unix 秒，与服务器时间差不超过 clockSkewSeconds",
                "X-Nonce": "随机串，同应用内 10 分钟内不可重复",
                "X-Signature": "十六进制小写 HMAC-SHA256",
            },
        }

    # ------------------------------------------------------------------ 鉴权
    @staticmethod
    def scopes_of(app: OpenApp) -> list[str]:
        raw = str(app.scopes or "").strip()
        if not raw:
            return []
        values = [piece.strip() for piece in raw.replace(";", ",").split(",")]
        values = [piece for piece in values if piece]
        if "*" in values:
            return ["*"]
        return values

    async def _ip_allowed(self, app: OpenApp, ip: str | None) -> bool:
        raw = str(app.ip_whitelist or "").strip()
        if not raw:
            return True
        allowed = [piece.strip() for piece in raw.replace(";", ",").split(",") if piece.strip()]
        return str(ip or "") in allowed

    async def _rate_limit(self, app: OpenApp) -> None:
        limit = int(app.rate_limit_per_hour or settings.open_api_rate_per_hour or 0)
        if limit <= 0:
            return
        since = dt.datetime.now() - _HOUR
        used = await self.logs.count_since(app.id, since)
        if used >= limit:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                f"调用频率超限（{limit} 次/小时），请稍后重试",
                detail={"limit": limit, "used": used, "windowSeconds": 3600},
                headers={"Retry-After": "60"},
            )

    async def _ensure_active(self, app: OpenApp | None, label: str = "应用") -> OpenApp:
        if app is None:
            raise AppError(ErrorCode.UNAUTHENTICATED, f"{label}不存在或已被删除")
        if str(app.status or "").upper() != "ACTIVE":
            raise AppError(ErrorCode.FORBIDDEN_PERMISSION, "应用已停用，请联系管理员")
        return app

    async def _auth_token(self, token: str, request) -> OpenApp:
        claims = decode_token(token)
        if str(claims.get("scope") or "") != "OPEN":
            raise AppError(ErrorCode.TOKEN_INVALID, "令牌不是开放平台令牌")
        app_id = claims.get("app")
        if not app_id:
            raise AppError(ErrorCode.TOKEN_INVALID, "令牌缺少应用标识")
        app = await self.apps.get_any(int(app_id))
        app = await self._ensure_active(app)
        if int(claims.get("av") or 0) != int(app.secret_version or 1):
            raise AppError(ErrorCode.TOKEN_INVALID, "应用密钥已轮换，请重新获取令牌")
        if not await self._ip_allowed(app, getattr(request.client, "host", None) or request.headers.get("x-forwarded-for")):
            raise AppError(ErrorCode.IP_BLOCKED, "来源 IP 不在白名单内")
        return app

    async def _auth_hmac(self, request) -> OpenApp:
        headers = request.headers
        app_key = (headers.get("x-api-key") or "").strip()
        timestamp = (headers.get("x-timestamp") or "").strip()
        nonce = (headers.get("x-nonce") or "").strip()
        signature = (headers.get("x-signature") or "").strip()
        if not (app_key and timestamp and nonce and signature):
            raise AppError(
                ErrorCode.UNAUTHENTICATED,
                "缺少鉴权信息：请使用 Bearer 令牌或 X-Api-Key/X-Timestamp/X-Nonce/X-Signature",
            )
        app = await self.apps.by_key(app_key)
        app = await self._ensure_active(app)

        skew = max(int(settings.open_api_clock_skew_seconds), 0)
        try:
            stamp = int(timestamp)
        except ValueError as exc:
            raise AppError(ErrorCode.UNAUTHENTICATED, "X-Timestamp 必须是 Unix 秒") from exc
        drift = abs(int(dt.datetime.now().timestamp()) - stamp)
        if skew and drift > skew:
            raise AppError(ErrorCode.UNAUTHENTICATED, "请求时间与服务器相差过大，请校准时钟",
                           detail={"clockSkewSeconds": skew})

        body = await request.body()
        secret = self._secret_of(app)
        path = request.url.path
        query = request.url.query
        candidates = [path]
        if query:
            candidates.append(f"{path}?{query}")
        matched = any(
            hmac.compare_digest(sign_request(secret, request.method, item, timestamp, nonce, body),
                                signature)
            for item in candidates
        )
        if not matched:
            raise AppError(ErrorCode.UNAUTHENTICATED, "签名校验失败",
                           detail={"signatureBase": "METHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nsha256(body)"})

        if await self.nonces.seen(app.id, nonce):
            raise AppError(ErrorCode.UNAUTHENTICATED, "随机串已被使用（疑似重放请求）",
                           detail={"nonce": nonce})
        self.nonces.add(self.nonces.new(
            tenant_id=app.tenant_id,
            app_id=app.id,
            nonce=nonce,
            expires_at=dt.datetime.now() + dt.timedelta(seconds=max(skew, 60) * 2),
        ))
        await self.nonces.flush()

        ip = getattr(request.client, "host", None) or request.headers.get("x-forwarded-for")
        if not await self._ip_allowed(app, ip):
            raise AppError(ErrorCode.IP_BLOCKED, "来源 IP 不在白名单内")
        return app

    @staticmethod
    def _secret_of(app: OpenApp) -> str:
        from app.core.secrets import decrypt_secret

        return (decrypt_secret(app.app_secret_cipher)
                if app.app_secret_cipher else "")

    async def authenticate(self, request) -> OpenApp:
        """鉴权入口：返回应用行，失败抛 :class:`AppError`。"""
        if not settings.open_api_enabled:
            raise AppError(ErrorCode.FEATURE_DISABLED, "开放平台未启用")
        authorization = (request.headers.get("authorization") or "").strip()
        if authorization.lower().startswith("bearer "):
            app = await self._auth_token(authorization[7:].strip(), request)
        else:
            app = await self._auth_hmac(request)
        await self._rate_limit(app)
        return app

    # ------------------------------------------------------------------ 审计
    async def audit(self, request, app: OpenApp) -> Any:
        """记录一次开放接口调用（先落行，结束时回填状态与耗时）。"""
        request.state.open_started = dt.datetime.now()
        ip = getattr(request.client, "host", None) or request.headers.get("x-forwarded-for")
        row = self.logs.new(
            tenant_id=app.tenant_id,
            method=request.method.upper(),
            path=request.url.path,
            status_code=200,
            cost_ms=0,
            ip=ip,
            trace_id=getattr(request.state, "trace_id", None),
            app_id=app.id,
        )
        self.logs.add(row)
        app.call_count = int(app.call_count or 0) + 1
        app.last_used_at = dt.datetime.now()
        await self.logs.flush()
        await self._bump_stat(app, request.url.path, success=True)
        return row

    async def finish_audit(self, row: Any, request, *, error_code: int | None = None) -> None:
        """回填调用结果；``error_code`` 为空表示成功。"""
        if row is None:
            return
        started = getattr(request.state, "open_started", None)
        row.cost_ms = int((dt.datetime.now() - started).total_seconds() * 1000) if started else 0
        row.status_code = 200 if not error_code else (int(error_code) // 100 or 200)
        row.error_code = int(error_code) if error_code else None
        if error_code:
            await self._bump_stat(None, request.url.path, app_id=row.app_id, success=False)
        await self.logs.flush()

    async def _bump_stat(self, app: OpenApp | None, path: str, *,
                         app_id: int | None = None, success: bool = True) -> None:
        from app.models.open_platform import OpenApiCallStat
        from app.repositories.open_platform_repo import OpenApiCallStatRepo

        repo = OpenApiCallStatRepo(self.session)
        today = dt.date.today()
        target_id = app.id if app is not None else app_id
        row = await repo.find_one(app_id=target_id, stat_date=today, path=path)
        if row is None:
            row = repo.new(
                tenant_id=self.tenant_id or (app.tenant_id if app is not None else 0),
                app_id=target_id,
                stat_date=today,
                path=path,
                total=0,
                success=0,
                failed=0,
                avg_ms=0,
            )
            repo.add(row)
        row.total = int(row.total or 0) + 1
        if success:
            row.success = int(row.success or 0) + 1
        else:
            row.failed = int(row.failed or 0) + 1
        await repo.flush()

    # -------------------------------------------------------------- 令牌签发
    async def issue_token(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        app_key = str(payload.get("appKey") or payload.get("app_key") or "").strip()
        app_secret = str(payload.get("appSecret") or payload.get("app_secret") or "").strip()
        if not app_key or not app_secret:
            raise AppError(ErrorCode.MISSING_PARAM, "请同时提供 appKey 与 appSecret",
                           detail={"fields": ["appKey", "appSecret"]})
        app = await self._ensure_active(await self.apps.by_key(app_key))
        secret = self._secret_of(app)
        if not secret or not hmac.compare_digest(secret, app_secret):
            raise AppError(ErrorCode.UNAUTHENTICATED, "appKey 或 appSecret 不正确")
        if not await self._ip_allowed(app, str(payload.get("ip") or "")):
            raise AppError(ErrorCode.IP_BLOCKED, "来源 IP 不在白名单内")

        ttl = int(settings.open_api_token_hours) * 3600
        token, _jti, expires_in = create_token(
            user_id=0,
            tenant_id=app.tenant_id,
            role_ids=[],
            scope="OPEN",
            ttl_seconds=ttl,
            extra={"app": app.id, "av": int(app.secret_version or 1), "key": app.app_key},
        )
        app.last_used_at = dt.datetime.now()
        await self.apps.flush()
        return {
            "accessToken": token,
            "tokenType": "Bearer",
            "expiresIn": expires_in,
            "appKey": app.app_key,
            "appName": app.app_name,
            "scopes": self.scopes_of(app),
            "events": list(EVENTS),
        }

    # ------------------------------------------------------------ 应用管理
    @staticmethod
    def _app(app: OpenApp) -> dict[str, Any]:
        data = serialize_row(app)
        for key in ("secretCipher", "app_secret_cipher"):
            data.pop(key, None)
        data["secretHint"] = app.secret_hint
        data["hasSecret"] = bool(app.app_secret_cipher)
        data["scopeList"] = OpenPlatformService.scopes_of(app)
        return data

    async def apps_page(self, params: Mapping[str, Any]) -> dict[str, Any]:
        result = await self.apps.paginate(params)
        # 列表也要走 _app()，否则 secretCipher 密文会被带回前端
        return page_payload(
            [self._app(item) for item in result.items],
            result.total,
            result.page,
            result.page_size,
        )

    async def app_detail(self, app_id: int) -> dict[str, Any]:
        row = await self.apps.require(app_id, message="开放应用不存在")
        return self._app(row)

    @staticmethod
    def _clean_scopes(raw: Any) -> str:
        if raw in (None, ""):
            return ""
        if isinstance(raw, str):
            values = [piece.strip() for piece in raw.replace(";", ",").split(",")]
        else:
            values = [str(piece).strip() for piece in raw]
        values = [piece for piece in values if piece]
        unknown = [piece for piece in values if piece not in SCOPES]
        if unknown:
            raise AppError(ErrorCode.ENUM_INVALID, f"未知授权范围：{','.join(unknown)}",
                           detail={"field": "scopes", "allowed": list(SCOPES)})
        return ",".join(dict.fromkeys(values))

    async def create_app(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        name = str(payload.get("appName") or payload.get("name") or "").strip()
        if not name:
            raise AppError(ErrorCode.MISSING_PARAM, "请填写应用名称", detail={"field": "appName"})
        app_key = str(payload.get("appKey") or "").strip()
        if not app_key:
            app_key = "AK" + secrets.token_hex(8).upper()
        if await self.apps.find_one(app_key=app_key):
            raise AppError(ErrorCode.CODE_DUPLICATED, "appKey 已存在", detail={"field": "appKey"})
        secret = secrets.token_urlsafe(24)
        rate = payload.get("rateLimitPerHour")
        row = self.apps.new(
            app_key=app_key,
            app_name=name,
            app_secret_cipher=self._encrypt(secret),
            secret_hint=_hint(secret),
            secret_version=1,
            scopes=self._clean_scopes(payload.get("scopes")),
            status=str(payload.get("status") or "ACTIVE").upper(),
            rate_limit_per_hour=int(rate if rate not in (None, "") else settings.open_api_rate_per_hour),
            ip_whitelist=str(payload.get("ipWhitelist") or "").strip() or None,
            contact=payload.get("contact"),
            note=payload.get("note"),
            call_count=0,
        )
        if row.status not in APP_STATUSES:
            raise AppError(ErrorCode.ENUM_INVALID, "应用状态非法",
                           detail={"field": "status", "allowed": list(APP_STATUSES)})
        self.apps.add(row)
        await self.apps.flush()
        data = self._app(row)
        #: 明文密钥只在创建/轮换时返回一次
        data["appSecret"] = secret
        return data

    @staticmethod
    def _encrypt(secret: str) -> str:
        from app.core.secrets import encrypt_secret

        return encrypt_secret(secret)

    async def update_app(self, app_id: int, payload: Mapping[str, Any]) -> dict[str, Any]:
        row = await self.apps.require(app_id, message="开放应用不存在")
        values: dict[str, Any] = {}
        name = payload.get("appName") or payload.get("name")
        if name is not None:
            text = str(name).strip()
            if not text:
                raise AppError(ErrorCode.MISSING_PARAM, "应用名称不能为空", detail={"field": "appName"})
            values["app_name"] = text
        if "scopes" in payload:
            values["scopes"] = self._clean_scopes(payload.get("scopes"))
        if "status" in payload:
            status = str(payload.get("status") or "").upper()
            if status not in APP_STATUSES:
                raise AppError(ErrorCode.ENUM_INVALID, "应用状态非法",
                               detail={"field": "status", "allowed": list(APP_STATUSES)})
            values["status"] = status
        if "rateLimitPerHour" in payload:
            values["rate_limit_per_hour"] = int(payload.get("rateLimitPerHour") or 0)
        if "ipWhitelist" in payload:
            values["ip_whitelist"] = str(payload.get("ipWhitelist") or "").strip() or None
        if "contact" in payload:
            values["contact"] = payload.get("contact")
        if "note" in payload:
            values["note"] = payload.get("note")
        if values:
            self.apps.set_fields(row, values)
        rotate = payload.get("rotateSecret") in (True, 1, "1", "true")
        secret = None
        if rotate:
            secret = await self.rotate_secret(app_id, commit=False)
        await self.apps.flush()
        data = self._app(row)
        if secret:
            data["appSecret"] = secret
        return data

    async def rotate_secret(self, app_id: int, *, commit: bool = True) -> dict[str, Any]:
        """轮换密钥：``secret_version`` 自增，旧 token 立即失效。"""
        row = await self.apps.require(app_id, message="开放应用不存在")
        secret = secrets.token_urlsafe(24)
        self.apps.set_fields(row, {
            "app_secret_cipher": self._encrypt(secret),
            "secret_hint": _hint(secret),
            "secret_version": int(row.secret_version or 1) + 1,
        })
        await self.apps.flush()
        if commit:
            data = self._app(row)
            data["appSecret"] = secret
            return data
        return secret

    async def delete_app(self, app_id: int) -> None:
        row = await self.apps.require(app_id, message="开放应用不存在")
        await self.apps.soft_delete(row)
        await self.apps.flush()

    # ------------------------------------------------------------------ 幂等
    async def cached_response(self, external_id: str | None, app_id: int | None) -> dict | None:
        """``externalId`` 命中时返回首次响应（IF-16 幂等写入）。"""
        key = str(external_id or "").strip()
        if not key:
            return None
        row = await self.idems.find(key, app_id=app_id)
        if row is None:
            return None
        row.hit_count = int(row.hit_count or 0) + 1
        await self.idems.flush()
        return {
            "idempotent": True,
            "externalId": row.external_id,
            "hitCount": row.hit_count,
            "data": row.response or {},
        }

    async def remember_response(self, external_id: str | None, app_id: int | None, *,
                                method: str, path: str, status_code: int = 200,
                                response: Mapping[str, Any] | None = None) -> None:
        key = str(external_id or "").strip()
        if not key:
            return
        row = self.idems.new(
            tenant_id=self.tenant_id or 0,
            app_id=app_id,
            external_id=key,
            method=method.upper(),
            path=path,
            status_code=int(status_code),
            response=dict(response or {}),
            hit_count=0,
        )
        self.idems.add(row)
        await self.idems.flush()

    @staticmethod
    def require_external_id(payload: Mapping[str, Any], method: str = "POST") -> str:
        """写接口必须带 ``externalId``（PRD IF-16）。"""
        value = str(payload.get("externalId") or payload.get("external_id") or "").strip()
        if not value:
            raise AppError(ErrorCode.MISSING_PARAM,
                           "写接口必须提供 externalId 用于幂等去重",
                           detail={"field": "externalId", "method": method})
        return value


__all__ = [
    "APP_STATUSES",
    "OpenPlatformService",
    "SCOPES",
    "sign_request",
    "signature_base",
]
