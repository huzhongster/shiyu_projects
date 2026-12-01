"""SaaS 续费仓储：套餐、订单、支付流水、到期提醒记录。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from app.models.billing import AccountExpiryNotice, SaaSOrder, SaaSPayment, SaaSPlan
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class SaaSPlanRepo(BaseRepository):
    model = SaaSPlan
    entity = "套餐"
    spec = SearchSpec(
        model=SaaSPlan,
        filters={"code": "code", "name": "name", "status": "status", "keyword": "name"},
        sorts={"sortNo": "sort_no", "priceCents": "price_cents", "createdAt": "created_at"},
        keyword_columns=("code", "name"),
        default_sort=("sort_no", "-id"),
    )

    async def by_code(self, code: str) -> SaaSPlan | None:
        return await self.find_one(code=code)

    async def on_sale(self, *, ids: list[int] | None = None) -> list[SaaSPlan]:
        stmt = self.query().where(SaaSPlan.status == "ON")
        if ids:
            stmt = stmt.where(SaaSPlan.id.in_(ids))
        stmt = stmt.order_by(SaaSPlan.sort_no.asc(), SaaSPlan.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())


class SaaSOrderRepo(BaseRepository):
    model = SaaSOrder
    entity = "续费订单"
    spec = SearchSpec(
        model=SaaSOrder,
        filters={
            "orderNo": "order_no",
            "userId": "user_id",
            "account": "account",
            "status": "status",
            "payChannel": "pay_channel",
            "keyword": "order_no",
        },
        sorts={"createdAt": "created_at", "paidAt": "paid_at", "amountCents": "amount_cents"},
        keyword_columns=("order_no", "account"),
        default_sort=("-created_at",),
    )

    async def by_no(self, order_no: str) -> SaaSOrder | None:
        return await self.find_one(order_no=order_no)

    async def by_client_uuid(self, client_uuid: str) -> SaaSOrder | None:
        return await self.find_one(client_uuid=client_uuid)

    async def pending_expired(self, *, at: dt.datetime | None = None,
                              limit: int = 200) -> list[SaaSOrder]:
        moment = at or dt.datetime.now()
        stmt = (
            self.query()
            .where(SaaSOrder.status == "PENDING", SaaSOrder.close_at.is_not(None),
                   SaaSOrder.close_at <= moment)
            .order_by(SaaSOrder.id.asc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())


class SaaSPaymentRepo(BaseRepository):
    model = SaaSPayment
    entity = "支付流水"
    spec = SearchSpec(
        model=SaaSPayment,
        filters={"orderNo": "order_no", "channel": "channel", "status": "status"},
        sorts={"createdAt": "created_at"},
        default_sort=("-id",),
    )

    async def by_trade(self, channel: str, channel_trade_no: str) -> SaaSPayment | None:
        stmt = self.query().where(
            SaaSPayment.channel == channel,
            SaaSPayment.channel_trade_no == channel_trade_no,
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def list_by_order(self, order_no: str) -> list[SaaSPayment]:
        stmt = self.query().where(SaaSPayment.order_no == order_no).order_by(SaaSPayment.id.asc())
        return list((await self.session.execute(stmt)).scalars().all())


class AccountExpiryNoticeRepo(BaseRepository):
    model = AccountExpiryNotice
    entity = "到期提醒记录"
    spec = SearchSpec(
        model=AccountExpiryNotice,
        filters={"userId": "user_id", "expireOn": "expire_on"},
        default_sort=("-id",),
    )

    async def sent(self, *, user_id: int, expire_on: dt.date, days_before: int) -> bool:
        return await self.exists(user_id=user_id, expire_on=expire_on,
                                 days_before=days_before)


__all__ = [
    "AccountExpiryNoticeRepo",
    "SaaSOrderRepo",
    "SaaSPaymentRepo",
    "SaaSPlanRepo",
]
