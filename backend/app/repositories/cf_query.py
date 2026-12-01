"""自定义字段检索条件（``cf.<field_key>``）。

PRD「自定义字段可搜索」的最后一环：列表接口既要支持
``?cf.grade=B`` 这类精确筛选，也要让 ``keyword`` 命中标记为「可筛选」的字段值。

为什么可以直接查 ``cf_ext``：自定义字段值虽然按分层存放在热列 / ``cf_ext`` /
EAV 行存值表里，但 ``cf_ext`` 是 EAV 的**全量投影**（写值时双写重算），
所以一个 JSON 索引表达式就能覆盖所有分层，不需要 join ``custom_field_value``。

取值细节（都是踩过的坑）：

* 文本/数字/日期统一 ``CAST(JSON_EXTRACT(...) AS VARCHAR)`` 后比较——SQLite 里
  JSON 数字 ``42`` 与字符串 ``'42'`` 直接比较是**不等**的；
* 布尔：JSON ``true`` 取出来是 ``1``，所以 ``true/false/是/否`` 先归一成 ``1/0``；
* MULTI：投影是 JSON 数组（``["A","B"]``），``Like`` 即可命中其中一个选项。

支持的算子（写在字段标识后面）：无（相等）、``Like``、``Not``、``In``、
``Min``、``Max``、``Empty``。
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Sequence

from sqlalchemy import ColumnElement, Numeric, String, cast, not_, or_

CF_PREFIX = "cf."

#: 字段标识白名单：只允许字母/数字/下划线，避免拼进 JSON 路径时出现意外
CF_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")

#: 支持的算子后缀，长后缀优先匹配（``Empty`` 不会吃掉 ``Min``）
CF_OPS: tuple[str, ...] = ("Empty", "Like", "Min", "Max", "Not", "In")

TRUE_WORDS = {"1", "true", "yes", "y", "是", "开", "启用"}
FALSE_WORDS = {"0", "false", "no", "n", "否", "关", "停用"}


def is_cf_param(key: Any) -> bool:
    """参数名是否是自定义字段筛选（``cf.xxx``）。"""
    return isinstance(key, str) and key.startswith(CF_PREFIX)


def split_cf_param(key: str, known: Iterable[str] = ()) -> tuple[str, str] | None:
    """拆成 ``(field_key, 算子)``；标识非法返回 ``None``。

    ``known`` 是已声明的字段标识集合：**先按整键匹配**，避免把
    ``cf.is_not`` 这类以算子名结尾的字段误拆。未命中再按后缀拆算子。
    """
    body = key[len(CF_PREFIX):]
    if not body:
        return None
    keys = set(known)
    if body in keys:
        return body, ""
    for op in CF_OPS:
        if body.endswith(op) and len(body) > len(op):
            head = body[: -len(op)]
            # 算子分隔符可省：``cf.gradeMin``（与系统字段一致）与
            # ``cf.grade.Min`` / ``cf.grade_Min`` 都接受；
            # 已声明的字段标识优先，避免把 ``grade_`` 这类键拆错
            stripped = head[:-1] if head[-1:] in (".", "_") else None
            ordered = [
                item for item in (stripped, head) if item and CF_KEY_RE.fullmatch(item)
            ]
            if not ordered:
                continue
            known_hit = next((item for item in ordered if item in keys), None)
            return (known_hit or ordered[0]), op
    if CF_KEY_RE.fullmatch(body):
        return body, ""
    return None


def _text_expr(model: Any, field_key: str) -> Any:
    """``CAST(JSON_EXTRACT(cf_ext, '$.k') AS VARCHAR)``，跨 SQLite / MySQL 可用。"""
    return cast(model.cf_ext[field_key].as_string(), String)


def _split(values: Any) -> list[Any]:
    if isinstance(values, (list, tuple, set)):
        return [item for item in values]
    if isinstance(values, str) and "," in values:
        return [part for part in values.split(",") if part != ""]
    return [values]


def _like_patterns(value: str, *, quoted: bool = False) -> list[str]:
    """模糊匹配的候选模式：原样 + JSON 转义形式。

    ``cf_ext`` 里的数组是 JSON 文本，SQLite 的 ``JSON_EXTRACT`` 取数组时**不解转义**，
    存进去的 ``"电镀"`` 读出来是 ``"\\u7535\\u9540"``；标量会解转义。两种形式都匹
    配才能同时命中标量与数组。
    """
    raw = str(value)
    escaped = json.dumps(raw, ensure_ascii=True)[1:-1]
    forms = [raw] if escaped == raw else [raw, escaped]
    if quoted:
        return [f'%"{item}"%' for item in forms]
    return [f"%{item}%" for item in forms]


def _normalize(value: Any) -> str:
    text = str(value).strip()
    low = text.lower()
    if low in TRUE_WORDS:
        return "1"
    if low in FALSE_WORDS:
        return "0"
    return text


def _as_decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None


def cf_conditions(
    model: Any,
    field_key: str,
    op: str,
    raw: Any,
    *,
    field_type: str | None = None,
) -> list[ColumnElement]:
    """构造一个 ``cf.<key>`` 参数对应的条件列表。

    模型没有 ``cf_ext``（不支持自定义字段）时返回空列表，行为等价于忽略该参数。
    """
    if not hasattr(model, "cf_ext"):
        return []
    text = _text_expr(model, field_key)
    kind = (field_type or "").upper()

    # 注意：不要用 ``model.cf_ext[key].is_(None)`` 判空 —— SQLAlchemy 把它编译成
    # ``JSON_QUOTE(...) IS NULL``，而 SQLite 的 ``json_quote(NULL)`` 返回**文本**
    # ``'null'``（不是 SQL NULL），条件永远不成立。统一在 CAST 后的文本表达式上比较。
    blank = or_(text.is_(None), text == "")

    if op == "Empty":
        want_empty = str(raw).strip().lower() in TRUE_WORDS
        return [blank if want_empty else not_(blank)]

    if op == "Min" or op == "Max":
        number = _as_decimal(raw)
        if number is not None and kind != "DATE":
            numeric = cast(text, Numeric)
            return [numeric >= number] if op == "Min" else [numeric <= number]
        # 日期/文本按字典序比较（ISO 日期串天生有序）
        return [text >= str(raw)] if op == "Min" else [text <= str(raw)]

    if op == "Like":
        return [text.like(f"%{str(raw).strip()}%")]

    if op == "Not":
        value = _normalize(raw)
        # 「不等于某值」按业务直觉包含「没填」的行
        return [or_(text.is_(None), text != value)]

    if op == "In":
        values = [_normalize(item) for item in _split(raw)]
        if not values:
            return []
        return [text.in_(values)]

    value = _normalize(raw)
    if kind == "MULTI":
        # 多选存的是 JSON 数组，按元素整体匹配，避免 "A" 命中 "AB"
        return [or_(*[text.like(pattern) for pattern in _like_patterns(value, quoted=True)])]
    return [text == value]


def cf_keyword_clause(
    model: Any,
    field_keys: Sequence[str],
    keyword: str,
) -> ColumnElement | None:
    """让 ``keyword`` 也命中「可筛选」的自定义字段值。"""
    if not hasattr(model, "cf_ext") or not field_keys:
        return None
    patterns = _like_patterns(keyword.strip())
    clauses = [
        or_(*[_text_expr(model, key).like(pattern) for pattern in patterns])
        for key in field_keys
        if isinstance(key, str) and CF_KEY_RE.fullmatch(key)
    ]
    return or_(*clauses) if clauses else None

def cf_field_types(defs: Iterable[Any]) -> dict[str, str]:
    """``CustomField`` 定义列表 → ``{field_key: FIELD_TYPE}``。"""
    return {
        str(getattr(item, "field_key", "") or ""): str(getattr(item, "field_type", "TEXT") or "TEXT").upper()
        for item in defs
        if getattr(item, "field_key", None)
    }


def cf_searchable_keys(defs: Iterable[Any]) -> tuple[str, ...]:
    """可参与关键词检索的字段标识（``searchable=1`` 且启用）。"""
    return tuple(
        str(item.field_key)
        for item in defs
        if getattr(item, "field_key", None) and getattr(item, "searchable", 0)
    )


__all__ = [
    "CF_PREFIX",
    "cf_conditions",
    "cf_field_types",
    "cf_keyword_clause",
    "cf_searchable_keys",
    "is_cf_param",
    "split_cf_param",
]
