"""自定义字段服务：值读写、元数据聚合（F-PLT-009 / BR-PLT-097）。

存储模型（三件套）：

* ``custom_field``        —— 字段**定义**（元数据，租户级）
* ``custom_field_value``  —— 字段**值**（EAV，一行一值，**真相源**）
* ``<主表>.cf_ext``       —— 值的 **JSON 投影**（加速层，双写、读优先）

本模块只做「怎么读写」，不关心「怎么存」——真正落库交给
:class:`~app.services.field_storage_service.FieldStorageService`，这样分层
（HOT/WARM/COLD）的调整不会影响业务调用方。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Mapping, Sequence

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, SmallInteger, select

from app.core.errors import AppError, ErrorCode
from app.models.config import CustomField, CustomFieldValue, FieldStorageMeta, FormLayout
from app.schemas.serializer import INTERNAL_COLUMNS, to_camel
from app.services import cf_registry
from app.services.base import BaseService
from app.services.field_storage_service import LAYER_LABELS, FieldStorageService, jsonable_value

#: 系统列中恒为只读的字段（与 CrudService.protected_fields 对齐）
PROTECTED_COLUMNS = frozenset(
    {
        "id",
        "tenant_id",
        "created_at",
        "updated_at",
        "created_by",
        "updated_by",
        "is_deleted",
        "deleted_at",
        "deleted_by",
        "version",
    }
)

#: 整型列名前缀为 is_ 时按布尔展示（与 serializer.BOOLEAN_COLUMNS 思路一致）
BOOL_PREFIXES = ("is_", "has_")


@lru_cache(maxsize=1)
def _system_labels() -> dict[str, str]:
    """复用报表设计器的中文字段名字典（延迟导入打破 crud → custom_field → report_def 环）。"""
    from app.services.report_def_service import FIELD_LABELS

    return FIELD_LABELS


def column_type_name(column: Any) -> str:
    """SQLAlchemy 列类型 → 前端控件类型。"""
    ctype = column.type
    if isinstance(ctype, DateTime):
        return "DATETIME"
    if isinstance(ctype, Date):
        return "DATE"
    if isinstance(ctype, Boolean):
        return "BOOL"
    if isinstance(ctype, Numeric):
        return "MONEY"
    if isinstance(ctype, SmallInteger):
        return "BOOL" if (column.name or "").startswith(BOOL_PREFIXES) else "NUMBER"
    if isinstance(ctype, Integer):
        return "NUMBER"
    return "TEXT"


def _option_values(field: CustomField) -> list[Any]:
    """把 ``options`` 归一成 ``[{value,label}]``；兼容 ``["A"]`` 与 ``[{value,label}]``。"""
    raw = field.options
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, Mapping):
            value = item.get("value", item.get("code"))
            if value is None:
                continue
            result.append({"value": value, "label": str(item.get("label") or value)})
        elif item is not None:
            result.append({"value": item, "label": str(item)})
    return result


class CustomFieldService(BaseService):
    """自定义字段的读写与元数据聚合。"""

    def __init__(self, session) -> None:
        super().__init__(session)
        self.storage = FieldStorageService(session)

    # ------------------------------------------------------------------ 定义
    async def defs(self, entity: str, *, enabled_only: bool = True) -> list[CustomField]:
        stmt = select(CustomField).where(
            CustomField.tenant_id == self.tenant_id,
            CustomField.entity == entity,
            CustomField.is_deleted == 0,
        )
        if enabled_only:
            stmt = stmt.where(CustomField.enabled == 1)
        rows = await self.session.execute(
            stmt.order_by(CustomField.sort_no, CustomField.id)
        )
        return list(rows.scalars())

    async def def_map(self, entity: str, *, enabled_only: bool = True) -> dict[str, CustomField]:
        return {field.field_key: field for field in await self.defs(entity, enabled_only=enabled_only)}

    # ------------------------------------------------------------------ 读
    async def read(self, entity: str, biz_id: int) -> dict[str, Any]:
        values = await self.read_many(entity, [biz_id])
        return values.get(int(biz_id), {})

    async def read_many(self, entity: str, biz_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """批量读：优先 ``cf_ext`` 投影，缺失回退 EAV；最多两条 SQL，禁止 N+1。"""
        ids = sorted({int(item) for item in biz_ids if item})
        if not ids:
            return {}
        model = cf_registry.model_of(entity)
        result: dict[int, dict[str, Any]] = {}
        missing: list[int] = list(ids)

        if model is not None and hasattr(model, "cf_ext"):
            stmt = select(model.id, model.cf_ext).where(
                model.id.in_(ids), model.tenant_id == self.tenant_id
            )
            if hasattr(model, "is_deleted"):
                stmt = stmt.where(model.is_deleted == 0)
            rows = (await self.session.execute(stmt)).all()
            projection: set[int] = set()
            for pk, ext in rows:
                if isinstance(ext, dict) and ext:
                    result[int(pk)] = dict(ext)
                    projection.add(int(pk))
            missing = [item for item in ids if item not in projection]

        if missing:
            values = await self.storage.values_bulk(entity, missing)
            if values:
                # 回退路径也按字段类型还原（EAV 存的是文本化数字/布尔），
                # 否则同一个字段在「投影命中」与「回退」两种情况形状不同。
                types = {
                    key: field.field_type
                    for key, field in (await self.def_map(entity)).items()
                }
                for pk, payload in values.items():
                    normalized: dict[str, Any] = {}
                    for key, raw in payload.items():
                        typed = jsonable_value(raw, types.get(key))
                        if typed is not None:
                            normalized[key] = typed
                    result.setdefault(pk, {}).update(normalized)
        return result

    # ------------------------------------------------------------------ 写
    async def write(
        self,
        entity: str,
        biz_id: int,
        values: Mapping[str, Any],
        *,
        enforce_required: bool = False,
    ) -> list[str]:
        """写入自定义字段值：校验 → 落 EAV → 重算 ``cf_ext`` 投影。

        ``values`` 的键为 **camelCase**（与前端一致），落库时转成 snake_case。
        ``enforce_required=True`` 用于新建场景：必填字段缺值直接 40001。
        """
        if not isinstance(values, Mapping):
            raise AppError(
                ErrorCode.VALIDATION,
                "customFields 必须为对象",
                detail={"field": "customFields"},
            )
        fields = await self.def_map(entity)
        if not fields and values:
            # 实体没配过字段却传了值：明确报错，不再静默丢弃
            raise AppError(
                ErrorCode.VALIDATION,
                f"{cf_registry.label_of(entity) or entity} 未配置自定义字段",
                detail={"entity": entity, "fields": sorted(values)},
            )

        payload: dict[str, Any] = {}
        unknown: list[str] = []
        for raw_key, raw_value in values.items():
            key = _normalize_key(raw_key)
            field = fields.get(key)
            if field is None:
                unknown.append(str(raw_key))
                continue
            payload[key] = self._coerce(field, raw_value)
        if unknown:
            raise AppError(
                ErrorCode.VALIDATION,
                f"未知自定义字段：{'、'.join(sorted(unknown))}",
                detail={"entity": entity, "fields": sorted(unknown)},
                errors=[{"field": name, "message": "字段不存在"} for name in sorted(unknown)],
            )

        # 必填校验必须在「空对象直接返回」之前：新建时即使一个值都没填，
        # 也要把 required 字段挡下来。
        if enforce_required:
            missing = [
                field
                for field in fields.values()
                if field.required and payload.get(field.field_key) in (None, "", [])
            ]
            if missing:
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"缺少必填参数：{'、'.join(field.label or field.field_key for field in missing)}",
                    detail={"fields": [field.field_key for field in missing]},
                    errors=[
                        {"field": field.field_key, "message": "必填"} for field in missing
                    ],
                )

        if not payload:
            # 显式提交空对象 = 清空该记录的全部自定义值（表单把最后一个字段
            # 也清空后提交就是这种形态），不能当成「什么都没发生」。
            await self.storage.clear_values(entity, biz_id)
            return []

        await self.storage.save_values(entity, biz_id, {"values": payload})
        return sorted(payload)

    async def clear(self, entity: str, biz_id: int) -> None:
        """删除主记录时清理其自定义字段值（同时清空投影列）。"""
        await self.storage.clear_values(entity, biz_id)

    # ------------------------------------------------------------------ 校验
    def _coerce(self, field: CustomField, value: Any) -> Any:
        key = field.field_key
        label = field.label or key
        if value is None:
            return None
        ftype = (field.field_type or "TEXT").upper()
        if isinstance(value, str):
            value = value.strip()
            if value == "":
                return None
        if ftype in ("NUMBER", "MONEY"):
            try:
                return str(Decimal(str(value)))
            except (InvalidOperation, ValueError) as exc:
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"「{label}」必须是数字",
                    detail={"field": to_camel(key)},
                    errors=[{"field": to_camel(key), "message": "数字格式不正确"}],
                ) from exc
        if ftype == "BOOL":
            if isinstance(value, bool):
                return 1 if value else 0
            text = str(value).lower()
            if text in ("1", "true", "yes", "y", "是"):
                return 1
            if text in ("0", "false", "no", "n", "否"):
                return 0
            raise AppError(
                ErrorCode.VALIDATION,
                f"「{label}」必须是布尔值",
                detail={"field": to_camel(key)},
            )
        if ftype == "SELECT":
            options = {str(item["value"]) for item in _option_values(field)}
            if options and str(value) not in options:
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"「{label}」的取值不在候选项内",
                    detail={"field": to_camel(key), "value": value, "options": sorted(options)},
                )
            return value
        if ftype == "MULTI":
            if not isinstance(value, (list, tuple)):
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"「{label}」必须是多选数组",
                    detail={"field": to_camel(key)},
                )
            options = {str(item["value"]) for item in _option_values(field)}
            items = [item for item in value if item not in (None, "")]
            if options:
                invalid = [item for item in items if str(item) not in options]
                if invalid:
                    raise AppError(
                        ErrorCode.VALIDATION,
                        f"「{label}」存在无效候选项",
                        detail={"field": to_camel(key), "values": invalid},
                    )
            return items
        if ftype == "DATE":
            from app.services.base import parse_date

            try:
                return parse_date(value, label).isoformat()
            except AppError:
                raise
            except Exception as exc:  # noqa: BLE001 - 兜底成 40001 而不是 500
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"「{label}」不是合法日期",
                    detail={"field": to_camel(key)},
                ) from exc
        return value

    # ------------------------------------------------------------------ 元数据
    async def meta(self, entity: str) -> dict[str, Any]:
        """给前端的**单实体完整表单契约**：系统列 + 自定义列 + 布局 + 权限交集。

        前端拿到这一份就够渲染列表/表单，不必再串 4~5 个配置接口。
        """
        model = cf_registry.model_of(entity)
        if model is None:
            raise AppError(
                ErrorCode.NOT_FOUND,
                f"业务对象「{entity}」不支持自定义字段",
                detail={"field": "entity", "value": entity},
            )
        ctx = self.ctx
        hidden = ctx.hidden_fields(entity)
        readonly = ctx.readonly_fields(entity)
        labels = _system_labels()

        fields: list[dict[str, Any]] = []
        for column in model.__table__.columns:
            if column.name in INTERNAL_COLUMNS:
                continue
            key = to_camel(column.name)
            fields.append(
                {
                    "key": key,
                    "column": column.name,
                    "label": labels.get(column.name, key),
                    "type": column_type_name(column),
                    "source": "system",
                    "required": (not column.nullable)
                    and column.default is None
                    and column.server_default is None
                    and not column.primary_key
                    and column.name not in PROTECTED_COLUMNS,
                    "readOnly": key in readonly or column.name in PROTECTED_COLUMNS,
                    "hidden": key in hidden,
                    "options": None,
                    "defaultValue": None,
                    "sortNo": 0,
                    "reportable": True,
                    "searchable": True,
                    "layer": None,
                    "layerLabel": None,
                }
            )

        metas = await self._meta_map(entity)
        for field in await self.defs(entity):
            # 自定义字段的 key 直接用 field_key（写入/回读的键一致，不做 camel 转换）
            key = field.field_key
            camel_key = to_camel(field.field_key)
            layer = (metas.get(field.field_key).layer if metas.get(field.field_key) else None) or field.layer
            fields.append(
                {
                    "key": key,
                    "column": None,
                    "fieldKey": field.field_key,
                    "label": field.label,
                    "type": (field.field_type or "TEXT").upper(),
                    "source": "custom",
                    "required": bool(field.required),
                    "readOnly": camel_key in readonly,
                    "hidden": camel_key in hidden,
                    "options": _option_values(field),
                    "defaultValue": field.default_value,
                    "sortNo": int(field.sort_no or 0),
                    "reportable": bool(field.reportable),
                    "searchable": bool(field.searchable),
                    "layer": layer,
                    "layerLabel": LAYER_LABELS.get(layer, layer),
                }
            )

        layouts = await self._layouts(entity)
        return {
            "entity": entity,
            "label": cf_registry.label_of(entity),
            "keyColumn": "id",
            "fields": fields,
            "customFieldKeys": [field.field_key for field in await self.defs(entity)],
            "groups": layouts,
            "version": self._version_token(fields, layouts),
        }

    async def _meta_map(self, entity: str) -> dict[str, FieldStorageMeta]:
        rows = await self.session.execute(
            select(FieldStorageMeta).where(
                FieldStorageMeta.tenant_id == self.tenant_id,
                FieldStorageMeta.entity == entity,
            )
        )
        return {row.field_key: row for row in rows.scalars()}

    async def _layouts(self, entity: str) -> list[dict[str, Any]]:
        """表单布局：``layout`` 为 ``[{title, fields:[key...]}]``，无配置时返回空列表。

        注意 ``form_layout`` 没有软删列（配置类表用物理删除/覆盖写），不能按 ``is_deleted`` 过滤。
        """
        rows = await self.session.execute(
            select(FormLayout)
            .where(
                FormLayout.tenant_id == self.tenant_id,
                FormLayout.entity == entity,
            )
            .order_by(FormLayout.is_default.desc(), FormLayout.id)
        )
        result: list[dict[str, Any]] = []
        for row in rows.scalars():
            result.append(
                {
                    "id": row.id,
                    "entity": row.entity,
                    "scene": row.scene,
                    "name": row.name,
                    "isDefault": bool(row.is_default),
                    "layout": row.layout or [],
                }
            )
        return result

    @staticmethod
    def _version_token(fields: Sequence[Mapping[str, Any]], layouts: Sequence[Mapping[str, Any]]) -> str:
        """轻量 ETag：字段数与布局指纹，变化即可让前端缓存失效。"""
        fingerprint = "|".join(
            f"{item.get('key')}:{item.get('type')}:{int(bool(item.get('required')))}"
            for item in fields
        )
        return f"{len(fields)}-{len(layouts)}-{abs(hash(fingerprint)) & 0xFFFFFFFF:08x}"


def _normalize_key(raw: Any) -> str:
    """前端可能传 camelCase 或 snake_case，统一成落库用的 snake_case。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    from app.schemas.serializer import to_snake

    return to_snake(text)


__all__ = ["CustomFieldService", "column_type_name", "PROTECTED_COLUMNS"]
