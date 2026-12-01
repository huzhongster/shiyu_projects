"""在线续费（SaaS 套餐 / 订单 / 支付回调）。

与 ``expiry_service`` 的分工：

- ``expiry_service`` 负责「日期怎么算、怎么写」；
- 本模块负责「钱怎么收、订单怎么流转、回调怎么保证幂等」。

三条硬约束（对应 ``docs/17``）：

1. **金额只走整数分**：``amount_cents`` 全链路为 ``int``，展示层的元由前端换算。
2. **回调幂等**：``saas_payment(tenant_id, channel, channel_trade_no)`` 唯一索引 +
   ``PENDING`` 状态机双重保护，重复回调只会返回 ``alreadyPaid``，不会重复顺延。
3. **渠道可插拔**：MOCK 渠道打通全流程用于演示与联调；微信/支付宝适配器未配置时
   抛 ``40203 PAY_CHANNEL_UNSUPPORTED``，绝不静默降级成「假装付成功」。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import uuid
from typing import Any, Mapping

from sqlalchemy import select

from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.billing import AccountExpiryNotice, SaaSOrder, SaaSPayment, SaaSPlan
from app.models.system import Notification
from app.repositories.billing_repo import (
    AccountExpiryNoticeRepo,
    SaaSOrderRepo,
    SaaSPaymentRepo,
    SaaSPlanRepo,
)
from app.repositories.system_repo import UserRepo
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services.base import BaseService, get
from app.services.crud import CrudService
from app.services.expiry_service import (
    account_state,
    days_left,
    extend_expire,
    now,
)
from app.services.numbering import NumberService
from app.services.state_machines import transit

MACHINE = "saas_order"

#: 支付渠道
CHANNEL_MOCK = "MOCK"
CHANNEL_WECHAT = "WECHAT"
CHANNEL_ALIPAY = "ALIPAY"
CHANNEL_OFFLINE = "OFFLINE"


# ---------------------------------------------------------------- 套餐
class PlanService(CrudService):
    """套餐字典维护（管理员）。"""

    repo_class = SaaSPlanRepo
    entity = "套餐"
    unique_fields = ("code",)
    writable_fields = (
        "code",
        "name",
        "durationDays",
        "priceCents",
        "originalPriceCents",
        "seatLimit",
        "deviceScope",
        "features",
        "description",
        "status",
        "sortNo",
        "isRecommended",
    )

    async def on_sale(self) -> list[dict]:
        """用户端可见的套餐列表（含「当前账号续费后可到」的提示）。"""
        rows = await self.repo.on_sale()
        return [self._serialize(row) for row in rows]

    async def quote(self, plan: SaaSPlan, current: dt.datetime | None) -> dict:
        """给定账号当前有效期，算出购买该套餐后的到期日。"""
        target = extend_expire(current, int(plan.duration_days or 0))
        return {
            "planId": plan.id,
            "planCode": plan.code,
            "planName": plan.name,
            "durationDays": plan.duration_days,
            "amountCents": plan.price_cents,
            "expireAtBefore": current.strftime("%Y-%m-%d") if current else None,
            "expireAtAfter": target.strftime("%Y-%m-%d"),
        }


# ---------------------------------------------------------------- 支付渠道
def sign_callback(secret: str, order_no: str, trade_no: str, amount_cents: int) -> str:
    """回调签名：``HMAC-SHA256(secret, orderNo|tradeNo|amountCents)``。"""
    base = f"{order_no}|{trade_no}|{int(amount_cents)}"
    return hmac.new(str(secret).encode("utf-8"), base.encode("utf-8"), hashlib.sha256).hexdigest()


class PaymentGateway:
    """支付渠道适配器基类。新增渠道只需实现 ``create`` / ``verify`` 并注册。"""

    code = CHANNEL_MOCK
    #: 是否支持「演示环境一键支付成功」
    supports_mock_pay = False

    def __init__(self, settings=None) -> None:
        self.settings = settings or get_settings()

    @property
    def secret(self) -> str:
        return str(self.settings.billing_mock_secret or "")

    def create(self, order: SaaSOrder) -> dict:
        raise NotImplementedError

    def verify(self, payload: Mapping[str, Any]) -> bool:
        raise NotImplementedError

    def trade_no_of(self, payload: Mapping[str, Any]) -> str:
        return str(payload.get("tradeNo") or "")


class MockGateway(PaymentGateway):
    """本地模拟网关：签名自校验，用于演示、联调与自动化测试。"""

    code = CHANNEL_MOCK
    supports_mock_pay = True

    def create(self, order: SaaSOrder) -> dict:
        trade_no = f"MOCK{order.order_no}"
        return {
            "channel": self.code,
            "orderNo": order.order_no,
            "tradeNo": trade_no,
            "amountCents": order.amount_cents,
            "payUrl": f"mock://pay/{order.order_no}",
            "sign": sign_callback(self.secret, order.order_no, trade_no, order.amount_cents),
            "mock": True,
            "expiresAt": order.close_at.strftime("%Y-%m-%d %H:%M:%S") if order.close_at else None,
        }

    def verify(self, payload: Mapping[str, Any]) -> bool:
        expected = sign_callback(
            self.secret,
            str(payload.get("orderNo") or ""),
            str(payload.get("tradeNo") or ""),
            int(payload.get("amountCents") or 0),
        )
        return hmac.compare_digest(expected, str(payload.get("sign") or ""))


class UnsupportedGateway(PaymentGateway):
    """未开通的渠道：显式失败，避免「静默成功」的资损风险。"""

    def __init__(self, code: str, settings=None) -> None:
        super().__init__(settings)
        self.code = code

    def create(self, order: SaaSOrder) -> dict:
        raise AppError(
            ErrorCode.PAY_CHANNEL_UNSUPPORTED,
            f"支付渠道 {self.code} 暂未开通，请使用其他方式续费或联系管理员",
            detail={"channel": self.code},
        )

    def verify(self, payload: Mapping[str, Any]) -> bool:
        return False


_GATEWAYS: dict[str, type[PaymentGateway]] = {
    CHANNEL_MOCK: MockGateway,
    CHANNEL_WECHAT: UnsupportedGateway,
    CHANNEL_ALIPAY: UnsupportedGateway,
}


def gateway_of(channel: str | None) -> PaymentGateway:
    code = str(channel or get_settings().billing_pay_channel or CHANNEL_MOCK).upper()
    cls = _GATEWAYS.get(code)
    if cls is None:
        raise AppError(
            ErrorCode.PAY_CHANNEL_UNSUPPORTED,
            f"不支持的支付渠道：{code}",
            detail={"channel": code, "supported": sorted(_GATEWAYS)},
        )
    if cls is UnsupportedGateway:
        return UnsupportedGateway(code)
    return cls()


# ---------------------------------------------------------------- 订单
class OrderService(BaseService):
    """续费订单：预览 → 下单 → 支付 → 回调入账 → 顺延 / 取消 / 退款。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.repo = SaaSOrderRepo(session)
        self.plans = SaaSPlanRepo(session)
        self.payments = SaaSPaymentRepo(session)
        self.users = UserRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------ 序列化
    def _serialize(self, order: SaaSOrder) -> dict:
        data = serialize_row(order)
        data["amountYuan"] = round(int(order.amount_cents or 0) / 100, 2)
        data["payable"] = order.status == "PENDING"
        return data

    # ------------------------------------------------------------ 查询
    async def list_page(self, params: Mapping[str, Any], *, mine: bool = False) -> dict:
        if mine:
            params = {**params, "userId": self.user_id}
        result = await self.repo.paginate(params)
        return page_payload(
            serialize_list(result.items), result.total, result.page, result.page_size
        )

    async def detail(self, order_no: str) -> dict:
        order = await self.repo.by_no(order_no)
        if order is None:
            raise AppError(ErrorCode.NOT_FOUND, "订单不存在", detail={"orderNo": order_no})
        data = self._serialize(order)
        data["payments"] = [serialize_row(row) for row in await self.payments.list_by_order(order_no)]
        return data

    async def _unique_order_no(self) -> str:
        """订单号必须**全局唯一**。

        单号规则的流水号按租户独立计数，两个租户都会生成 ``PA202601010001``；
        而支付回调没有登录态，只能靠单号跨租户定位订单（见
        :meth:`handle_callback`），撞号会让回调落到别人家的订单上。因此下单时
        做一次全局占用检查，冲突就继续取下一个流水号。
        """
        number = ""
        for _ in range(50):
            number = await self.numbering.generate("saas_order")
            taken = (await self.session.execute(
                select(SaaSOrder.id).where(SaaSOrder.order_no == number).limit(1)
            )).first()
            if taken is None:
                return number
        return f"{number}-{uuid.uuid4().hex[:6].upper()}"

    async def options(self) -> dict:
        rows = await self.plans.on_sale()
        return {
            "items": [
                {
                    "id": row.id,
                    "label": row.name,
                    "code": row.code,
                    "priceCents": row.price_cents,
                    "durationDays": row.duration_days,
                    "recommended": bool(row.is_recommended),
                }
                for row in rows
            ]
        }

    # ------------------------------------------------------------ 预览 / 下单
    async def _plan(self, plan_id: Any) -> SaaSPlan:
        try:
            plan = await self.plans.get_by_id(int(plan_id))
        except (TypeError, ValueError):
            plan = None
        if plan is None:
            raise AppError(ErrorCode.PLAN_UNAVAILABLE, "套餐不存在或已下架",
                           detail={"planId": plan_id})
        if plan.status != "ON":
            raise AppError(ErrorCode.PLAN_UNAVAILABLE, "套餐已下架，请选择其他套餐",
                           detail={"planId": plan.id, "status": plan.status})
        return plan

    async def preview(self, plan_id: Any, *, user_id: int | None = None) -> dict:
        plan = await self._plan(plan_id)
        target_id = int(user_id or self.user_id or 0)
        user = await self.users.get_by_id(target_id) if target_id else None
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "用户不存在", detail={"userId": target_id})
        quote = await PlanService(self.session).quote(plan, user.expire_at)
        quote["currentState"] = account_state(user.expire_at)["state"]
        return quote

    @transactional
    async def create(
        self,
        plan_id: Any,
        *,
        user_id: int | None = None,
        client_uuid: str | None = None,
    ) -> dict:
        settings = get_settings()
        if not settings.billing_enabled:
            raise AppError(ErrorCode.PLAN_UNAVAILABLE, "在线续费功能未开启，请联系管理员")
        target_id = int(user_id or self.user_id or 0)
        if not target_id:
            raise AppError(ErrorCode.MISSING_PARAM, "缺少续费账号", detail={"field": "userId"})
        if client_uuid:
            existing = await self.repo.by_client_uuid(str(client_uuid)[:64])
            if existing is not None and existing.user_id == target_id:
                # 幂等回放：同一客户端请求只产生一张订单
                return self._serialize(existing)
        plan = await self._plan(plan_id)
        user = await self.users.require(target_id, message="用户不存在")
        before = user.expire_at
        after = extend_expire(before, int(plan.duration_days or 0))
        moment = now()
        order = self.repo.new(
            order_no=await self._unique_order_no(),
            user_id=user.id,
            account=user.account,
            plan_id=plan.id,
            plan_code=plan.code,
            plan_name=plan.name,
            duration_days=plan.duration_days,
            amount_cents=int(plan.price_cents or 0),
            list_price_cents=plan.original_price_cents,
            discount_cents=max(int(plan.original_price_cents or 0) - int(plan.price_cents or 0), 0),
            status="PENDING",
            pay_channel=str(settings.billing_pay_channel or CHANNEL_MOCK).upper(),
            close_at=moment + dt.timedelta(minutes=int(settings.billing_order_timeout_minutes or 30)),
            expire_at_before=before,
            expire_at_after=after,
            client_uuid=str(client_uuid)[:64] if client_uuid else None,
        )
        await self.session.flush()
        self._audit(order, action="CREATE", summary=f"创建续费订单 {order.order_no}")
        return self._serialize(order)

    # ------------------------------------------------------------ 支付
    def _require_order(self, order: SaaSOrder | None) -> SaaSOrder:
        if order is None:
            raise AppError(ErrorCode.NOT_FOUND, "订单不存在")
        return order

    @transactional
    async def pay(self, order_no: str, *, channel: str | None = None) -> dict:
        order = self._require_order(await self.repo.by_no(order_no))
        if order.status != "PENDING":
            raise AppError(
                ErrorCode.ORDER_NOT_PAYABLE,
                "订单当前状态不可支付",
                detail={"orderNo": order.order_no, "status": order.status},
            )
        if order.close_at and order.close_at <= now():
            raise AppError(
                ErrorCode.ORDER_NOT_PAYABLE,
                "订单已超时，请重新下单",
                detail={"orderNo": order.order_no, "closeAt": order.close_at.isoformat()},
            )
        use = str(channel or order.pay_channel or CHANNEL_MOCK).upper()
        order.pay_channel = use
        return gateway_of(use).create(order)

    @transactional
    async def confirm(
        self,
        *,
        order_no: str,
        channel: str,
        trade_no: str,
        amount_cents: int | None = None,
        payload: Mapping[str, Any] | None = None,
        sign_verified: bool = False,
    ) -> dict:
        """支付成功入账（唯一幂等点）。返回 ``{order, alreadyPaid, expireAt}``。"""
        order = self._require_order(await self.repo.by_no(str(order_no)))
        trade = str(trade_no or "").strip()
        if not trade:
            raise AppError(ErrorCode.PAY_CALLBACK_INVALID, "缺少渠道交易号",
                           detail={"field": "tradeNo"})
        channel = str(channel or order.pay_channel or CHANNEL_MOCK).upper()
        record = await self.payments.by_trade(channel, trade)
        if record is not None:
            # 同一笔交易重复回调：直接回放，不再顺延
            return {
                "order": self._serialize(order),
                "alreadyPaid": True,
                "expireAt": order.expire_at_after.strftime("%Y-%m-%d") if order.expire_at_after else None,
            }
        paid_amount = int(amount_cents if amount_cents is not None else order.amount_cents or 0)
        if paid_amount != int(order.amount_cents or 0):
            raise AppError(
                ErrorCode.PAY_CALLBACK_INVALID,
                "回调金额与订单金额不一致",
                detail={"expected": order.amount_cents, "actual": paid_amount},
            )
        user = await self.users.get_by_id(order.user_id)
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "订单对应账号不存在",
                           detail={"userId": order.user_id})
        # 顺延基准取「账号当前有效期」，防止下单后管理员又手工改过日期
        after = extend_expire(user.expire_at, int(order.duration_days or 0))
        user.expire_at = after
        user.expire_set_by = self.user_id
        user.expire_set_at = now()
        order.status = transit(MACHINE, order.status, "PAY")
        order.paid_at = now()
        order.expire_at_before = order.expire_at_before or None
        order.expire_at_after = after
        self.payments.add(
            SaaSPayment(
                tenant_id=order.tenant_id,
                order_no=order.order_no,
                channel=channel,
                channel_trade_no=trade,
                amount_cents=paid_amount,
                status="SUCCESS",
                request_payload=dict(payload or {}),
                callback_payload=json.dumps(dict(payload or {}), ensure_ascii=False, default=str),
                sign_verified=1 if sign_verified else 0,
                notified_at=now(),
            )
        )
        await self.session.flush()
        self._audit(
            order, action="UPDATE",
            summary=f"订单支付成功并顺延账号有效期至 {after:%Y-%m-%d}",
            payload={"channel": channel, "tradeNo": trade, "amountCents": paid_amount},
        )
        self.session.add(
            Notification(
                tenant_id=order.tenant_id,
                user_id=order.user_id,
                category="BILLING",
                title="续费成功",
                content=f"{order.plan_name or '套餐'} 续费成功，账号有效期至 {after:%Y-%m-%d}",
                level="INFO",
                biz_type="saas_order",
                biz_id=order.id,
                link="/billing",
            )
        )
        return {
            "order": self._serialize(order),
            "alreadyPaid": False,
            "expireAt": after.strftime("%Y-%m-%d"),
        }

    @transactional
    async def mock_notify(self, order_no: str) -> dict:
        """演示环境：一键构造合法签名并立即入账（等价于渠道回调）。"""
        order = self._require_order(await self.repo.by_no(order_no))
        gateway = gateway_of(CHANNEL_MOCK)
        if not gateway.supports_mock_pay:
            raise AppError(ErrorCode.PAY_CHANNEL_UNSUPPORTED, "当前环境不支持模拟支付")
        payload = gateway.create(order)
        return await self.confirm(
            order_no=order.order_no,
            channel=CHANNEL_MOCK,
            trade_no=payload["tradeNo"],
            amount_cents=order.amount_cents,
            payload=payload,
            sign_verified=True,
        )

    @transactional
    async def handle_callback(self, channel: str, payload: Mapping[str, Any]) -> dict:
        """渠道异步回调入口（无鉴权，靠签名 + 唯一索引保证安全）。

        回调请求没有登录态，也就没有租户上下文；但订单号全局唯一，因此先按
        ``order_no`` 跨租户定位订单，再把上下文切到该订单所属租户，后续的仓储
        查询、顺延与通知才落在正确的租户上。
        """
        code = str(channel or "").upper()
        gateway = gateway_of(code)
        if not gateway.verify(payload):
            raise AppError(
                ErrorCode.PAY_CALLBACK_INVALID,
                "回调签名校验失败",
                detail={"channel": code},
            )
        order_no = str(payload.get("orderNo") or "")
        order = await self._any_tenant_order(order_no)
        token = None
        if order is not None:
            from app.core.context import RequestContext, get_ctx, reset_ctx, set_ctx

            current = get_ctx()
            if not current.tenant_id:
                token = set_ctx(RequestContext(
                    tenant_id=order.tenant_id, trace_id="pay-callback"
                ))
        try:
            return await self.confirm(
                order_no=order_no,
                channel=code,
                trade_no=gateway.trade_no_of(payload),
                amount_cents=int(payload.get("amountCents") or 0),
                payload=payload,
                sign_verified=True,
            )
        finally:
            if token is not None:
                from app.core.context import reset_ctx

                reset_ctx(token)

    async def _any_tenant_order(self, order_no: str) -> SaaSOrder | None:
        """跨租户按单号取订单（仅回调路径使用）。"""
        if not order_no:
            return None
        stmt = select(SaaSOrder).where(
            SaaSOrder.order_no == order_no, SaaSOrder.is_deleted == 0
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    @transactional
    async def cancel(self, order_no: str, *, reason: str | None = None) -> dict:
        order = self._require_order(await self.repo.by_no(order_no))
        if order.user_id != self.user_id and not self.ctx.is_admin:
            raise AppError(ErrorCode.FORBIDDEN, "只能取消自己的订单")
        order.status = transit(MACHINE, order.status, "CANCEL")
        order.cancel_reason = (reason or "用户取消")[:255]
        await self.session.flush()
        self._audit(order, action="UPDATE", summary=f"取消续费订单 {order.order_no}")
        return self._serialize(order)

    @transactional
    async def close_expired(self, *, limit: int = 200) -> dict:
        """关闭超时未支付订单（定时任务调用）。"""
        rows = await self.repo.pending_expired(limit=limit)
        closed: list[str] = []
        for order in rows:
            try:
                order.status = transit(MACHINE, order.status, "CLOSE")
            except AppError:
                continue
            order.cancel_reason = "超时未支付，系统自动关闭"
            closed.append(order.order_no)
        await self.session.flush()
        return {"closed": len(closed), "orderNos": closed}

    @transactional
    async def refund(self, order_no: str, *, reason: str | None = None) -> dict:
        """退款：订单转 REFUNDED，并尽力把账号有效期回退到下单前。"""
        order = self._require_order(await self.repo.by_no(order_no))
        order.status = transit(MACHINE, order.status, "REFUND")
        order.cancel_reason = (reason or "管理员退款")[:255]
        user = await self.users.get_by_id(order.user_id)
        if user is not None:
            user.expire_at = order.expire_at_before
            user.expire_set_by = self.user_id
            user.expire_set_at = now()
        await self.session.flush()
        self._audit(order, action="UPDATE", summary=f"续费订单退款 {order.order_no}")
        return self._serialize(order)

    # ------------------------------------------------------------ 审计
    def _audit(self, order: SaaSOrder, *, action: str, summary: str,
               payload: dict | None = None) -> None:
        from app.services.system_service import AuditLogService

        AuditLogService(self.session).write(
            module="system",
            action=action,
            entity="saas_order",
            entity_id=order.id,
            summary=summary,
            payload=payload or {"orderNo": order.order_no, "status": order.status},
        )


# ---------------------------------------------------------------- 到期提醒
class ExpiryNoticeService(BaseService):
    """到期预警：按 ``billing_notice_days`` 的档位给账号主人推站内信。

    ``account_expiry_notice`` 的唯一索引保证「同一账号 + 同一到期日 + 同一档位」
    只提醒一次；账号续费后 ``expire_on`` 变化，自然会重新提醒。
    """

    def __init__(self, session) -> None:
        super().__init__(session)
        self.repo = AccountExpiryNoticeRepo(session)
        self.users = UserRepo(session)

    def _slots(self) -> list[int]:
        from app.services.expiry_service import _notice_days

        return _notice_days()

    async def run(self, *, at: dt.datetime | None = None, tenant_id: int | None = None) -> dict:
        settings = get_settings()
        if not settings.billing_enabled:
            return {"scanned": 0, "sent": 0, "skipped": 0, "reason": "billing_disabled"}
        moment = at or now()
        slots = self._slots()
        max_slot = max(slots) if slots else 7
        horizon = moment + dt.timedelta(days=max_slot)
        stmt = select(self.users.model).where(
            self.users.model.is_deleted == 0,
            self.users.model.status == "ACTIVE",
            self.users.model.expire_at.is_not(None),
            self.users.model.expire_at <= horizon,
        )
        if tenant_id is not None:
            stmt = stmt.where(self.users.model.tenant_id == tenant_id)
        users = list((await self.session.execute(stmt)).scalars().all())
        sent = 0
        skipped = 0
        for user in users:
            left = days_left(user.expire_at, moment)
            if left is None or left < 0 or left not in slots:
                skipped += 1
                continue
            expire_on = user.expire_at.date()
            if await self.repo.sent(user_id=user.id, expire_on=expire_on, days_before=left):
                skipped += 1
                continue
            title = "账号即将到期" if left else "账号今日到期"
            self.session.add(
                Notification(
                    tenant_id=user.tenant_id,
                    user_id=user.id,
                    category="BILLING",
                    title=title,
                    content=(
                        f"账号有效期至 {expire_on:%Y-%m-%d}（还剩 {left} 天），"
                        "到期后将无法使用业务功能，请及时续费。"
                    ),
                    level="WARN" if left <= 3 else "INFO",
                    biz_type="account_expiry",
                    biz_id=user.id,
                    link="/billing",
                )
            )
            self.session.add(
                AccountExpiryNotice(
                    tenant_id=user.tenant_id,
                    user_id=user.id,
                    expire_on=expire_on,
                    days_before=left,
                    channel="INBOX",
                    sent_at=moment,
                )
            )
            sent += 1
        await self.session.flush()
        return {"scanned": len(users), "sent": sent, "skipped": skipped}

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.repo.paginate(params)
        return page_payload(
            serialize_list(result.items), result.total, result.page, result.page_size
        )


__all__ = [
    "CHANNEL_ALIPAY",
    "CHANNEL_MOCK",
    "CHANNEL_OFFLINE",
    "CHANNEL_WECHAT",
    "ExpiryNoticeService",
    "MockGateway",
    "OrderService",
    "PaymentGateway",
    "PlanService",
    "gateway_of",
    "sign_callback",
]
