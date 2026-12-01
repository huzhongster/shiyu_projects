"""ORM → API 字典序列化（camelCase、Decimal 字符串、ISO 时间）。

契约见 ``docs/02_接口总览与规范.md`` §三：
- 字段一律 **camelCase**；
- 金额/数量 **字符串** 保留列定义的 scale；
- 时间 **ISO8601 带时区偏移**。
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from enum import Enum
from typing import Any, Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import Boolean, Date, DateTime, Numeric, SmallInteger, Time
from sqlalchemy import inspect as sa_inspect

from app.core.config import settings
from app.core.context import get_ctx

_CAMEL_CACHE: dict[str, str] = {}

#: 内部存储列：不参与对外序列化（自定义字段统一以 ``customFields`` 下发）
INTERNAL_COLUMNS = frozenset({"cf_ext"})

#: 库里用 TINYINT(0/1) 存、但接口契约要求布尔类型的列名（snake_case）
BOOLEAN_COLUMNS = frozenset(
    {
        "enabled",
        "required",
        "revoked",
        "locked",
        "effective",
        "second_level",
        "is_builtin",
        "is_admin",
        "is_read",
        "is_delayed",
        "is_last",
        "is_key",
        "is_default",
        "is_shared",
    }
)


def as_boolean(key: str, column_type: Any, value: Any) -> bool | None:
    """开关列统一输出 JSON 布尔（None 保持 None）。"""
    if value is None:
        return None
    if key.startswith("is_") or key in BOOLEAN_COLUMNS:
        return bool(value)
    return None


def to_camel(name: str) -> str:
    cached = _CAMEL_CACHE.get(name)
    if cached is not None:
        return cached
    if "_" not in name:
        result = name
    else:
        head, *rest = name.split("_")
        result = head + "".join(part[:1].upper() + part[1:] for part in rest if part)
    _CAMEL_CACHE[name] = result
    return result


def to_snake(name: str) -> str:
    out = [name[0].lower()]
    for ch in name[1:]:
        if ch.isupper():
            out.append("_")
            out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def tz() -> ZoneInfo:
    return ZoneInfo(get_ctx().timezone or settings.default_timezone)


def fmt_datetime(value: dt.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=tz())
    return value.isoformat(timespec="seconds")


def fmt_date(value: dt.date) -> str:
    return value.isoformat()


def fmt_decimal(value: Decimal, scale: int | None) -> str:
    if scale is None:
        return format(value.normalize(), "f") if value == value.to_integral() else str(value)
    quant = Decimal(1).scaleb(-scale)
    return format(Decimal(value).quantize(quant), "f")


def _scale_of(column_type: Any) -> int | None:
    return getattr(column_type, "scale", None)


def serialize_value(value: Any, column_type: Any = None) -> Any:
    if value is None:
        return None
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return fmt_decimal(value, _scale_of(column_type))
    if isinstance(value, dt.datetime):
        return fmt_datetime(value)
    if isinstance(value, dt.date):
        return fmt_date(value)
    if isinstance(value, dt.time):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [serialize_value(v) for v in value]
    if isinstance(value, dict):
        return {to_camel(k): serialize_value(v) for k, v in value.items()}
    return value


def serialize_row(obj: Any, *, extra: dict[str, Any] | None = None, hidden: Iterable[str] = ()) -> dict[str, Any]:
    """把单个 ORM 实例序列化为 camelCase 字典。

    ``hidden`` 为字段级权限中被隐藏的 **camelCase** 字段名；隐藏字段直接省略（不返回 null）。
    """
    hidden_set = set(hidden)
    data: dict[str, Any] = {}
    mapper = sa_inspect(obj).mapper
    for column in mapper.columns:
        key = column.key
        if key in INTERNAL_COLUMNS:
            # 内部存储列不直接暴露：自定义字段统一走 customFields 下发给前端
            continue
        camel = to_camel(key)
        if camel in hidden_set:
            continue
        value = getattr(obj, key, None)
        if isinstance(column.type, DateTime):
            data[camel] = fmt_datetime(value) if value else None
        elif isinstance(column.type, Date):
            data[camel] = fmt_date(value) if value else None
        elif isinstance(column.type, Time):
            data[camel] = value.isoformat() if value else None
        elif isinstance(column.type, Numeric) and value is not None:
            data[camel] = fmt_decimal(Decimal(value), _scale_of(column.type))
        elif isinstance(column.type, (SmallInteger, Boolean)) and (
            key.startswith("is_") or key in BOOLEAN_COLUMNS
        ):
            data[camel] = as_boolean(key, column.type, value)
        else:
            data[camel] = serialize_value(value)
    if extra:
        for key, value in extra.items():
            if key == "customFields" and isinstance(value, dict):
                # 自定义字段的键**必须保持原始 field_key**（`f_1` 经 camel 会变成 `f1`），
                # 只有值需要按类型序列化。
                data[key] = {sub: serialize_value(val) for sub, val in value.items()}
                continue
            data[to_camel(key)] = serialize_value(value)
    return data


def serialize_list(
    rows: Iterable[Any],
    *,
    extras: dict[int, dict[str, Any]] | None = None,
    hidden: Iterable[str] = (),
) -> list[dict[str, Any]]:
    hidden_set = set(hidden)
    out: list[dict[str, Any]] = []
    for row in rows:
        extra = (extras or {}).get(getattr(row, "id", -1))
        out.append(serialize_row(row, extra=extra, hidden=hidden_set))
    return out


def page_payload(
    items: list[dict[str, Any]],
    total: int,
    page: int,
    page_size: int,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "list": items,
        "total": total,
        "page": page,
        "pageSize": page_size,
        "totalPages": (total + page_size - 1) // page_size if page_size else 0,
    }
    if extra:
        payload.update(extra)
    return payload
