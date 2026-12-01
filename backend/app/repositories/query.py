"""通用查询构建：白名单筛选 / 排序 / 分页。

约定（``docs/02`` §四）：
- 分页参数 ``page``（1 起）、``pageSize``（默认 20，上限 200）；
- 深度分页保护：``page * pageSize > 100000`` → ``40012``；
- 未知筛选或排序字段 → ``40003``；
- 排序稳定：末尾自动追加 ``id`` 升序。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import (
    Boolean,
    ColumnElement,
    Date,
    DateTime,
    Numeric,
    Select,
    String,
    and_,
    func,
    not_,
    or_,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.repositories.cf_query import (
    cf_conditions,
    cf_keyword_clause,
    is_cf_param,
    split_cf_param,
)

IGNORED_PARAMS = {
    "page",
    "pageSize",
    "page_size",
    "sort",
    "order",
    "keyword",
    "q",
    "export",
    "format",
    "columns",
    "fields",
    "withCount",
}


@dataclass(slots=True)
class SearchSpec:
    """实体查询规格。

    ``filters``：请求参数名（camelCase） → 模型列名；
    ``sorts``：请求参数名 → 列名，未指定时仅允许出现于 filters/sorts 的键；
    ``keyword_columns``：``keyword`` 模糊匹配的列；
    ``date_columns``：可按天粒度过虑的列（``XxxStart``/``XxxEnd`` 做左闭右开）。
    """

    model: type
    filters: Mapping[str, str] = field(default_factory=dict)
    sorts: Mapping[str, str] = field(default_factory=dict)
    keyword_columns: Sequence[str] = ()
    default_sort: Sequence[str] = ("-id",)
    date_columns: Sequence[str] = ()
    searchable_text: bool = True

    # ------------------------------------------------------------------ 列解析
    def column(self, name: str) -> Any:
        return getattr(self.model, name, None)

    def resolve(self, key: str) -> str | None:
        return self.filters.get(key)


# --------------------------------------------------------------------------- 值转换
def _coerce(value: Any, column: Any) -> Any:
    if value is None:
        return None
    ctype = column.type if column is not None else None
    try:
        if isinstance(ctype, DateTime):
            if isinstance(value, dt.datetime):
                return value
            text = str(value)
            try:
                return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                return dt.datetime.strptime(text[:10], "%Y-%m-%d")
        if isinstance(ctype, Date):
            if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
                return value
            return dt.date.fromisoformat(str(value)[:10])
        if isinstance(ctype, Numeric):
            return Decimal(str(value))
        if isinstance(ctype, Boolean):
            return str(value).lower() in {"1", "true", "yes", "y"}
    except (ValueError, InvalidOperation) as exc:
        raise AppError(ErrorCode.VALIDATION, f"参数取值不合法：{value}") from exc
    if isinstance(ctype, String) or ctype is None:
        return str(value)
    return value


def _is_date_only(value: Any) -> bool:
    return isinstance(value, str) and len(value.strip()) <= 10


def _split(values: Any) -> list[Any]:
    if isinstance(values, (list, tuple, set)):
        items: list[Any] = []
        for v in values:
            if isinstance(v, str) and "," in v:
                items.extend(part for part in v.split(",") if part != "")
            else:
                items.append(v)
        return items
    if isinstance(values, str) and "," in values:
        return [part for part in values.split(",") if part != ""]
    return [values]


def build_conditions(
    spec: SearchSpec,
    params: Mapping[str, Any],
    *,
    cf_fields: Mapping[str, str] | None = None,
) -> list[ColumnElement]:
    """把请求参数翻译成 WHERE 条件。

    ``cf_fields`` 是该实体的自定义字段定义（``{field_key: FIELD_TYPE}``）：
    - 传 ``None`` 表示调用方没查定义，``cf.<key>`` 仍按「与字段类型无关」的方式构条件；
    - 传空字典/映射时，未声明的 ``cf.<key>`` 直接忽略（与未知筛选项契约一致）。
    """
    conditions: list[ColumnElement] = []
    for key, raw in params.items():
        if raw is None or raw == "":
            continue
        if key in IGNORED_PARAMS:
            continue
        if is_cf_param(key):
            parsed = split_cf_param(key, cf_fields or ())
            if parsed is None:
                continue
            field_key, op = parsed
            if cf_fields is not None and field_key not in cf_fields:
                continue
            conditions.extend(
                cf_conditions(
                    spec.model,
                    field_key,
                    op,
                    raw,
                    field_type=(cf_fields or {}).get(field_key),
                )
            )
            continue
        conditions.extend(_condition_for(spec, key, raw))
    return conditions


def _condition_for(spec: SearchSpec, key: str, raw: Any) -> list[ColumnElement]:
    # ---- 区间：XxxStart / XxxEnd ----
    for suffix, op in (("Start", "ge"), ("End", "lt"), ("Min", "ge"), ("Max", "le")):
        if key.endswith(suffix) and len(key) > len(suffix):
            base_key = key[: -len(suffix)]
            col_name = spec.resolve(base_key)
            if col_name is None:
                continue
            column = spec.column(col_name)
            if column is None:  # pragma: no cover - 规格配置错误
                raise AppError(ErrorCode.SORT_FIELD_INVALID, f"不支持的筛选字段：{base_key}")
            value = _coerce(raw, column)
            if suffix == "End" and _is_date_only(raw) and isinstance(column.type, DateTime):
                value = _coerce(raw, column) + dt.timedelta(days=1)
            return [column >= value] if op in {"ge"} else [column <= value]

    # ---- 排除：XxxNot ----
    if key.endswith("Not") and len(key) > 3:
        base_key = key[: -3]
        col_name = spec.resolve(base_key)
        if col_name:
            column = spec.column(col_name)
            values = [_coerce(v, column) for v in _split(raw)]
            return [column.notin_(values)]

    # ---- 前缀：XxxPrefix ----
    if key.endswith("Prefix") and len(key) > 6:
        base_key = key[: -6]
        col_name = spec.resolve(base_key)
        if col_name:
            column = spec.column(col_name)
            return [column.like(f"{raw}%")]

    col_name = spec.resolve(key)
    if col_name is not None:
        column = spec.column(col_name)
        if raw is True or str(raw).lower() in {"true"}:
            return [column.is_(True)]
        if raw is False or str(raw).lower() in {"false"}:
            return [column.is_(False)]
        items = _split(raw)
        if len(items) > 1 or isinstance(raw, (list, tuple, set)):
            values = [_coerce(v, column) for v in items]
            return [column.in_(values)]
        return [column == _coerce(raw, column)]

    # 顶层特殊筛选
    if key == "ids":
        ids = [int(v) for v in _split(raw)]
        return [spec.model.id.in_(ids)]
    if key == "excludeId":
        return [spec.model.id != int(raw)]
    if key == "hasDefect" and str(raw).lower() in {"true", "1"}:
        if hasattr(spec.model, "defect_qty"):
            return [spec.model.defect_qty > 0]
        return []
    if key.startswith("custom_"):
        return []  # 自定义字段筛选暂不透传

    # 契约：未知筛选字段一律忽略（不报错），避免前端新增筛选项即打挂接口
    return []


# --------------------------------------------------------------------------- 关键字
def keyword_condition(
    spec: SearchSpec,
    keyword: str | None,
    *,
    cf_searchable: Sequence[str] = (),
) -> ColumnElement | None:
    """``keyword`` 模糊匹配：白名单列 + 标记为「可筛选」的自定义字段值。"""
    if not keyword or not keyword.strip():
        return None
    like = f"%{keyword.strip()}%"
    clauses = []
    for name in spec.keyword_columns:
        column = spec.column(name)
        if column is not None:
            clauses.append(column.like(like))
    cf_clause = cf_keyword_clause(spec.model, cf_searchable, keyword)
    if cf_clause is not None:
        clauses.append(cf_clause)
    return or_(*clauses) if clauses else None


# --------------------------------------------------------------------------- 排序
def apply_sort(stmt: Select, spec: SearchSpec, sort_param: str | None) -> Select:
    order_clauses: list[Any] = []
    used: set[str] = set()
    raw_items = [item for item in (sort_param or "").split(",") if item.strip()]
    for item in raw_items:
        item = item.strip()
        descending = item.startswith("-")
        name = item[1:] if descending else item
        col_name = spec.sorts.get(name) or spec.resolve(name)
        if col_name is None:
            raise AppError(ErrorCode.SORT_FIELD_INVALID, f"不支持的排序字段：{name}", detail={"field": name})
        column = spec.column(col_name)
        if column is None:  # pragma: no cover
            raise AppError(ErrorCode.SORT_FIELD_INVALID, f"不支持的排序字段：{name}")
        order_clauses.append(column.desc() if descending else column.asc())
        used.add(col_name)

    if not order_clauses:
        for item in spec.default_sort:
            descending = item.startswith("-")
            name = item[1:] if descending else item
            column = spec.column(name)
            if column is None:
                continue
            order_clauses.append(column.desc() if descending else column.asc())
            used.add(name)

    # 稳定排序：同值时按主键升序
    if "id" not in used:
        order_clauses.append(spec.model.id.asc())
    return stmt.order_by(*order_clauses)


# --------------------------------------------------------------------------- 分页
def pagination(params: Mapping[str, Any]) -> tuple[int, int]:
    try:
        page = int(params.get("page") or 1)
        page_size = int(params.get("pageSize") or params.get("page_size") or settings.page_size_default)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.PAGE_INVALID) from exc
    if page < 1 or page_size < 1:
        raise AppError(ErrorCode.PAGE_INVALID)
    if page_size > settings.page_size_max:
        raise AppError(
            ErrorCode.VALIDATION,
            f"每页条数不能超过 {settings.page_size_max}",
            detail={"field": "pageSize", "max": settings.page_size_max},
        )
    if page * page_size > settings.deep_paging_limit:
        raise AppError(ErrorCode.TOO_MANY_ROWS, "数据量超限，请缩小筛选范围或改用导出")
    return page, page_size


async def count_of(session: AsyncSession, stmt: Select) -> int:
    subquery = stmt.order_by(None).subquery()
    total = await session.scalar(func.count().select().select_from(subquery))
    return int(total or 0)


@dataclass(slots=True)
class PageResult:
    items: list[Any]
    total: int
    page: int
    page_size: int

    @property
    def total_pages(self) -> int:
        return (self.total + self.page_size - 1) // self.page_size if self.page_size else 0


async def fetch_page(
    session: AsyncSession,
    stmt: Select,
    *,
    page: int,
    page_size: int,
    with_count: bool = True,
) -> PageResult:
    total = await count_of(session, stmt) if with_count else 0
    rows = (await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return PageResult(items=list(rows), total=total, page=page, page_size=page_size)


def combine(conditions: Iterable[ColumnElement]) -> ColumnElement | None:
    clauses = [c for c in conditions if c is not None]
    if not clauses:
        return None
    return and_(*clauses)


def not_deleted(model: Any) -> ColumnElement | None:
    if hasattr(model, "is_deleted"):
        return model.is_deleted == 0
    return None


def ensure_columns(model: Any, names: Iterable[str]) -> None:  # pragma: no cover - 开发期断言
    mapper = sa_inspect(model)
    for name in names:
        if name not in mapper.columns:
            raise RuntimeError(f"{model.__name__} 缺少列 {name}")
    return None


__all__ = [
    "SearchSpec",
    "build_conditions",
    "keyword_condition",
    "apply_sort",
    "pagination",
    "count_of",
    "fetch_page",
    "PageResult",
    "combine",
    "not_deleted",
    "not_",
]
