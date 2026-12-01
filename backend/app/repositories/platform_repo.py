"""自定义配置与平台能力仓储：单号规则、自定义字段、布局、打印、视图、通知、导入导出。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from app.models.config import (
    CustomEvent,
    CustomField,
    EventLog,
    FilterScheme,
    FormLayout,
    MobileCardConfig,
    NumberRule,
    NumberSerial,
    PrintTemplate,
    QuotaUsage,
    ValidateRule,
    ViewConfig,
)
from app.models.system import (
    ApiLog,
    ExportJob,
    IdempotencyKey,
    ImportJob,
    IpRule,
    KioskDevice,
    Notification,
    NotificationRule,
    UserIpPolicy,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec
from app.repositories.report_repo import ScreenTokenRepo  # noqa: F401  （统一入口，避免重复定义）


# ------------------------------------------------------------------ 配置引擎
class NumberRuleRepo(BaseRepository):
    model = NumberRule
    entity = "单号规则"
    spec = SearchSpec(
        model=NumberRule,
        filters={"id": "id", "ruleKey": "rule_key", "entity": "entity", "status": "status"},
        sorts={"ruleKey": "rule_key"},
        keyword_columns=("rule_key", "name"),
        default_sort=("rule_key",),
    )


class NumberSerialRepo(BaseRepository):
    model = NumberSerial
    entity = "单号流水"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=NumberSerial,
        filters={"ruleKey": "rule_key", "periodKey": "period_key"},
        default_sort=("rule_key",),
    )


class CustomFieldRepo(BaseRepository):
    model = CustomField
    entity = "自定义字段"
    spec = SearchSpec(
        model=CustomField,
        filters={"id": "id", "entity": "entity", "fieldKey": "field_key", "fieldType": "field_type",
                 "status": "status", "enabled": "enabled"},
        sorts={"sortNo": "sort_no"},
        keyword_columns=("field_key", "label"),
        default_sort=("sort_no", "id"),
    )

    async def by_entity(self, entity: str) -> list[CustomField]:
        stmt = self.query().where(CustomField.entity == entity).order_by(
            CustomField.sort_no.asc(), CustomField.id.asc()
        )
        return list((await self.session.execute(stmt)).scalars().all())


class FormLayoutRepo(BaseRepository):
    model = FormLayout
    entity = "表单布局"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=FormLayout,
        filters={"id": "id", "entity": "entity", "scene": "scene", "isDefault": "is_default"},
        default_sort=("id",),
    )


class ValidateRuleRepo(BaseRepository):
    model = ValidateRule
    entity = "校验规则"
    spec = SearchSpec(
        model=ValidateRule,
        filters={"id": "id", "entity": "entity", "trigger": "trigger", "enabled": "enabled",
                 "status": "status"},
        default_sort=("id",),
    )

    async def by_entity(self, entity: str, trigger: str | None = None) -> list[ValidateRule]:
        conditions = [ValidateRule.entity == entity, ValidateRule.enabled == 1]
        if trigger:
            conditions.append(ValidateRule.trigger == trigger)
        stmt = select(ValidateRule).where(ValidateRule.tenant_id == self.tenant_id, *conditions)
        return list((await self.session.execute(stmt)).scalars().all())


class PrintTemplateRepo(BaseRepository):
    model = PrintTemplate
    entity = "打印模板"
    spec = SearchSpec(
        model=PrintTemplate,
        filters={"id": "id", "code": "code", "entity": "entity", "paper": "paper", "status": "status"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )

    async def default_for(self, entity: str) -> PrintTemplate | None:
        stmt = self.query().where(PrintTemplate.entity == entity).order_by(
            PrintTemplate.is_default.desc(), PrintTemplate.id.asc()
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()


class CustomEventRepo(BaseRepository):
    model = CustomEvent
    entity = "自定义事件"
    spec = SearchSpec(
        model=CustomEvent,
        filters={"id": "id", "code": "code", "event": "event", "enabled": "enabled", "status": "status"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )

    async def by_event(self, event: str) -> list[CustomEvent]:
        stmt = select(CustomEvent).where(
            CustomEvent.tenant_id == self.tenant_id,
            CustomEvent.event == event,
            CustomEvent.enabled == 1,
        )
        return list((await self.session.execute(stmt)).scalars().all())


class EventLogRepo(BaseRepository):
    model = EventLog
    entity = "事件日志"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=EventLog,
        filters={"event": "event", "entity": "entity", "entityId": "entity_id", "result": "result"},
        default_sort=("-id",),
    )


class ViewConfigRepo(BaseRepository):
    model = ViewConfig
    entity = "视图配置"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=ViewConfig,
        filters={"entity": "entity", "userId": "user_id", "isDefault": "is_default"},
        default_sort=("id",),
    )


class FilterSchemeRepo(BaseRepository):
    model = FilterScheme
    entity = "筛选方案"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=FilterScheme,
        filters={"entity": "entity", "userId": "user_id", "isDefault": "is_default"},
        default_sort=("id",),
    )


class MobileCardConfigRepo(BaseRepository):
    model = MobileCardConfig
    entity = "移动卡片配置"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=MobileCardConfig,
        filters={"entity": "entity"},
        default_sort=("id",),
    )


class QuotaUsageRepo(BaseRepository):
    model = QuotaUsage
    entity = "配额用量"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=QuotaUsage,
        filters={"quotaKey": "quota_key"},
        default_sort=("id",),
    )


# ------------------------------------------------------------------ 平台能力
class NotificationRepo(BaseRepository):
    model = Notification
    entity = "通知"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=Notification,
        filters={"id": "id", "userId": "user_id", "category": "category", "isRead": "is_read",
                 "level": "level", "bizType": "biz_type"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("title", "content"),
        default_sort=("-created_at",),
    )

    async def unread_count(self, user_id: int) -> int:
        stmt = select(Notification).where(
            Notification.tenant_id == self.tenant_id,
            Notification.user_id == user_id,
            Notification.is_read == 0,
        )
        return len(list((await self.session.execute(stmt)).scalars().all()))


class NotificationRuleRepo(BaseRepository):
    model = NotificationRule
    entity = "通知规则"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=NotificationRule,
        filters={"code": "code", "event": "event", "channel": "channel", "enabled": "enabled"},
        default_sort=("id",),
    )


class IpRuleRepo(BaseRepository):
    model = IpRule
    entity = "IP 规则"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=IpRule,
        filters={"ruleType": "rule_type", "scope": "scope", "enabled": "enabled"},
        default_sort=("id",),
    )


class UserIpPolicyRepo(BaseRepository):
    model = UserIpPolicy
    entity = "用户 IP 策略"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=UserIpPolicy,
        filters={"userId": "user_id", "enabled": "enabled"},
        default_sort=("id",),
    )


class ImportJobRepo(BaseRepository):
    model = ImportJob
    entity = "导入任务"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=ImportJob,
        filters={"jobNo": "job_no", "entity": "entity", "status": "status", "createdBy": "created_by"},
        default_sort=("-id",),
    )


class ExportJobRepo(BaseRepository):
    model = ExportJob
    entity = "导出任务"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=ExportJob,
        filters={"jobNo": "job_no", "entity": "entity", "status": "status", "createdBy": "created_by"},
        default_sort=("-id",),
    )


class IdempotencyKeyRepo(BaseRepository):
    model = IdempotencyKey
    entity = "幂等键"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=IdempotencyKey,
        filters={"key": "key", "scope": "scope", "status": "status"},
        default_sort=("-id",),
    )

    async def lookup(self, key: str, scope: str) -> IdempotencyKey | None:
        stmt = select(IdempotencyKey).where(
            IdempotencyKey.tenant_id == self.tenant_id,
            IdempotencyKey.key == key,
            IdempotencyKey.scope == scope,
        )
        return (await self.session.execute(stmt.limit(1))).scalars().first()


class ApiLogRepo(BaseRepository):
    model = ApiLog
    entity = "接口日志"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=ApiLog,
        filters={"path": "path", "statusCode": "status_code", "traceId": "trace_id",
                 "userId": "user_id", "errorCode": "error_code"},
        default_sort=("-id",),
    )

    async def count_since(self, app_id: int, since: dt.datetime) -> int:
        """开放平台按小时限流：统计时间窗内该应用的调用次数。"""
        stmt = (
            self.query(with_tenant=False)
            .with_only_columns(func.count(ApiLog.id))
            .where(ApiLog.app_id == int(app_id), ApiLog.created_at >= since)
        )
        return int((await self.session.execute(stmt)).scalar() or 0)


class KioskDeviceRepo(BaseRepository):
    model = KioskDevice
    entity = "一体机设备"
    soft_delete_enabled = False
    spec = SearchSpec(
        model=KioskDevice,
        filters={"deviceNo": "device_no", "status": "status"},
        default_sort=("id",),
    )

    async def by_no(self, device_no: str) -> KioskDevice | None:
        return await self.find_one(device_no=device_no)
