"""系统：通知、IP 策略、导入导出任务、幂等键、接口日志。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import JSON, BigInteger, DateTime, Integer, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, RemarkMixin, TimestampMixin


class Notification(Base, TimestampMixin):
    __tablename__ = "notification"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    role_id: Mapped[int | None] = mapped_column(BigInteger)
    category: Mapped[str] = mapped_column(String(32), default="SYSTEM", index=True)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    level: Mapped[str] = mapped_column(String(16), default="INFO")
    biz_type: Mapped[str | None] = mapped_column(String(32))
    biz_id: Mapped[int | None] = mapped_column(BigInteger)
    link: Mapped[str | None] = mapped_column(String(255))
    is_read: Mapped[int] = mapped_column(SmallInteger, default=0, index=True)
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class NotificationRule(Base, TimestampMixin, RemarkMixin):
    __tablename__ = "notification_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    event: Mapped[str] = mapped_column(String(64), nullable=False)  # work_order.delayed
    channel: Mapped[str] = mapped_column(String(16), default="INBOX")  # INBOX/SMS/WECHAT/EMAIL
    receivers: Mapped[dict | None] = mapped_column(JSON)  # {"roles": [1], "users": [2]}
    template: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)


class NotificationChannel(Base, TimestampMixin, RemarkMixin):
    """通知通道的接入配置（企业微信应用、短信服务商、邮件 SMTP……）。"""

    __tablename__ = "notification_channel"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(16), index=True, nullable=False)  # INBOX/WECHAT/SMS/EMAIL
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=0)
    provider: Mapped[str | None] = mapped_column(String(32))
    config: Mapped[dict | None] = mapped_column(JSON)  # 通道字段：corpId/smtpHost/signName……


class NotificationSetting(Base, TimestampMixin, RemarkMixin):
    """通知发送的全局设置：免打扰时段、免打扰期间仍放行的通道。"""

    __tablename__ = "notification_setting"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    quiet_enabled: Mapped[int] = mapped_column(SmallInteger, default=0)
    quiet_start: Mapped[str] = mapped_column(String(5), default="22:00")
    quiet_end: Mapped[str] = mapped_column(String(5), default="07:00")
    quiet_channels: Mapped[list | None] = mapped_column(JSON)  # 免打扰时仍发送的通道


class NotificationDelivery(Base, TimestampMixin, RemarkMixin):
    """外部通道投递记录（企业微信 / 短信 / 邮件）。

    站内信直接写 ``notification`` 表，不进这张表；这里只记**外部通道**的每一次
    尝试，用于回答「这条告警到底发出去了没有、卡在哪一步」。

    ``status`` 取值：

    * ``SUCCESS`` 外部接口返回 2xx；
    * ``FAILED`` 网络异常 / 非 2xx；
    * ``SKIPPED`` 通道未启用、未配置或命中了免打扰；
    * ``NOT_IMPLEMENTED`` 通道已配置但当前版本还没有对应 sender（短信/邮件）。
    """

    __tablename__ = "notification_delivery"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    event: Mapped[str] = mapped_column(String(64), default="", index=True)
    rule_id: Mapped[int | None] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(String(128), default="")
    target: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="PENDING", index=True)
    http_status: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(String(500))
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    biz_type: Mapped[str | None] = mapped_column(String(32))
    biz_id: Mapped[int | None] = mapped_column(BigInteger)


class IpRule(Base, TimestampMixin):
    __tablename__ = "ip_rule"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_type: Mapped[str] = mapped_column(String(8), default="ALLOW")  # ALLOW/DENY
    cidrs: Mapped[list | None] = mapped_column(JSON)
    scope: Mapped[str] = mapped_column(String(16), default="ALL")  # ALL/LOGIN/API
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)


class UserIpPolicy(Base, TimestampMixin):
    __tablename__ = "user_ip_policy"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    ip_rule_id: Mapped[int | None] = mapped_column(BigInteger)
    bind_ips: Mapped[list | None] = mapped_column(JSON)
    enabled: Mapped[int] = mapped_column(SmallInteger, default=1)


class ImportJob(Base, TimestampMixin, RemarkMixin):
    __tablename__ = "import_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    job_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    file_key: Mapped[str | None] = mapped_column(String(255))
    file_name: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    success_rows: Mapped[int] = mapped_column(Integer, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, default=0)
    error_file_key: Mapped[str | None] = mapped_column(String(255))
    errors: Mapped[list | None] = mapped_column(JSON)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    # 模板化导入（F-PLT-004）：三层校验 + 零写入预检 + 分批提交
    template_type: Mapped[str | None] = mapped_column(String(32))
    file_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    row_cnt: Mapped[int] = mapped_column(Integer, default=0)
    ok_cnt: Mapped[int] = mapped_column(Integer, default=0)
    err_cnt: Mapped[int] = mapped_column(Integer, default=0)
    skip_cnt: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str] = mapped_column(String(16), default="ADD_ONLY")  # ADD_ONLY/UPSERT/STRICT
    err_report_url: Mapped[str | None] = mapped_column(String(255))
    precheck: Mapped[dict | None] = mapped_column(JSON)


class ExportJob(Base, TimestampMixin):
    __tablename__ = "export_job"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    job_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity: Mapped[str] = mapped_column(String(64), nullable=False)
    params: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    file_key: Mapped[str | None] = mapped_column(String(255))
    file_name: Mapped[str | None] = mapped_column(String(255))
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    created_by: Mapped[int | None] = mapped_column(BigInteger)


class IdempotencyKey(Base, TimestampMixin):
    __tablename__ = "idempotency_key"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(16), default="IN_PROGRESS")
    response: Mapped[dict | None] = mapped_column(JSON)
    expire_at: Mapped[dt.datetime | None] = mapped_column(DateTime)


class ApiLog(Base, TimestampMixin):
    __tablename__ = "api_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(255), index=True)
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    cost_ms: Mapped[int] = mapped_column(Integer, default=0)
    ip: Mapped[str | None] = mapped_column(String(64))
    trace_id: Mapped[str | None] = mapped_column(String(64), index=True)
    error_code: Mapped[int | None] = mapped_column(Integer)
    #: 开放平台调用方（``open_app.id``），站内请求为空
    app_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    #: 开放平台调用的事件名/业务动作，用于投递统计
    event: Mapped[str | None] = mapped_column(String(64), index=True)


class ScreenToken(Base, TimestampMixin):
    """大屏令牌（只读、可长期有效）。

    一个令牌绑定一张看板（``dashboard_id``），``expires_at=None`` 表示永久有效，
    ``revoked=1`` 后立即失效（见 ``ScreenTokenRepo.find_valid``）。
    """

    __tablename__ = "screen_token"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    token: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(32), default="SCREEN")
    board: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    revoked: Mapped[int] = mapped_column(SmallInteger, default=0)

    # ---- 数据大屏发布链接（PRD-09 §4.4） -------------------------------
    dashboard_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    name: Mapped[str | None] = mapped_column(String(64))
    #: 令牌前 8 位，用于列表脱敏展示
    token_prefix: Mapped[str | None] = mapped_column(String(16))
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    request_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[int | None] = mapped_column(BigInteger)


class KioskDevice(Base, TimestampMixin):
    __tablename__ = "kiosk_device"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    device_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(64))
    dept_id: Mapped[int | None] = mapped_column(BigInteger)
    token: Mapped[str | None] = mapped_column(String(128))
    last_seen_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")


__all__ = [
    "Notification",
    "NotificationRule",
    "NotificationChannel",
    "NotificationSetting",
    "IpRule",
    "UserIpPolicy",
    "ImportJob",
    "ExportJob",
    "IdempotencyKey",
    "ApiLog",
    "ScreenToken",
    "KioskDevice",
]
