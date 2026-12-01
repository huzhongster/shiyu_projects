"""通用 CRUD 服务基类。

用于基础资料的「列表/详情/新增/修改/删除」四类标准操作，
特殊业务动作放在各域服务里。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, ClassVar, Iterable, Mapping, Sequence

from sqlalchemy import Date, DateTime

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.repositories.base import BaseRepository
from app.schemas.serializer import page_payload, serialize_list, serialize_row, to_camel, to_snake
from app.services.base import BaseService, get
from app.services.custom_field_service import CustomFieldService


class CrudService(BaseService):
    repo_class: ClassVar[type[BaseRepository]]
    entity: ClassVar[str] = ""
    #: 业务唯一键（camelCase，均唯一）
    unique_fields: ClassVar[tuple[str, ...]] = ()
    #: 允许写入的字段（camelCase）；为空表示按 payload 全量、跳过受保护字段
    writable_fields: ClassVar[tuple[str, ...] | None] = None
    protected_fields: ClassVar[tuple[str, ...]] = (
        "id",
        "tenantId",
        "createdAt",
        "updatedAt",
        "createdBy",
        "updatedBy",
        "isDeleted",
        "deletedAt",
        "deletedBy",
        "version",
    )

    def __init__(self, session) -> None:
        super().__init__(session)
        self.repo: BaseRepository = self.repo_class(session)

    # ------------------------------------------------------------------ 内部
    def _readonly_fields(self) -> set[str]:
        return self.ctx.readonly_fields(self.entity_key())

    def _fields(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        allowed = self.writable_fields
        readonly = self._readonly_fields()
        values: dict[str, Any] = {}
        for key, value in (payload or {}).items():
            camel = to_camel(key)
            if camel in self.protected_fields:
                continue
            if camel in readonly and value not in (None, "", []):
                raise AppError(
                    ErrorCode.FORBIDDEN_FIELD,
                    f"字段 {camel} 为只读，不允许修改",
                    detail={"field": camel},
                    errors=[{"field": camel, "message": "只读字段"}],
                )
            if allowed is not None and camel not in allowed:
                continue
            column = to_snake(camel)
            if column in self.repo.model.__table__.columns:
                values[column] = self._coerce(
                    self.repo.model.__table__.columns[column], value
                )
        return values

    @staticmethod
    def _coerce(column: Any, value: Any) -> Any:
        """把前端传来的 ISO 字符串转换成列期望的日期/时间对象。

        SQLite 驱动只接受 ``date``/``datetime`` 对象，直接写字符串会抛
        ``SQLite Date type only accepts Python date objects``（HTTP 500）；
        这里统一在入口处转换，日期格式非法时返回 40001 而不是 500。
        """
        if not isinstance(value, str) or not value.strip():
            return value
        text = value.strip()
        try:
            if isinstance(column.type, DateTime):
                return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
            if isinstance(column.type, Date):
                return dt.date.fromisoformat(text[:10])
        except ValueError as exc:
            raise AppError(
                ErrorCode.VALIDATION,
                f"字段「{to_camel(column.name)}」不是合法的日期时间格式",
                detail={"field": to_camel(column.name)},
                errors=[{"field": to_camel(column.name), "message": "日期格式不正确"}],
            ) from exc
        return value

    async def _check_unique(self, values: Mapping[str, Any], exclude_id: int | None = None) -> None:
        for camel in self.unique_fields:
            column = to_snake(camel)
            if column not in values or values[column] in (None, ""):
                continue
            stmt = self.repo.query().where(getattr(self.repo.model, column) == values[column])
            if exclude_id:
                stmt = stmt.where(self.repo.model.id != exclude_id)
            if (await self.session.execute(stmt.with_only_columns(self.repo.model.id).limit(1))).first():
                raise AppError(
                    ErrorCode.CODE_DUPLICATED,
                    f"{self.entity}「{values[column]}」已存在",
                    detail={"field": camel},
                )

    def _serialize(self, obj: Any, *, custom: dict[str, Any] | None = None) -> dict:
        data = serialize_row(obj, hidden=self.ctx.hidden_fields(self.entity_key()))
        if custom is not None:
            # 键直接使用自定义字段的 field_key（不转 camel）：`f_1` 这类带下划线+数字的
            # 标识经过 camel 往返会变成 `f1` 而丢失原义。
            data["customFields"] = dict(custom)
        return data

    # ------------------------------------------------------------------ 自定义字段
    def custom_fields(self) -> CustomFieldService:
        return CustomFieldService(self.session)

    @staticmethod
    def _custom_payload(payload: Mapping[str, Any]) -> dict[str, Any] | None:
        """取 ``payload.customFields``。

        ``None`` 表示「本次没提交自定义字段」——不触碰现有值；
        ``{}`` 表示提交了空对象，用于清空。顶层未知字段仍然忽略（零回归）。
        """
        if not isinstance(payload, Mapping):
            return None
        raw = payload.get("customFields")
        if raw is None:
            raw = payload.get("custom_fields")
        if raw is None:
            return None
        if not isinstance(raw, Mapping):
            raise AppError(
                ErrorCode.VALIDATION,
                "customFields 必须为对象",
                detail={"field": "customFields"},
            )
        return dict(raw)

    async def _apply_custom_fields(
        self,
        obj: Any,
        payload: Mapping[str, Any],
        *,
        enforce_required: bool = False,
    ) -> None:
        """把 payload 里的自定义字段值落库（未提交则跳过）。"""
        values = self._custom_payload(payload)
        if values is None:
            return
        await self.custom_fields().write(
            self.entity_key(), int(obj.id), values, enforce_required=enforce_required
        )

    async def _custom_values(self, pk: int) -> dict[str, Any]:
        return await self.custom_fields().read(self.entity_key(), int(pk))

    # ------------------------------------------------------------------ 必填校验
    def _required_columns(self) -> list[str]:
        """模型中「非空、无默认值、非主键、非受保护」的列即为必填列。

        这样新增接口在缺少字段时返回 40001，而不是让数据库抛
        ``NOT NULL constraint failed`` 变成 500。
        """
        protected = {to_snake(name) for name in self.protected_fields}
        required: list[str] = []
        for column in self.repo.model.__table__.columns:
            if column.primary_key or column.name in protected:
                continue
            if column.nullable:
                continue
            if column.default is not None or column.server_default is not None:
                continue
            required.append(column.name)
        return required

    def _require_columns(self, values: Mapping[str, Any],
                         columns: Sequence[str] | None = None) -> None:
        missing: list[str] = []
        for column in columns if columns is not None else self._required_columns():
            value = values.get(column)
            if value is None or (isinstance(value, str) and not value.strip()):
                missing.append(to_camel(column))
        if missing:
            raise AppError(
                ErrorCode.VALIDATION,
                f"缺少必填参数：{'、'.join(missing)}",
                detail={"fields": missing},
                errors=[{"field": name, "message": "必填"} for name in missing],
            )

    def entity_key(self) -> str:
        return getattr(self.repo.model, "__tablename__", self.entity)

    # ------------------------------------------------------------------ 标准操作
    async def list_page(self, params: Mapping[str, Any], *, extras: dict | None = None) -> dict:
        result = await self.repo.paginate(params, scope=self.data_scope())
        ids = [int(row.id) for row in result.items if getattr(row, "id", None)]
        custom = await self.custom_fields().read_many(self.entity_key(), ids) if ids else {}
        merged: dict[int, dict[str, Any]] = {key: dict(value) for key, value in (extras or {}).items()}
        for pk, values in custom.items():
            merged.setdefault(pk, {})["customFields"] = dict(values)
        return page_payload(
            serialize_list(
                result.items, extras=merged or None, hidden=self.ctx.hidden_fields(self.entity_key())
            ),
            result.total,
            result.page,
            result.page_size,
        )

    async def detail(self, pk: int) -> dict:
        obj = await self.repo.require(pk, message=f"{self.entity}不存在")
        return self._serialize(obj, custom=await self._custom_values(pk))

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        self._require_columns(values)
        await self._check_unique(values)
        obj = self.repo.new(**values)
        await self.session.flush()
        await self._apply_custom_fields(obj, payload, enforce_required=True)
        return self._serialize(obj, custom=await self._custom_values(obj.id))

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        obj = await self.repo.require(pk, message=f"{self.entity}不存在")
        values = self._fields(payload)
        await self._check_unique(values, exclude_id=pk)
        expected = get(payload, "version")
        if expected is not None:
            await self.repo.update_versioned(obj, values, int(expected))
        else:
            self.repo.set_fields(obj, values)
        await self.session.flush()
        await self._apply_custom_fields(obj, payload)
        return self._serialize(obj, custom=await self._custom_values(pk))

    @transactional
    async def delete(self, pk: int) -> dict:
        obj = await self.repo.require(pk, message=f"{self.entity}不存在")
        await self.guard_delete(pk)
        await self.repo.soft_delete(obj)
        await self.after_delete(pk)
        await self.custom_fields().clear(self.entity_key(), pk)
        return {"success": True, "id": pk}

    async def guard_delete(self, pk: int) -> None:
        """删除前置校验钩子（子类覆盖）：被引用、有库存等业务约束。

        放在钩子里而不是直接覆写 :meth:`delete`，是为了让「批量删除」也走同一套
        校验——否则前端全选批量删可以绕过单条删除的所有保护。
        钩子内**只做校验**，不要写数据，抛 ``AppError`` 即中止本次删除。
        """

    async def after_delete(self, pk: int) -> None:
        """删除后级联清理钩子（子类覆盖）：清理只属于该主记录的明细行。

        典型场景是 BOM 行、工艺路线工序这类「脱离主记录就没有意义」的子表：
        主记录软删之后子行若还在，会把工序等被引用对象永久锁死，前端看到
        「被工艺路线引用」却找不到那条路线。主记录本身仍然是软删，可审计。
        """

    @transactional
    async def batch_delete(self, ids: Sequence[int]) -> dict:
        success: list[int] = []
        failed: list[dict] = []
        for pk in ids:
            try:
                obj = await self.repo.require(pk, message=f"{self.entity}不存在")
                await self.guard_delete(pk)
                await self.repo.soft_delete(obj)
                await self.after_delete(pk)
                success.append(int(pk))
            except AppError as exc:
                failed.append({"id": pk, "code": int(exc.code), "message": exc.message})
        return {"success": success, "failed": failed}

    async def options(self, *, keyword: str | None = None, limit: int = 50) -> list[dict]:
        """下拉选项：id + 主显示名。"""
        rows = await self.repo.find_all(limit=limit)
        label_fields = ("name", "code", "account", "wo_no", "order_no", "batch_no", "serial_no")
        items: list[dict] = []
        for row in rows:
            label = next(
                (getattr(row, field) for field in label_fields if getattr(row, field, None)), str(row.id)
            )
            code = getattr(row, "code", None) or getattr(row, "wo_no", None)
            if keyword and keyword not in str(label) and keyword not in str(code or ""):
                continue
            items.append({"id": row.id, "label": label, "code": code})
        return items


def serialize_many(rows: Iterable[Any], extras: dict | None = None) -> list[dict]:
    return serialize_list(rows, extras=extras)


__all__ = ["CrudService", "serialize_many"]
