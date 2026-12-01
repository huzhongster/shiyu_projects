"""仓储基类：租户隔离、软删除、乐观锁、通用分页查询。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import get_ctx
from app.core.errors import AppError, ErrorCode, conflict_version, not_found
from app.models.base import now
from app.models.config import CustomField
from app.repositories.cf_query import cf_field_types, cf_searchable_keys, is_cf_param
from app.repositories.query import (
    PageResult,
    SearchSpec,
    apply_sort,
    build_conditions,
    combine,
    fetch_page,
    keyword_condition,
    not_deleted,
    pagination,
)


class BaseRepository:
    """所有仓储的父类。

    约定：仓储只做数据访问，不提交事务（提交由 service 的事务装饰器负责）。
    """

    model: type
    spec: SearchSpec
    entity: str = ""          # 用于错误信息与审计
    #: 是否支持软删除；流水类实体置 False（走物理删除）
    soft_delete_enabled: bool = True
    tenant_scoped: bool = True
    #: 是否参与「数据范围」裁剪。基础资料（单位/产品/客户……）是租户内共享的
    #: 主数据，置为 False；只有业务单据（工单/报工/不良……）才按人/部门裁剪。
    data_scoped: bool = True

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ 基础
    @property
    def tenant_id(self) -> int | None:
        return get_ctx().tenant_id

    def query(self, *, include_deleted: bool = False, with_tenant: bool = True) -> Select:
        stmt = select(self.model)
        if with_tenant and self.tenant_scoped and hasattr(self.model, "tenant_id"):
            stmt = stmt.where(self.model.tenant_id == self.tenant_id)
        if self.soft_delete_enabled and not include_deleted:
            clause = not_deleted(self.model)
            if clause is not None:
                stmt = stmt.where(clause)
        return stmt

    #: ``SELF`` 数据范围（``scope.userIds``）收窄时使用的列。默认 ``created_by``；
    #: 业务单据应在子类覆盖成真正的责任人列，例如报工单用 ``reporter_user_id``、
    #: 工单用 ``owner_user_id``——否则「代录」的单据（created_by 是别人或 NULL）
    #: 会从本人的列表里整批消失。
    scope_user_column: str = "created_by"

    def _apply_scope(self, stmt: Select, scope: Mapping[str, Any] | None) -> Select:
        if not scope or not self.data_scoped:
            return stmt
        dept_ids = scope.get("deptIds")
        if dept_ids and hasattr(self.model, "dept_id"):
            stmt = stmt.where(self.model.dept_id.in_(list(dept_ids)))
        user_ids = scope.get("userIds")
        user_column = getattr(self.model, self.scope_user_column, None)
        if user_ids and user_column is not None:
            stmt = stmt.where(user_column.in_(list(user_ids)))
        return stmt

    # ------------------------------------------------------------------ 单条
    async def get_by_id(
        self,
        pk: int,
        *,
        include_deleted: bool = False,
        for_update: bool = False,
    ) -> Any | None:
        # 超出 SQLite BIGINT 范围的入参直接视为不存在，避免驱动抛 OverflowError
        if isinstance(pk, int) and not (-(2**63) < pk < 2**63):
            return None
        stmt = self.query(include_deleted=include_deleted).where(self.model.id == pk)
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalars().first()

    async def require(
        self,
        pk: int,
        *,
        include_deleted: bool = False,
        for_update: bool = False,
        message: str | None = None,
    ) -> Any:
        obj = await self.get_by_id(pk, include_deleted=include_deleted, for_update=for_update)
        if obj is None:
            raise not_found(message or f"{self.entity or self.model.__name__}不存在")
        return obj

    async def find_one(self, **filters: Any) -> Any | None:
        stmt = self.query()
        for key, value in filters.items():
            stmt = stmt.where(getattr(self.model, key) == value)
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def find_all(
        self,
        *,
        limit: int | None = None,
        order_by: str | None = None,
        **filters: Any,
    ) -> list[Any]:
        stmt = self.query()
        for key, value in filters.items():
            if value is None:  # 过滤条件为空表示不过滤（而不是 IS NULL）
                continue
            stmt = stmt.where(getattr(self.model, key) == value)
        if order_by:
            column = getattr(self.model, order_by.lstrip("-"))
            stmt = stmt.order_by(column.desc() if order_by.startswith("-") else column.asc())
        if limit:
            stmt = stmt.limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())

    async def exists(self, **filters: Any) -> bool:
        stmt = self.query().with_only_columns(self.model.id)
        for key, value in filters.items():
            stmt = stmt.where(getattr(self.model, key) == value)
        return (await self.session.execute(stmt.limit(1))).first() is not None

    async def count(self, **filters: Any) -> int:
        stmt = self.query().with_only_columns(func.count(self.model.id))
        for key, value in filters.items():
            stmt = stmt.where(getattr(self.model, key) == value)
        return int((await self.session.execute(stmt)).scalar() or 0)

    # ------------------------------------------------------------------ 列表
    async def _cf_query_context(
        self, params: Mapping[str, Any]
    ) -> tuple[Mapping[str, str] | None, Sequence[str]]:
        """解析自定义字段检索上下文：``(字段类型映射, 可检索字段)``。

        只有请求里出现 ``cf.*`` 或非空 ``keyword`` 时才查一次字段定义表，
        普通列表请求保持零额外查询。模型没有 ``cf_ext`` 投影时：
        - 有 ``cf.*``：返回空映射，按「未知筛选项一律忽略」的契约跳过；
        - 只有关键词：返回 ``None``，保持原有白名单检索行为。
        """
        has_cf = any(is_cf_param(str(key)) for key in params)
        keyword = params.get("keyword") or params.get("q")
        has_keyword = isinstance(keyword, str) and bool(keyword.strip())
        if not has_cf and not has_keyword:
            return None, ()
        if not hasattr(self.model, "cf_ext"):
            return ({}, ()) if has_cf else (None, ())
        stmt = select(
            CustomField.field_key,
            CustomField.field_type,
            CustomField.searchable,
        ).where(
            CustomField.is_deleted == 0,
            CustomField.enabled == 1,
            CustomField.entity == getattr(self.model, "__tablename__", ""),
        )
        if self.tenant_scoped:
            stmt = stmt.where(CustomField.tenant_id == self.tenant_id)
        rows = (await self.session.execute(stmt)).all()
        return cf_field_types(rows), cf_searchable_keys(rows)

    def build_search_stmt(
        self,
        params: Mapping[str, Any],
        *,
        scope: Mapping[str, Any] | None = None,
        include_deleted: bool = False,
        cf_fields: Mapping[str, str] | None = None,
        cf_searchable: Sequence[str] = (),
    ) -> Select:
        stmt = self.query(include_deleted=include_deleted)
        conditions = build_conditions(self.spec, params, cf_fields=cf_fields)
        keyword = params.get("keyword") or params.get("q")
        keyword_clause = (
            keyword_condition(self.spec, keyword, cf_searchable=cf_searchable)
            if isinstance(keyword, str)
            else None
        )
        stmt = stmt.where(*conditions)
        if keyword_clause is not None:
            stmt = stmt.where(keyword_clause)
        stmt = self._apply_scope(stmt, scope)
        return apply_sort(stmt, self.spec, params.get("sort") if isinstance(params.get("sort"), str) else None)

    async def paginate(
        self,
        params: Mapping[str, Any],
        *,
        scope: Mapping[str, Any] | None = None,
        include_deleted: bool = False,
        cf_fields: Mapping[str, str] | None = None,
        cf_searchable: Sequence[str] = (),
    ) -> PageResult:
        if cf_fields is None:
            cf_fields, cf_searchable = await self._cf_query_context(params)
        page, page_size = pagination(params)
        stmt = self.build_search_stmt(
            params,
            scope=scope,
            include_deleted=include_deleted,
            cf_fields=cf_fields,
            cf_searchable=cf_searchable,
        )
        return await fetch_page(self.session, stmt, page=page, page_size=page_size)

    # ------------------------------------------------------------------ 写入
    def new(self, **values: Any) -> Any:
        ctx = get_ctx()
        if self.tenant_scoped and hasattr(self.model, "tenant_id") and "tenant_id" not in values:
            values["tenant_id"] = ctx.tenant_id
        if hasattr(self.model, "created_by") and "created_by" not in values:
            values["created_by"] = ctx.user_id
        if hasattr(self.model, "updated_by") and "updated_by" not in values:
            values["updated_by"] = ctx.user_id
        obj = self.model(**values)
        self.session.add(obj)
        return obj

    def add(self, obj: Any) -> Any:
        self.session.add(obj)
        return obj

    async def flush(self) -> None:
        await self.session.flush()

    async def update_versioned(
        self,
        obj: Any,
        values: Mapping[str, Any],
        expected_version: int | None = None,
        *,
        allow_empty: bool = False,
    ) -> Any:
        """乐观锁更新：``WHERE id = ? AND version = ?``；未命中 → ``40902``。

        会话禁用 autoflush，因此这里必须先 flush：否则调用方对 ORM 属性的就地
        修改（如 ``user.password_hash = ...``）会被随后的 ``refresh`` 丢弃。
        """
        await self.session.flush()
        payload = {k: v for k, v in values.items()}
        if not payload and not allow_empty:
            raise AppError(ErrorCode.VALIDATION, "没有需要更新的字段")
        current_version = expected_version if expected_version is not None else getattr(obj, "version", None)
        payload["updated_at"] = now()
        payload["updated_by"] = get_ctx().user_id
        if hasattr(obj, "version"):
            payload["version"] = (current_version or getattr(obj, "version", 1)) + 1

        stmt = update(self.model).where(self.model.id == obj.id)
        if hasattr(obj, "version") and current_version is not None:
            stmt = stmt.where(self.model.version == current_version)
        result = await self.session.execute(stmt.values(**payload))
        if result.rowcount == 0:
            latest = await self.get_by_id(obj.id, include_deleted=True)
            raise conflict_version(
                getattr(latest, "version", None) if latest is not None else None,
                current_version,
            )
        await self.session.refresh(obj)
        return obj

    def set_fields(self, obj: Any, values: Mapping[str, Any]) -> Any:
        for key, value in values.items():
            if hasattr(obj, key):
                setattr(obj, key, value)
        if hasattr(obj, "updated_at"):
            obj.updated_at = now()
        if hasattr(obj, "updated_by"):
            obj.updated_by = get_ctx().user_id
        if hasattr(obj, "version"):
            obj.version = int(obj.version or 0) + 1
        return obj

    async def soft_delete(self, obj: Any) -> None:
        await self.session.flush()  # 先落盘调用方的就地修改，refresh 才不会回滚它们
        if not hasattr(self.model, "is_deleted"):  # 流水类不支持软删
            await self.hard_delete(obj)
            return
        ctx = get_ctx()
        values: dict[str, Any] = {"is_deleted": 1}
        # 部分实体（如工资调整单）只带 is_deleted，没有审计列
        if hasattr(self.model, "deleted_at"):
            values["deleted_at"] = now()
        if hasattr(self.model, "deleted_by"):
            values["deleted_by"] = ctx.user_id
        if hasattr(obj, "version"):
            values["version"] = int(obj.version or 0) + 1
        await self.session.execute(
            update(self.model).where(self.model.id == obj.id).values(**values)
        )
        await self.session.refresh(obj)

    async def hard_delete(self, obj: Any) -> None:
        await self.session.execute(delete(self.model).where(self.model.id == obj.id))

    async def bulk_update(self, ids: Sequence[int], values: Mapping[str, Any]) -> int:
        if not ids:
            return 0
        result = await self.session.execute(
            update(self.model).where(self.model.id.in_(list(ids))).values(**values)
        )
        return int(result.rowcount or 0)

    # ------------------------------------------------------------------ 工具
    async def max_int(self, column_name: str) -> int:
        column = getattr(self.model, column_name)
        return int((await self.session.execute(select(func.max(column)))).scalar() or 0)

    async def distinct_values(self, column_name: str, limit: int = 200) -> list[Any]:
        column = getattr(self.model, column_name)
        stmt = self.query().with_only_columns(column).distinct().limit(limit)
        return [row[0] for row in (await self.session.execute(stmt)).all() if row[0] is not None]


def today() -> dt.date:
    return dt.date.today()


def month_of(date: dt.date) -> str:
    return f"{date.year:04d}-{date.month:02d}"


__all__ = ["BaseRepository", "today", "month_of", "Iterable"]
