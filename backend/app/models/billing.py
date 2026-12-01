"""SaaS 账号有效期与在线续费：套餐、订单、支付流水、到期提醒去重。

设计要点（见 ``docs/17_账号有效期与在线续费.md``）：

1. **账号级**有效期落在 ``sys_user.expire_at``；本模块只负责「怎么把日期往后延」。
2. 订单只做**快照**：下单时把套餐的时长与金额抄进订单，后续套餐改价不影响历史订单。
3. 支付回调必须**幂等**：``saas_payment(tenant_id, channel, channel_trade_no)`` 唯一，
   重复回调由唯一索引兜底，顺延只发生一次。
4. 金额一律**整数分**（``BigInteger``），禁止浮点。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditModel, Base, TimestampMixin


class SaaSPlan(AuditModel):
    """套餐字典（管理员维护，用户端只看到 ``status='ON'`` 的）。"""

    __tablename__ = "saas_plan"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 购买后顺延的天数（365 = 一年）
    duration_days: Mapped[int] = mapped_column(Integer, default=365)
    #: 实付金额（分）
    price_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    #: 划线价（分），仅展示
    original_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    #: 席位上限，``NULL`` 表示不限制
    seat_limit: Mapped[int | None] = mapped_column(Integer)
    #: 可用终端，逗号分隔：``WEB,PDA,SCREEN``
    device_scope: Mapped[str | None] = mapped_column(String(100), default="WEB")
    #: 附带的租户能力编码列表
    features: Mapped[list | None] = mapped_column(JSON)
    description: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="ON", index=True)  # ON / OFF
    sort_no: Mapped[int] = mapped_column(Integer, default=0)
    is_recommended: Mapped[int] = mapped_column(SmallInteger, default=0)


class SaaSOrder(AuditModel):
    """续费订单（含下单时的套餐快照）。"""

    __tablename__ = "saas_order"
    __table_args__ = (UniqueConstraint("tenant_id", "order_no", name="uq_saas_order_no"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: 被续费的账号
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    account: Mapped[str | None] = mapped_column(String(50))
    plan_id: Mapped[int | None] = mapped_column(BigInteger)
    #: 快照字段
    plan_code: Mapped[str | None] = mapped_column(String(32))
    plan_name: Mapped[str | None] = mapped_column(String(64))
    duration_days: Mapped[int] = mapped_column(Integer, default=0)
    amount_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    list_price_cents: Mapped[int | None] = mapped_column(BigInteger)
    discount_cents: Mapped[int] = mapped_column(BigInteger, default=0)

    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    pay_channel: Mapped[str] = mapped_column(String(20), default="MOCK")
    paid_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 超过该时间未支付则关单
    close_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    #: 顺延前后的账号有效期快照（退款时回退用）
    expire_at_before: Mapped[dt.datetime | None] = mapped_column(DateTime)
    expire_at_after: Mapped[dt.datetime | None] = mapped_column(DateTime)
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    #: 客户端幂等键：同值重复提交回放同一张订单
    client_uuid: Mapped[str | None] = mapped_column(String(64), index=True)


class SaaSPayment(Base, TimestampMixin):
    """支付流水（只增不改）。"""

    __tablename__ = "saas_payment"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "channel", "channel_trade_no", name="uq_saas_payment_trade"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False, default=1)
    order_no: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: 我方渠道编码（MOCK / WECHAT / ALIPAY / OFFLINE）
    channel: Mapped[str] = mapped_column(String(20), default="MOCK")
    #: 渠道交易号（回调带去重）
    channel_trade_no: Mapped[str] = mapped_column(String(64), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(20), default="SUCCESS")  # SUCCESS / FAILED
    request_payload: Mapped[dict | None] = mapped_column(JSON)
    callback_payload: Mapped[str | None] = mapped_column(Text)
    sign_verified: Mapped[int] = mapped_column(SmallInteger, default=0)
    notified_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class AccountExpiryNotice(Base, TimestampMixin):
    """到期预警发送记录（唯一索引保证同一天同一档位只发一次）。"""

    __tablename__ = "account_expiry_notice"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "user_id", "expire_on", "days_before",
            name="uq_account_expiry_notice_slot",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False, default=1)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    #: 被提醒的那条有效期的**日期部分**（账号延期后应重新提醒）
    expire_on: Mapped[dt.date] = mapped_column(Date, nullable=False)
    #: 7 / 3 / 1
    days_before: Mapped[int] = mapped_column(Integer, nullable=False)
    channel: Mapped[str] = mapped_column(String(20), default="INBOX")
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
