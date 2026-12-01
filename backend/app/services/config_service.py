"""配置引擎服务：自定义字段、表单布局、校验规则、打印模板、事件、视图与编码规则。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.config import (
    CustomEvent,
    CustomField,
    EventLog,
    FilterScheme,
    FormLayout,
    MobileCardConfig,
    NumberRule,
    PrintTemplate,
    ValidateRule,
    ViewConfig,
)
from app.repositories.platform_repo import (
    CustomEventRepo,
    CustomFieldRepo,
    EventLogRepo,
    FilterSchemeRepo,
    FormLayoutRepo,
    MobileCardConfigRepo,
    NumberRuleRepo,
    PrintTemplateRepo,
    ValidateRuleRepo,
    ViewConfigRepo,
)
from app.schemas.serializer import page_payload, serialize_list, serialize_row
from app.services import cf_registry
from app.services.base import BaseService, as_id_list, as_int, get, required
from app.services.field_storage_service import FieldStorageService
from app.services.numbering import DEFAULT_RULES, NumberService, preview_no


class ConfigService(BaseService):
    """统一的配置读写入口，按 ``entity`` 隔离不同业务对象。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.field_repo = CustomFieldRepo(session)
        self.layout_repo = FormLayoutRepo(session)
        self.rule_repo = ValidateRuleRepo(session)
        self.template_repo = PrintTemplateRepo(session)
        self.event_repo = CustomEventRepo(session)
        self.event_log_repo = EventLogRepo(session)
        self.view_repo = ViewConfigRepo(session)
        self.filter_repo = FilterSchemeRepo(session)
        self.mobile_card_repo = MobileCardConfigRepo(session)
        self.number_rule_repo = NumberRuleRepo(session)
        self.numbering = NumberService(session)

    # ------------------------------------------------------------ 自定义字段
    async def custom_fields(self, params: Mapping[str, Any]) -> dict:
        result = await self.field_repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    @transactional
    async def create_custom_field(self, payload: Mapping[str, Any]) -> dict:
        entity = str(required(payload, "entity", "业务对象"))
        if not cf_registry.supports(entity):
            raise AppError(
                ErrorCode.VALIDATION,
                f"不支持自定义字段的业务对象：{entity}",
                detail={"field": "entity", "supported": list(cf_registry.entities())},
            )
        label = str(required(payload, "label", "字段名称"))
        raw_key = get(payload, "fieldKey") or label
        field_key = await self._resolve_field_key(entity, str(raw_key))
        field_type = str(get(payload, "fieldType", "TEXT")).upper()
        if field_type not in cf_registry.FIELD_TYPES:
            raise AppError(
                ErrorCode.VALIDATION,
                f"不支持的字段类型：{field_type}",
                detail={"field": "fieldType", "supported": list(cf_registry.FIELD_TYPES)},
            )
        existing = await self._find_custom_field(entity, field_key)
        if existing is not None and not int(existing.is_deleted or 0):
            raise AppError(
                ErrorCode.CODE_DUPLICATED, "该业务对象下字段标识已存在",
                detail={"field": "fieldKey", "value": field_key},
            )
        if existing is None and len(await self.field_repo.find_all(entity=entity)) >= cf_registry.MAX_FIELDS_PER_ENTITY:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"单个业务对象最多支持 {cf_registry.MAX_FIELDS_PER_ENTITY} 个自定义字段",
                detail={"entity": entity, "limit": cf_registry.MAX_FIELDS_PER_ENTITY},
            )
        row = existing or CustomField(tenant_id=self.tenant_id, entity=entity, field_key=field_key)
        # 同名标识被软删过：复活原行，否则会撞 uk_cf_key 唯一键
        row.is_deleted = 0
        row.deleted_at = None
        row.deleted_by = None
        row.label = label
        row.field_type = field_type
        row.options = get(payload, "options")
        row.required = 1 if get(payload, "required") else 0
        row.default_value = get(payload, "defaultValue")
        row.sort_no = int(get(payload, "sortNo", 0))
        row.enabled = 1 if get(payload, "enabled", True) else 0
        row.status = "ACTIVE"
        if existing is None:
            self.session.add(row)
        await self.session.flush()
        return serialize_row(row)

    async def _find_custom_field(self, entity: str, field_key: str) -> CustomField | None:
        """按 ``(entity, field_key)`` 取定义，**含已软删**的行。"""
        result = await self.session.execute(
            select(CustomField)
            .where(
                CustomField.tenant_id == self.tenant_id,
                CustomField.entity == entity,
                CustomField.field_key == field_key,
            )
            .order_by(CustomField.id.desc())
            .limit(1)
        )
        return result.scalars().first()

    async def _resolve_field_key(self, entity: str, raw: str) -> str:
        """把用户输入规整成合法 ``field_key``；纯中文标签则自动生成 ``f_N``。"""
        candidate = cf_registry.slug_key(raw)
        if cf_registry.KEY_RE.match(candidate):
            return candidate
        used = {row.field_key for row in await self.field_repo.find_all(entity=entity)}
        index = 1
        while f"f_{index}" in used:
            index += 1
        return f"f_{index}"

    @transactional
    async def update_custom_field(self, field_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.field_repo.require(field_id, message="自定义字段不存在")
        if get(payload, "fieldType") is not None:
            field_type = str(get(payload, "fieldType")).upper()
            if field_type not in cf_registry.FIELD_TYPES:
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"不支持的字段类型：{field_type}",
                    detail={"field": "fieldType", "supported": list(cf_registry.FIELD_TYPES)},
                )
        for source, target in (
            ("label", "label"), ("fieldType", "field_type"), ("options", "options"),
            ("defaultValue", "default_value"), ("sortNo", "sort_no"),
        ):
            if get(payload, source) is not None:
                setattr(row, target, get(payload, source))
        for source, target in (("required", "required"), ("enabled", "enabled")):
            if get(payload, source) is not None:
                setattr(row, target, 1 if get(payload, source) else 0)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_custom_field(self, field_id: int) -> dict:
        row = await self.field_repo.require(field_id, message="自定义字段不存在")
        entity, field_key = row.entity, row.field_key
        await self.field_repo.soft_delete(row)
        # 定义没了，存量值就是垃圾数据：软删值行并把该键从投影里剔除，
        # 否则列表/详情会把一个已不存在的字段继续吐给前端。
        purged = await FieldStorageService(self.session).purge_field(entity, field_key)
        return {"success": True, "id": field_id, "purgedRecords": purged}

    async def active_fields(self, entity: str) -> list[dict]:
        rows = await self.field_repo.find_all(entity=entity, enabled=1, order_by="sort_no")
        return serialize_list(rows)

    # ------------------------------------------------------------ 表单布局
    async def layouts(self, params: Mapping[str, Any]) -> list[dict]:
        rows = await self.layout_repo.find_all(
            entity=get(params, "entity"), scene=get(params, "scene"), order_by="-is_default"
        )
        return serialize_list([row for row in rows if row is not None])

    @transactional
    async def save_layout(self, payload: Mapping[str, Any]) -> dict:
        entity = str(required(payload, "entity", "业务对象"))
        layout_id = get(payload, "id")
        row = await self.layout_repo.get_by_id(int(layout_id)) if layout_id else None
        if row is None:
            row = FormLayout(
                tenant_id=self.tenant_id,
                entity=entity,
                scene=str(get(payload, "scene", "FORM")),
                name=str(get(payload, "name", f"{entity}布局")),
            )
            self.session.add(row)
        row.layout = get(payload, "layout") or []
        row.is_default = 1 if get(payload, "isDefault") else 0
        await self.session.flush()
        if row.is_default:
            for other in await self.layout_repo.find_all(entity=entity, scene=row.scene):
                if other.id != row.id:
                    other.is_default = 0
        return serialize_row(row)

    @transactional
    async def delete_layout(self, layout_id: int) -> dict:
        row = await self.layout_repo.require(layout_id, message="布局不存在")
        await self.session.delete(row)
        return {"success": True, "id": layout_id}

    # ------------------------------------------------------------ 校验规则
    async def validate_rules(self, params: Mapping[str, Any]) -> dict:
        result = await self.rule_repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    @transactional
    async def create_validate_rule(self, payload: Mapping[str, Any]) -> dict:
        row = ValidateRule(
            tenant_id=self.tenant_id,
            entity=str(required(payload, "entity", "业务对象")),
            code=str(required(payload, "code", "规则编码")),
            name=str(get(payload, "name", "")),
            trigger=str(get(payload, "trigger", "SAVE")),
            expression=str(required(payload, "expression", "规则表达式")),
            message=str(get(payload, "message", "校验未通过")),
            level=str(get(payload, "level", "ERROR")),
            enabled=1 if get(payload, "enabled", True) else 0,
            status="ACTIVE",
        )
        self.session.add(row)
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def update_validate_rule(self, rule_id: int, payload: Mapping[str, Any]) -> dict:
        row = await self.rule_repo.require(rule_id, message="校验规则不存在")
        for source, target in (
            ("name", "name"), ("trigger", "trigger"), ("expression", "expression"),
            ("message", "message"), ("level", "level"),
        ):
            if get(payload, source) is not None:
                setattr(row, target, get(payload, source))
        if get(payload, "enabled") is not None:
            row.enabled = 1 if get(payload, "enabled") else 0
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_validate_rule(self, rule_id: int) -> dict:
        row = await self.rule_repo.require(rule_id, message="校验规则不存在")
        await self.rule_repo.soft_delete(row)
        return {"success": True, "id": rule_id}

    # ------------------------------------------------------------ 打印模板
    async def print_templates(self, params: Mapping[str, Any]) -> dict:
        result = await self.template_repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    @transactional
    async def save_print_template(self, payload: Mapping[str, Any]) -> dict:
        template_id = get(payload, "id")
        row = await self.template_repo.get_by_id(as_int(template_id, "记录标识")) if template_id else None
        if row is None:
            row = PrintTemplate(
                tenant_id=self.tenant_id,
                code=str(required(payload, "code", "模板编码")),
                name=str(required(payload, "name", "模板名称")),
                entity=str(required(payload, "entity", "业务对象")),
            )
            self.session.add(row)
        row.paper = str(get(payload, "paper", "A4"))
        row.content = get(payload, "content")
        row.variables = get(payload, "variables")
        row.is_default = 1 if get(payload, "isDefault") else 0
        row.status = str(get(payload, "status", "ACTIVE"))
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_print_template(self, template_id: int) -> dict:
        row = await self.template_repo.require(template_id, message="打印模板不存在")
        await self.template_repo.soft_delete(row)
        return {"success": True, "id": template_id}

    async def print_template_detail(self, template_id: int) -> dict:
        row = await self.template_repo.require(template_id, message="打印模板不存在")
        return serialize_row(row)

    # ------------------------------------------------------------ 自定义事件
    async def custom_events(self, params: Mapping[str, Any]) -> dict:
        result = await self.event_repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    @transactional
    async def save_custom_event(self, payload: Mapping[str, Any]) -> dict:
        event_id = get(payload, "id")
        row = await self.event_repo.get_by_id(as_int(event_id, "记录标识")) if event_id else None
        if row is None:
            row = CustomEvent(
                tenant_id=self.tenant_id,
                code=str(required(payload, "code", "事件编码")),
                name=str(get(payload, "name", "")),
                event=str(required(payload, "event", "触发事件")),
                action=str(get(payload, "action", "WEBHOOK")),
            )
            self.session.add(row)
        row.config = get(payload, "config")
        row.enabled = 1 if get(payload, "enabled", True) else 0
        row.status = str(get(payload, "status", "ACTIVE"))
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_custom_event(self, event_id: int) -> dict:
        row = await self.event_repo.require(event_id, message="自定义事件不存在")
        await self.event_repo.soft_delete(row)
        return {"success": True, "id": event_id}

    @transactional
    async def emit_event(self, event: str, entity: str, entity_id: int,
                         payload: Mapping[str, Any] | None = None) -> list[dict]:
        """触发自定义事件并写入事件日志（实际投递由异步任务消费）。"""
        configured = await self.event_repo.find_all(event=event, enabled=1)
        logs = []
        for rule in configured:
            log = EventLog(
                tenant_id=self.tenant_id,
                event=event,
                entity=entity,
                entity_id=entity_id,
                payload=payload or {},
                result="QUEUED",
                message=f"action={rule.action}",
                fired_at=dt.datetime.now(),
            )
            self.session.add(log)
            logs.append(log)
        await self.session.flush()
        return serialize_list(logs)

    async def event_logs_page(self, params: Mapping[str, Any]) -> dict:
        result = await self.event_log_repo.paginate(params)
        return page_payload(serialize_list(result.items), result.total, result.page, result.page_size)

    # ------------------------------------------------------------ 视图与筛选
    async def views(self, params: Mapping[str, Any]) -> list[dict]:
        rows = await self.view_repo.find_all(entity=get(params, "entity"), order_by="-is_default")
        return serialize_list(rows)

    @transactional
    async def save_view(self, payload: Mapping[str, Any]) -> dict:
        view_id = get(payload, "id")
        row = await self.view_repo.get_by_id(as_int(view_id, "记录标识")) if view_id else None
        if row is None:
            row = ViewConfig(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                entity=str(required(payload, "entity", "业务对象")),
                name=str(required(payload, "name", "视图名称")),
            )
            self.session.add(row)
        row.columns = get(payload, "columns")
        row.sort = get(payload, "sort")
        row.filters = get(payload, "filters")
        row.is_default = 1 if get(payload, "isDefault") else 0
        row.is_shared = 1 if get(payload, "isShared") else 0
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_view(self, view_id: int) -> dict:
        row = await self.view_repo.require(view_id, message="视图不存在")
        await self.session.delete(row)
        return {"success": True, "id": view_id}

    async def filter_schemes(self, params: Mapping[str, Any]) -> list[dict]:
        rows = await self.filter_repo.find_all(entity=get(params, "entity"), order_by="-is_default")
        return serialize_list(rows)

    @transactional
    async def save_filter_scheme(self, payload: Mapping[str, Any]) -> dict:
        scheme_id = get(payload, "id")
        row = await self.filter_repo.get_by_id(as_int(scheme_id, "记录标识")) if scheme_id else None
        if row is None:
            row = FilterScheme(
                tenant_id=self.tenant_id,
                user_id=self.user_id,
                entity=str(required(payload, "entity", "业务对象")),
                name=str(required(payload, "name", "方案名称")),
            )
            self.session.add(row)
        row.filters = get(payload, "filters")
        row.is_default = 1 if get(payload, "isDefault") else 0
        row.is_shared = 1 if get(payload, "isShared") else 0
        await self.session.flush()
        return serialize_row(row)

    @transactional
    async def delete_filter_scheme(self, scheme_id: int) -> dict:
        row = await self.filter_repo.require(scheme_id, message="筛选方案不存在")
        await self.session.delete(row)
        return {"success": True, "id": scheme_id}

    # ------------------------------------------------------------ 移动端卡片
    async def mobile_cards(self, entity: str | None = None) -> list[dict]:
        rows = await self.mobile_card_repo.find_all(entity=entity)
        return serialize_list(rows)

    @transactional
    async def save_mobile_card(self, payload: Mapping[str, Any]) -> dict:
        entity = str(required(payload, "entity", "业务对象"))
        rows = await self.mobile_card_repo.find_all(entity=entity)
        row = rows[0] if rows else MobileCardConfig(tenant_id=self.tenant_id, entity=entity)
        if not rows:
            self.session.add(row)
        row.fields = get(payload, "fields")
        row.actions = get(payload, "actions")
        row.style = get(payload, "style")
        await self.session.flush()
        return serialize_row(row)

    # ------------------------------------------------------------ 编码规则
    async def number_rules(self) -> list[dict]:
        rows = await self.number_rule_repo.find_all(order_by="rule_key")
        existing = {row.rule_key for row in rows}
        items = serialize_list(rows)
        for key, default in DEFAULT_RULES.items():
            if key in existing:
                continue
            items.append({
                "ruleKey": key,
                "prefix": default.prefix,
                "datePattern": default.date_pattern,
                "digits": default.digits,
                "resetCycle": default.reset_cycle,
                "sample": preview_no(default.prefix, default.date_pattern, default.digits,
                                      default.separator),
                "inherited": True,
            })
        return items

    @transactional
    async def save_number_rule(self, payload: Mapping[str, Any]) -> dict:
        rule_key = str(required(payload, "ruleKey", "规则标识"))
        row = await self.number_rule_repo.find_one(rule_key=rule_key)
        if row is None:
            row = NumberRule(tenant_id=self.tenant_id, rule_key=rule_key)
            self.session.add(row)
        row.name = str(get(payload, "name", rule_key))
        row.entity = str(get(payload, "entity") or rule_key)
        row.prefix = str(get(payload, "prefix", ""))
        row.separator = str(get(payload, "separator", ""))
        row.date_pattern = str(get(payload, "datePattern", "yyyyMMdd"))
        row.digits = int(get(payload, "digits", 4))
        row.reset_cycle = str(get(payload, "resetCycle", "DAY"))
        row.sample = preview_no(row.prefix, row.date_pattern, row.digits, row.separator)
        row.status = str(get(payload, "status", "ACTIVE"))
        await self.session.flush()
        return serialize_row(row)

    async def preview_number(self, rule_key: str) -> dict:
        return await self.numbering.preview(rule_key)

    async def batch_delete_fields(self, payload: Mapping[str, Any]) -> dict:
        ids = as_id_list(get(payload, "ids"))
        success: list[int] = []
        failed: list[dict] = []
        for field_id in ids:
            try:
                await self.delete_custom_field(field_id)
                success.append(field_id)
            except AppError as exc:
                failed.append({"id": field_id, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}


__all__ = ["ConfigService"]
