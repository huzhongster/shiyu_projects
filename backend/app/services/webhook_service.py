"""Webhook 订阅与投递（IF-21/IF-22）。

设计要点：

* **只写库不联网**：业务事务里调用 :meth:`WebhookService.emit` 只落
  ``webhook_delivery``（``status=PENDING``），HTTP 投递由后台任务
  :meth:`dispatch_pending` 完成，避免外部接口拖慢业务请求。
* **至少一次投递**：每条投递有唯一 ``event_id``，消费方按它去重。
* **指数退避**：``WEBHOOK_BACKOFF_SECONDS``（默认 60/300/900/1800/3600），
  超过 ``WEBHOOK_RETRY_MAX`` 次进死信 ``DEAD``，支持人工重放。
* **签名**：``X-Webhook-Signature = HMAC-SHA256(secret, f"{timestamp}.{body}")``。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import time
import uuid
from typing import Any, Mapping, Sequence

import httpx

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.secrets import decrypt_secret, encrypt_secret
from app.models.base import now
from app.repositories.open_platform_repo import (
    DELIVERY_DONE,
    WebhookDeliveryRepo,
    WebhookEndpointRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService

settings = get_settings()

#: 六类订阅事件（PRD IF-22 / §17.3）
EVENTS: dict[str, str] = {
    "order.confirmed": "销售订单确认",
    "workorder.completed": "生产工单完工",
    "inspection.failed": "质检不合格",
    "inventory.low": "库存低于安全库存",
    "delivery.delayed": "发货/交期延误",
    "complaint.created": "售后投诉受理",
}

#: 终态
STATUS_PENDING = "PENDING"
STATUS_SUCCESS = "SUCCESS"
STATUS_FAILED = "FAILED"
STATUS_DEAD = "DEAD"
STATUSES = (STATUS_PENDING, STATUS_SUCCESS, STATUS_FAILED, STATUS_DEAD)


def _backoff() -> list[int]:
    raw = str(settings.webhook_backoff_seconds or "")
    values = []
    for piece in raw.split(","):
        piece = piece.strip()
        if piece.isdigit():
            values.append(int(piece))
    return values or [60, 300, 900, 1800, 3600]


def sign(secret: str, timestamp: str, body: str) -> str:
    """IF-21 签名串：``f"{timestamp}.{body}"`` 的 HMAC-SHA256 十六进制。"""
    payload = f"{timestamp}.{body}".encode("utf-8")
    return hmac.new(str(secret or "").encode("utf-8"), payload, hashlib.sha256).hexdigest()


def _hint(secret: str) -> str:
    return f"****{secret[-4:]}" if len(secret) > 4 else "****"


def _dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


class WebhookService(BaseService):
    """端点管理 + 事件登记 + 投递执行。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.endpoints = WebhookEndpointRepo(session)
        self.deliveries = WebhookDeliveryRepo(session)

    # ------------------------------------------------------------------ 事件
    @staticmethod
    def meta() -> dict[str, Any]:
        return {
            "events": [{"code": code, "name": name} for code, name in EVENTS.items()],
            "signature": "HMAC-SHA256(secret, timestamp + '.' + body)",
            "headers": {
                "X-Webhook-Id": "事件唯一 ID（重复投递时不变，消费方据此去重）",
                "X-Webhook-Event": "事件类型",
                "X-Webhook-Timestamp": "Unix 秒",
                "X-Webhook-Signature": "HMAC-SHA256 十六进制",
            },
            "retry": {
                "max": int(settings.webhook_retry_max),
                "backoffSeconds": _backoff(),
                "timeoutSeconds": float(settings.webhook_timeout_s),
            },
            "enabled": bool(settings.webhook_enabled),
        }

    async def emit(self, event_type: str, *, entity: str | None = None,
                   entity_id: int | None = None, data: Mapping[str, Any] | None = None,
                   tenant_id: int | None = None) -> list[int]:
        """业务侧调用：为每个订阅该事件的启用端点登记一条待投递记录。"""
        if not settings.webhook_enabled:
            return []
        if event_type not in EVENTS:
            raise AppError(ErrorCode.ENUM_INVALID, f"未知的 Webhook 事件：{event_type}",
                           detail={"field": "event", "allowed": list(EVENTS)})
        rows = await self.endpoints.subscribed(event_type)
        if not rows:
            return []
        payload = {
            "event": event_type,
            "eventName": EVENTS[event_type],
            "occurredAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "tenantId": tenant_id or self.tenant_id,
            "entity": entity,
            "entityId": entity_id,
            "data": dict(data or {}),
        }
        created: list[int] = []
        for endpoint in rows:
            delivery = self.deliveries.new(
                tenant_id=tenant_id or self.tenant_id or 0,
                event_id=uuid.uuid4().hex,
                endpoint_id=endpoint.id,
                endpoint_url=endpoint.url,
                event_type=event_type,
                entity=entity,
                entity_id=entity_id,
                payload=payload,
                status=STATUS_PENDING,
                attempts=0,
                next_retry_at=dt.datetime.now(),
            )
            self.deliveries.add(delivery)
            created.append(delivery)
        await self.deliveries.flush()
        return [row.id for row in created]

    # ------------------------------------------------------------ 端点 CRUD
    async def endpoints_page(self, params: Mapping[str, Any]) -> dict[str, Any]:
        result = await self.endpoints.paginate(params)
        # 列表同样清洗签名密钥密文
        return page_payload(
            [self._endpoint(item) for item in result.items],
            result.total,
            result.page,
            result.page_size,
        )

    async def endpoint_detail(self, endpoint_id: int) -> dict[str, Any]:
        row = await self.endpoints.require(endpoint_id, message="Webhook 端点不存在")
        return self._endpoint(row)

    @staticmethod
    def _endpoint(row: Any) -> dict[str, Any]:
        data = serialize_row(row)
        data.pop("secretCipher", None)
        data.pop("secret_cipher", None)
        data["secretHint"] = row.secret_hint
        data["hasSecret"] = bool(row.secret_cipher)
        return data

    async def _payload(self, payload: Mapping[str, Any], *, creating: bool,
                       current: Any = None) -> dict[str, Any]:
        values: dict[str, Any] = {}
        code = str(payload.get("code") or "").strip()
        if code:
            values["code"] = code
        name = str(payload.get("name") or "").strip()
        if name:
            values["name"] = name
        url = payload.get("url")
        if url is not None:
            url = str(url).strip()
            if not url.startswith(("http://", "https://")):
                raise AppError(ErrorCode.VALIDATION, "回调地址必须以 http:// 或 https:// 开头",
                               detail={"field": "url"})
            values["url"] = url
        events = payload.get("events")
        if events is not None:
            picked = [str(item).strip() for item in events if str(item).strip()]
            unknown = [item for item in picked if item not in EVENTS]
            if unknown:
                raise AppError(ErrorCode.ENUM_INVALID, f"未知事件：{','.join(unknown)}",
                               detail={"field": "events", "allowed": list(EVENTS)})
            values["events"] = picked
        if "headers" in payload:
            values["headers"] = payload.get("headers") or None
        if "enabled" in payload:
            values["enabled"] = 1 if payload.get("enabled") in (True, 1, "1", "true") else 0
        if "note" in payload:
            values["note"] = payload.get("note")
        secret = payload.get("secret")
        if secret:
            secret = str(secret)
            if len(secret) < 16:
                raise AppError(ErrorCode.VALIDATION, "签名密钥至少 16 位",
                               detail={"field": "secret"})
            values["secret_cipher"] = encrypt_secret(secret)
            values["secret_hint"] = _hint(secret)
        if creating:
            if not code:
                raise AppError(ErrorCode.MISSING_PARAM, "请填写端点编码",
                               detail={"field": "code"})
            if not name:
                raise AppError(ErrorCode.MISSING_PARAM, "请填写端点名称",
                               detail={"field": "name"})
            if not values.get("url"):
                raise AppError(ErrorCode.MISSING_PARAM, "请填写回调地址",
                               detail={"field": "url"})
            if not values.get("secret_cipher"):
                raise AppError(ErrorCode.MISSING_PARAM, "请填写签名密钥",
                               detail={"field": "secret"})
        elif values.get("code") and current is not None and values["code"] != current.code:
            duplicated = await self.endpoints.find_one(code=values["code"])
            if duplicated is not None and duplicated.id != current.id:
                raise AppError(ErrorCode.CODE_DUPLICATED, "端点编码已存在",
                               detail={"field": "code"})
        return values

    async def create_endpoint(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        code = str(payload.get("code") or "").strip()
        if code and await self.endpoints.find_one(code=code):
            raise AppError(ErrorCode.CODE_DUPLICATED, "端点编码已存在",
                           detail={"field": "code"})
        values = await self._payload(payload, creating=True)
        row = self.endpoints.new(status="ACTIVE", fail_streak=0, **values)
        self.endpoints.add(row)
        await self.endpoints.flush()
        return self._endpoint(row)

    async def update_endpoint(self, endpoint_id: int,
                              payload: Mapping[str, Any]) -> dict[str, Any]:
        row = await self.endpoints.require(endpoint_id, message="Webhook 端点不存在")
        values = await self._payload(payload, creating=False, current=row)
        if values:
            self.endpoints.set_fields(row, values)
            await self.endpoints.flush()
        return self._endpoint(row)

    async def delete_endpoint(self, endpoint_id: int) -> None:
        row = await self.endpoints.require(endpoint_id, message="Webhook 端点不存在")
        await self.endpoints.soft_delete(row)
        await self.endpoints.flush()

    # ---------------------------------------------------------------- 投递
    async def deliveries_page(self, params: Mapping[str, Any]) -> dict[str, Any]:
        result = await self.deliveries.paginate(params)
        return page_payload(
            serialize_list(result.items), result.total, result.page, result.page_size
        )

    async def stats(self) -> dict[str, Any]:
        counts = await self.deliveries.status_counts()
        return {
            # 大写状态键与投递表枚举一致，便于前端直接索引
            **{status: int(counts.get(status, 0))
               for status in (STATUS_PENDING, STATUS_SUCCESS, STATUS_FAILED, STATUS_DEAD)},
            "pending": counts.get(STATUS_PENDING, 0),
            "success": counts.get(STATUS_SUCCESS, 0),
            "failed": counts.get(STATUS_FAILED, 0),
            "dead": counts.get(STATUS_DEAD, 0),
            "total": sum(counts.values()),
            "enabled": bool(settings.webhook_enabled),
            "events": [{"code": code, "name": name} for code, name in EVENTS.items()],
        }

    async def _deliver_one(self, delivery, endpoint, client: httpx.AsyncClient) -> bool:
        body = _dumps(delivery.payload or {})
        timestamp = str(int(time.time()))
        secret = decrypt_secret(endpoint.secret_cipher) if endpoint.secret_cipher else ""
        signature = sign(secret, timestamp, body)
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Webhook-Id": delivery.event_id,
            "X-Webhook-Event": delivery.event_type,
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": signature,
        }
        for key, value in (endpoint.headers or {}).items():
            headers[str(key)] = str(value)
        started = time.perf_counter()
        delivery.attempts = int(delivery.attempts or 0) + 1
        delivery.signature = signature
        try:
            response = await client.post(delivery.endpoint_url or endpoint.url,
                                        content=body.encode("utf-8"), headers=headers)
            delivery.last_status_code = response.status_code
            ok = 200 <= response.status_code < 300
            if not ok:
                delivery.last_error = f"HTTP {response.status_code}"[:500]
        except Exception as exc:  # 网络异常统一记录，不向上抛
            ok = False
            delivery.last_status_code = None
            delivery.last_error = f"{type(exc).__name__}: {exc}"[:500]
        delivery.duration_ms = int((time.perf_counter() - started) * 1000)
        stamp = dt.datetime.now()
        if ok:
            delivery.status = STATUS_SUCCESS
            delivery.delivered_at = stamp
            delivery.next_retry_at = None
            endpoint.fail_streak = 0
            endpoint.last_success_at = stamp
        else:
            endpoint.fail_streak = int(endpoint.fail_streak or 0) + 1
            endpoint.last_failure_at = stamp
            backoff = _backoff()
            if delivery.attempts >= int(settings.webhook_retry_max):
                delivery.status = STATUS_DEAD
                delivery.next_retry_at = None
            else:
                delay = backoff[min(delivery.attempts - 1, len(backoff) - 1)]
                delivery.status = STATUS_FAILED
                delivery.next_retry_at = stamp + dt.timedelta(seconds=delay)
        await self.deliveries.flush()
        return ok

    async def dispatch_pending(self, limit: int = 50,
                               delivery_ids: Sequence[int] | None = None) -> dict[str, Any]:
        """后台任务入口：投递所有到期的 PENDING/FAILED 记录。"""
        if not settings.webhook_enabled:
            return {"sent": 0, "success": 0, "failed": 0, "skipped": True}
        rows = await self.deliveries.pending(limit=limit, ids=delivery_ids)
        if not rows:
            return {"sent": 0, "success": 0, "failed": 0}
        endpoints = {row.id: row for row in await self.endpoints.enabled_rows()}
        success = failed = 0
        async with httpx.AsyncClient(timeout=float(settings.webhook_timeout_s)) as client:
            for delivery in rows:
                endpoint = endpoints.get(delivery.endpoint_id)
                if endpoint is None:
                    delivery.status = STATUS_DEAD
                    delivery.last_error = "端点已停用或删除"
                    delivery.next_retry_at = None
                    await self.deliveries.flush()
                    failed += 1
                    continue
                if await self._deliver_one(delivery, endpoint, client):
                    success += 1
                else:
                    failed += 1
        return {"sent": len(rows), "success": success, "failed": failed}

    async def resend(self, delivery_id: int) -> dict[str, Any]:
        """人工重放：复制原投递为新记录并立即投递一次。"""
        origin = await self.deliveries.require(delivery_id, message="投递记录不存在")
        row = self.deliveries.new(
            tenant_id=origin.tenant_id,
            event_id=uuid.uuid4().hex,
            endpoint_id=origin.endpoint_id,
            endpoint_url=origin.endpoint_url,
            event_type=origin.event_type,
            entity=origin.entity,
            entity_id=origin.entity_id,
            payload=origin.payload,
            status=STATUS_PENDING,
            attempts=0,
            next_retry_at=dt.datetime.now(),
            replay_of_id=origin.id,
        )
        self.deliveries.add(row)
        await self.deliveries.flush()
        if settings.webhook_enabled:
            await self.dispatch_pending(limit=1, delivery_ids=[row.id])
        return serialize_row(row)

    async def test_send(self, endpoint_id: int) -> dict[str, Any]:
        """测试发送：投递一条 ``ping`` 事件，返回成功/失败与状态码。"""
        endpoint = await self.endpoints.require(endpoint_id, message="Webhook 端点不存在")
        payload = {
            "event": "ping",
            "eventName": "连通性测试",
            "occurredAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "tenantId": self.tenant_id,
            "data": {"message": "这是一条来自黑湖小工单的测试消息"},
        }
        row = self.deliveries.new(
            tenant_id=self.tenant_id or 0,
            event_id=uuid.uuid4().hex,
            endpoint_id=endpoint.id,
            endpoint_url=endpoint.url,
            event_type="ping",
            payload=payload,
            status=STATUS_PENDING,
            attempts=0,
            next_retry_at=dt.datetime.now(),
        )
        self.deliveries.add(row)
        await self.deliveries.flush()
        if not settings.webhook_enabled:
            return {"ok": False, "message": "Webhook 已关闭", "deliveryId": row.id}
        async with httpx.AsyncClient(timeout=float(settings.webhook_timeout_s)) as client:
            ok = await self._deliver_one(row, endpoint, client)
        return {
            "ok": ok,
            "statusCode": row.last_status_code,
            "error": row.last_error,
            "durationMs": row.duration_ms,
            "deliveryId": row.id,
            "message": "发送成功" if ok else "发送失败，请检查回调地址与网络",
        }

    async def retry_dead(self, limit: int = 200) -> dict[str, Any]:
        """把死信重新排队（``DEAD`` → ``PENDING``，``attempts`` 归零）。"""
        rows = await self.deliveries.dead(limit=limit)
        for row in rows:
            row.status = STATUS_PENDING
            row.attempts = 0
            row.next_retry_at = dt.datetime.now()
        await self.deliveries.flush()
        return {"requeued": len(rows)}


__all__ = ["EVENTS", "STATUSES", "WebhookService", "sign"]
