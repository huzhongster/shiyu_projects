"""租户卡片装配：基线卡片 + 租户差量 → 该租户实际可问数的卡片。

三层合并（见 :mod:`app.ai`）：

1. **baseline** —— ``schema_card.json``，编译期产物，零租户信息
2. **industry pack** —— ``config_override`` / ``pack`` 的行业默认值与覆盖
   （P0 只留接口位，值透传；真正生效在 P2 随行业包落地）
3. **tenant delta** —— ``custom_field``（自定义字段）与 ``term_alias``（术语别名）

两条铁律：

* **绝不把整张租户卡片落库** —— 差量本身就在业务表里，卡片随时可重算；
* **缓存 key 必须包含差量指纹** —— 差量一变 key 就变，不需要写方来通知失效。

因此本模块不做「事件驱动失效」，而是把 ``custom_field`` / ``term_alias`` /
``tenant_feature`` 三张表的相关行取出来算 hash 当缓存 key 的一部分。
三条查询都走索引，命中时整体开销远低于一次 LLM 调用。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.schema_card import (
    SEMANTIC_DIMENSION,
    SEMANTIC_ENUM,
    SEMANTIC_MEASURE,
    SEMANTIC_TIME,
    CardMissing,
    FieldCard,
    SchemaCard,
    TableCard,
    load_baseline,
)
from app.models.config import CustomField
from app.models.platform import TermAlias
from app.models.tenant import TenantFeature

#: 自定义字段类型 → 取值列（与 ``field_storage_service._encode`` 一一对应）
VALUE_COLUMN: dict[str, str] = {
    "NUMBER": "value_num",
    "MONEY": "value_num",
    "BOOL": "value_num",
    "DATE": "value_date",
    "DATETIME": "value_date",
    "MULTI": "value_json",
    "JSON": "value_json",
}

#: 自定义字段类型 → 卡片里的数据类型
CARD_TYPE: dict[str, str] = {
    "NUMBER": "NUMBER",
    "MONEY": "MONEY",
    "BOOL": "BOOL",
    "DATE": "DATE",
    "DATETIME": "DATETIME",
    "MULTI": "JSON",
    "JSON": "JSON",
    "SELECT": "TEXT",
}

#: 可作为度量的自定义字段类型
MEASURE_TYPES = {"NUMBER", "MONEY", "BOOL"}

#: ``custom_field.entity`` 与表名不完全一致，这里补别名（两种写法都认）
ENTITY_ALIASES: dict[str, tuple[str, ...]] = {
    "work_order_task": ("task",),
    "defect_record": ("quality_defect",),
    "defect_item": ("defect", "defect_item"),
    "stock_txn": ("stock_txn", "stock_move"),
    "stock_balance": ("stock_balance", "stock"),
    "wage_detail": ("wage_detail", "wage"),
    "rework_order": ("rework_order", "rework"),
}

#: 进程内缓存上限（每租户一份，20 个租户足够；超出按最旧淘汰）
CACHE_LIMIT = 64


class _Lru:
    """极简 LRU：装配结果只读，淘汰没有副作用。"""

    def __init__(self, limit: int = CACHE_LIMIT) -> None:
        self.limit = limit
        self._data: dict[str, SchemaCard] = {}

    def get(self, key: str) -> SchemaCard | None:
        card = self._data.pop(key, None)
        if card is not None:
            self._data[key] = card  # 命中后移到末尾
        return card

    def put(self, key: str, card: SchemaCard) -> None:
        self._data[key] = card
        while len(self._data) > self.limit:
            self._data.pop(next(iter(self._data)))

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


_CACHE = _Lru()


def clear_cache() -> None:
    """测试与配置变更后清空装配缓存。"""
    _CACHE.clear()


def _snake(name: str) -> str:
    """``planQty`` → ``plan_qty``（术语别名用的是接口字段名）。"""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _digest(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _options(field: CustomField) -> tuple[tuple[str, str], ...]:
    """``options`` 可能是字符串数组，也可能是 ``[{value,label}]``。"""
    raw = field.options
    if not raw:
        return ()
    items: list[tuple[str, str]] = []
    if isinstance(raw, dict):
        raw = list(raw.items())
    for item in raw:
        if isinstance(item, dict):
            value = item.get("value", item.get("key"))
            label = item.get("label", item.get("text", value))
            if value is not None:
                items.append((str(value), str(label)))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            items.append((str(item[0]), str(item[1])))
        else:
            items.append((str(item), str(item)))
    return tuple(items)


def _custom_field_card(field: CustomField) -> FieldCard:
    ftype = (field.field_type or "TEXT").upper()
    card_type = CARD_TYPE.get(ftype, "TEXT")
    layer = (field.layer or "WARM").upper()
    declared = bool(field.reportable) or bool(field.searchable)

    # 能力分层：租户如果显式配置了 reportable/searchable 就严格照做；
    # 两个都是 0（``ConfigService.create_custom_field`` 的默认值，等于「没表过态」）
    # 时回退到层级判定 —— COLD 不可聚合，与
    # ``field_storage_service.assert_reportable`` 的实际拦截规则保持一致。
    if declared:
        aggregatable = bool(field.reportable)
        filterable = bool(field.searchable) or aggregatable
    else:
        aggregatable = layer != "COLD"
        filterable = True

    if ftype in MEASURE_TYPES and aggregatable:
        semantic = SEMANTIC_MEASURE
    elif ftype in ("DATE", "DATETIME"):
        semantic = SEMANTIC_TIME
    elif ftype == "SELECT" or field.options:
        semantic = SEMANTIC_ENUM
    else:
        semantic = SEMANTIC_DIMENSION

    note_parts: list[str] = []
    if not aggregatable:
        note_parts.append("仅可筛选不可聚合")
    if layer == "COLD":
        note_parts.append("冷层字段，查询较慢")

    return FieldCard(
        name=f"cf_{field.field_key}",
        label=field.label or field.field_key,
        type=card_type,
        semantic=semantic,
        enum=_options(field),
        note="；".join(note_parts) or None,
        source="custom",
        layer=layer,
        aggregatable=aggregatable,
        filterable=filterable,
        value_column=VALUE_COLUMN.get(ftype, "value_text"),
        cf_entity=field.entity,
        field_key=field.field_key,
    )


class CardAssembler:
    """把基线卡片装配成「某租户当前实际可用」的卡片。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------ 差量读取
    async def _custom_fields(self, tenant_id: int) -> list[CustomField]:
        stmt = (
            select(CustomField)
            .where(
                CustomField.tenant_id == tenant_id,
                CustomField.is_deleted == 0,
                CustomField.enabled == 1,
                CustomField.status == "ACTIVE",
            )
            .order_by(CustomField.sort_no, CustomField.id)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _term_aliases(self, tenant_id: int) -> list[TermAlias]:
        stmt = (
            select(TermAlias)
            .where(
                TermAlias.tenant_id == tenant_id,
                TermAlias.is_deleted == 0,
                TermAlias.status == "ACTIVE",
            )
            .order_by(TermAlias.sort_no, TermAlias.id)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _disabled_features(self, tenant_id: int) -> set[str]:
        """显式关闭的功能。没有任何记录时视为「全部放开」。"""
        stmt = select(TenantFeature.feature_code, TenantFeature.enabled).where(
            TenantFeature.tenant_id == tenant_id
        )
        rows = (await self.session.execute(stmt)).all()
        if not rows:
            return set()
        return {str(code) for code, enabled in rows if not enabled}

    # ------------------------------------------------------------ 装配
    async def assemble(self, tenant_id: int) -> SchemaCard:
        try:
            baseline = load_baseline()
        except CardMissing:
            # 卡片没生成时不能让问数接口 500，返回空卡片由路由层给出可读提示
            return SchemaCard(version="0", fingerprint="", scope_key="0", tenant_id=tenant_id)

        custom_fields = await self._custom_fields(tenant_id)
        term_aliases = await self._term_aliases(tenant_id)
        disabled = await self._disabled_features(tenant_id)

        scope_key = _digest(
            {
                "baseline": baseline.fingerprint,
                "version": baseline.version,
                "custom": [
                    (
                        item.entity,
                        item.field_key,
                        item.label,
                        item.field_type,
                        item.layer,
                        int(item.reportable or 0),
                        int(item.searchable or 0),
                        sorted(_options(item)),
                    )
                    for item in custom_fields
                ],
                "terms": [
                    (item.entity, item.field_key, item.alias, item.default_label)
                    for item in term_aliases
                ],
                "off": sorted(disabled),
            }
        )
        cache_key = f"{tenant_id}|{scope_key}"
        cached = _CACHE.get(cache_key)
        if cached is not None:
            return cached

        card = replace(
            baseline,
            tables=self._merge_tables(baseline, custom_fields, term_aliases, disabled),
            tenant_id=tenant_id,
            scope_key=scope_key,
        )
        _CACHE.put(cache_key, card)
        return card

    def _merge_tables(
        self,
        baseline: SchemaCard,
        custom_fields: Iterable[CustomField],
        term_aliases: Iterable[TermAlias],
        disabled: set[str],
    ) -> dict[str, TableCard]:
        tables: dict[str, TableCard] = {}

        # 1) 功能门禁：关闭的功能对应的表整张拿掉
        for name, table in baseline.tables.items():
            if table.feature and table.feature in disabled:
                continue
            tables[name] = table

        # 2) 自定义字段挂到实体对应的表
        by_entity = _entity_index(tables)
        extra: dict[str, list[FieldCard]] = {}
        for field in custom_fields:
            table = by_entity.get(field.entity)
            if table is None:
                continue  # 该实体不在可问数白名单里，直接忽略
            extra.setdefault(table.name, []).append(_custom_field_card(field))
        for name, fields in extra.items():
            tables[name] = tables[name].with_fields(fields)

        # 3) 术语别名：覆盖中文名并把别名喂给路由器
        for alias in term_aliases:
            table = by_entity.get(alias.entity)
            if table is None or not alias.field_key:
                continue
            column = _snake(alias.field_key)
            current = next((t for t in tables.values() if t.field(column)), None)
            if current is None:
                continue
            field = current.field(column)
            if field is None:
                continue
            names = [alias.alias] if alias.alias else []
            if alias.default_label:
                names.append(alias.default_label)
            merged = tuple(dict.fromkeys([*names, *field.aliases]))
            label = alias.alias or field.label
            tables[current.name] = current.with_fields(
                [replace(field, label=label, aliases=merged)]
            )

        return tables


def _entity_index(tables: dict[str, TableCard]) -> dict[str, TableCard]:
    """``实体令牌 → 表``。同时认表名、卡片实体名和 :data:`ENTITY_ALIASES`。"""
    index: dict[str, TableCard] = {}
    for name, table in tables.items():
        tokens = {name}
        if table.entity:
            tokens.add(table.entity)
        tokens.update(ENTITY_ALIASES.get(name, ()))
        for token in tokens:
            index.setdefault(token, table)
    return index


async def assemble_card(session: AsyncSession, tenant_id: int) -> SchemaCard:
    """便捷入口。"""
    return await CardAssembler(session).assemble(tenant_id)


__all__ = [
    "CACHE_LIMIT",
    "CardAssembler",
    "ENTITY_ALIASES",
    "VALUE_COLUMN",
    "assemble_card",
    "clear_cache",
]
