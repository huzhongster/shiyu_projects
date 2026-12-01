"""开放平台（IF-09~IF-22）：应用密钥、HMAC 防重放、幂等、Webhook 订阅与投递。

鉴权双模式：

1. ``POST /open/v1/auth/token``：``appKey + appSecret`` 换 2 小时有效的 JWT；
2. 头签名：``X-Api-Key`` + ``X-Timestamp`` + ``X-Nonce`` + ``X-Signature``，
   签名串 = ``METHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nsha256(body)``，HMAC-SHA256。

Webhook 按 IF-22「至少一次投递」实现：每条投递有唯一 ``event_id``，
消费方按它去重；失败按指数退避重试，超过上限进死信（``status=DEAD``），
支持人工重放。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import JSON, BigInteger, Date, DateTime, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, TimestampMixin


class OpenApp(AuditModel):
    """第三方应用（appKey / appSecret）。"""

    __tablename__ = "open_app"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    app_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    app_name: Mapped[str] = mapped_column(String(128), nullable=False)
    app_secret_cipher: Mapped[str | None] = mapped_column(Text)
    #: 密钥后 4 位，用于列表提示
    secret_hint: Mapped[str | None] = mapped_column(String(16))
    #: 轮换计数：旧 token 因 ``secretVersion`` 不匹配而失效
    secret_version: Mapped[int] = mapped_column(Integer, default=1)
    #: 授权范围，逗号分隔（``product:read,order:write,...``），``*`` 为全部
    scopes: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE", index=True)
    rate_limit_per_hour: Mapped[int] = mapped_column(Integer, default=1000)
    #: IP 白名单，逗号分隔；空表示不限制
    ip_whitelist: Mapped[str | None] = mapped_column(String(500))
    contact: Mapped[str | None] = mapped_column(String(128))
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    call_count: Mapped[int] = mapped_column(BigInteger, default=0)
    note: Mapped[str | None] = mapped_column(Text)


class OpenNonce(Base, TimestampMixin):
    """HMAC 请求随机串（防重放，过期可清理）。"""

    __tablename__ = "open_nonce"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    app_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    nonce: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)


class OpenIdempotency(Base, TimestampMixin):
    """写接口幂等：``externalId`` 命中时直接返回首次响应。"""

    __tablename__ = "open_idempotency"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    app_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    external_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    method: Mapped[str | None] = mapped_column(String(8))
    path: Mapped[str | None] = mapped_column(String(255))
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    response: Mapped[dict | None] = mapped_column(JSON)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)


class WebhookEndpoint(AuditModel):
    """Webhook 订阅端点。"""

    __tablename__ = "webhook_endpoint"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    secret_cipher: Mapped[str | None] = mapped_column(Text)
    secret_hint: Mapped[str | None] = mapped_column(String(16))
    #: 订阅的事件类型数组；空表示全部
    events: Mapped[list | None] = mapped_column(JSON)
    #: 额外请求头 ``{"X-Token": "..."}``
    headers: Mapped[dict | None] = mapped_column(JSON)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1, index=True)
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    #: 连续失败次数（达到阈值自动停用）
    fail_streak: Mapped[int] = mapped_column(Integer, default=0)
    last_success_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    last_failure_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class WebhookDelivery(Base, TimestampMixin):
    """Webhook 投递记录（至少一次投递 + 重试 + 死信）。"""

    __tablename__ = "webhook_delivery"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    #: 事件唯一 ID（消费方按此去重，IF-22）
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    endpoint_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    endpoint_url: Mapped[str | None] = mapped_column(String(500))
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict | None] = mapped_column(JSON)
    #: PENDING / SUCCESS / FAILED / DEAD
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[dt.datetime | None] = mapped_column(DateTime, index=True)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String(500))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    signature: Mapped[str | None] = mapped_column(String(128))
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 重放来源（人工重放时记录原投递 id）
    replay_of_id: Mapped[int | None] = mapped_column(BigInteger)


class OpenApiCallStat(Base, TimestampMixin):
    """开放接口调用日汇总（列表页趋势用；明细仍在 ``api_log``）。"""

    __tablename__ = "open_api_call_stat"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    app_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    stat_date: Mapped[dt.date] = mapped_column(Date, index=True)
    path: Mapped[str | None] = mapped_column(String(255))
    total: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    avg_ms: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"))


__all__ = [
    "OpenApp",
    "OpenNonce",
    "OpenIdempotency",
    "WebhookEndpoint",
    "WebhookDelivery",
    "OpenApiCallStat",
]
