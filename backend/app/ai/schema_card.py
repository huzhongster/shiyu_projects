"""Schema 卡片：数据结构与基线加载。

卡片分三层（见 ``app/ai/__init__``）：

* **baseline** —— 本模块加载的 ``schema_card.json``，编译期由
  ``tools/build_schema_card.py`` 生成，**只含系统表、零租户信息**，随代码入仓；
* **industry pack** —— ``semantic/tables.yaml`` 里的行业差异由 ``pack`` 覆盖叠加；
* **tenant delta** —— 租户自定义字段与别名，运行期由 :mod:`app.ai.card_assembler` 注入。

卡片一旦加载就当作**不可变**对象使用（``frozen`` dataclass），
任何租户差异都通过 ``dataclasses.replace`` 派生新对象，避免缓存串味。
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

#: 卡片文件位置（随代码入仓的编译产物）
CARD_PATH = Path(__file__).with_name("schema_card.json")

#: 字段语义分类
SEMANTIC_DIMENSION = "dimension"
SEMANTIC_MEASURE = "measure"
SEMANTIC_TIME = "time"
SEMANTIC_ID = "id"
SEMANTIC_ENUM = "enum"


class CardMissing(RuntimeError):
    """基线卡片不存在 —— 说明忘了跑 ``python -m tools.build_schema_card``。"""


@dataclass(frozen=True)
class FieldCard:
    """一个可被问数的字段。"""

    name: str
    label: str
    type: str = "TEXT"
    semantic: str = SEMANTIC_DIMENSION
    unit: str | None = None
    enum: tuple[tuple[str, str], ...] = ()
    aliases: tuple[str, ...] = ()
    note: str | None = None
    #: ``system`` = 模型里的真实列；``custom`` = 租户自定义字段（虚拟列 ``cf_*``）
    source: str = "system"
    #: 自定义字段的存储层级（HOT / WARM / COLD），系统字段为 ``None``
    layer: str | None = None
    #: 是否允许聚合（自定义字段 reportable=0 时为 False）
    aggregatable: bool = True
    #: 是否允许作为过滤条件
    filterable: bool = True
    #: 自定义字段的取值列（value_text / value_num / value_date / value_json）
    value_column: str | None = None
    #: 自定义字段所属实体（与 :class:`TableCard` 的 ``entity`` 对应）
    cf_entity: str | None = None
    #: 自定义字段的原始 field_key（去掉 ``cf_`` 前缀）
    field_key: str | None = None

    @property
    def numeric(self) -> bool:
        return self.semantic == SEMANTIC_MEASURE

    @property
    def is_custom(self) -> bool:
        return self.source == "custom"

    def enum_text(self, limit: int = 20) -> str:
        """枚举渲染成 ``值=中文`` 的一行文本。"""
        if not self.enum:
            return ""
        items = [f"{value}={label}" for value, label in self.enum[:limit]]
        return "、".join(items)

    def brief(self) -> dict[str, Any]:
        """渲染进提示词的精简结构（去掉空值，省 token）。"""
        data: dict[str, Any] = {"name": self.name, "label": self.label, "type": self.type}
        if self.semantic != SEMANTIC_DIMENSION:
            data["kind"] = self.semantic
        if self.unit:
            data["unit"] = self.unit
        if self.enum:
            data["enum"] = dict(self.enum)
        if self.aliases:
            data["also"] = list(self.aliases)
        if self.note:
            data["note"] = self.note
        if self.is_custom:
            data["custom"] = True
            if not self.aggregatable:
                data["onlyFilter"] = True
        return data


@dataclass(frozen=True)
class TableCard:
    """一张可被问数的表。"""

    name: str
    label: str
    desc: str = ""
    kind: str = "fact"
    #: 自定义字段归属实体；空表示该表不支持自定义字段
    entity: str | None = None
    aliases: tuple[str, ...] = ()
    #: 需要开启的功能代号（``tenant_feature.feature_code``），空表示无门禁
    feature: str | None = None
    #: 是否在 SQL 工具里可查（默认 True）
    queryable: bool = True
    fields: tuple[FieldCard, ...] = ()
    joins: tuple[dict[str, Any], ...] = ()

    def field(self, name: str) -> FieldCard | None:
        for item in self.fields:
            if item.name == name:
                return item
        return None

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.fields)

    def measure_fields(self) -> tuple[FieldCard, ...]:
        return tuple(item for item in self.fields if item.numeric and item.aggregatable)

    def custom_fields(self) -> tuple[FieldCard, ...]:
        return tuple(item for item in self.fields if item.is_custom)

    def with_fields(self, extra: Iterable[FieldCard]) -> TableCard:
        """追加字段（租户自定义字段），同名以新值为准。"""
        existing = {item.name: item for item in self.fields}
        for item in extra:
            existing[item.name] = item
        return replace(self, fields=tuple(existing.values()))

    def with_feature(self, feature: str | None) -> TableCard:
        return replace(self, feature=feature)

    def brief(self) -> dict[str, Any]:
        data: dict[str, Any] = {"table": self.name, "label": self.label}
        if self.desc:
            data["desc"] = self.desc
        if self.kind:
            data["kind"] = self.kind
        if self.aliases:
            data["also"] = list(self.aliases)
        return data


@dataclass(frozen=True)
class MetricCard:
    """指标口径。"""

    key: str
    label: str
    base: str
    expr: str
    aliases: tuple[str, ...] = ()
    unit: str | None = None
    note: str | None = None
    needs_counted: bool = True

    def brief(self, counted_predicate: str) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "table": self.base,
            "expr": self.expr,
        }
        if self.needs_counted and counted_predicate:
            data["where"] = counted_predicate
        if self.unit:
            data["unit"] = self.unit
        if self.aliases:
            data["also"] = list(self.aliases)
        if self.note:
            data["note"] = self.note
        return data


@dataclass(frozen=True)
class SchemaCard:
    """装配完成的卡片（基线 + 租户差量）。"""

    version: str
    fingerprint: str
    built_at: str = ""
    tables: dict[str, TableCard] = field(default_factory=dict)
    metrics: dict[str, MetricCard] = field(default_factory=dict)
    counted_predicate: str = ""
    joins: tuple[dict[str, Any], ...] = ()
    conventions: tuple[str, ...] = ()
    time_columns: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: 装配指纹：基线指纹 + 租户差量指纹，进语义缓存 key
    scope_key: str = ""
    #: 该卡片对应的租户（基线卡片为 0）
    tenant_id: int = 0

    # ---- 查询 ---------------------------------------------------------
    def table(self, name: str) -> TableCard | None:
        return self.tables.get(name)

    def table_names(self) -> tuple[str, ...]:
        return tuple(self.tables.keys())

    def metrics_for(self, table: str) -> tuple[MetricCard, ...]:
        return tuple(item for item in self.metrics.values() if item.base == table)

    def custom_field_keys(self) -> dict[str, tuple[str, ...]]:
        """``{entity: (field_key, ...)}``，用于 SQL 守卫校验 ``cf_*`` 列是否合法。"""
        result: dict[str, list[str]] = {}
        for table in self.tables.values():
            for item in table.custom_fields():
                result.setdefault(table.name, []).append(item.name)
        return {key: tuple(value) for key, value in result.items()}

    def visible_tables(self) -> tuple[TableCard, ...]:
        return tuple(item for item in self.tables.values() if item.queryable)

    def catalog_lines(self) -> list[str]:
        """一段式表目录：一行一张表，用于提示词的静态段。

        只列「有用」的列：跳过 id / 审计列与自定义字段，
        维度与度量各取前几个，避免把 ``id, wo_id, task_id`` 喂给模型。
        """
        lines: list[str] = []
        for table in self.visible_tables():
            words = [table.label]
            if table.aliases:
                words.append("别名：" + "/".join(table.aliases))
            useful = [
                item.name
                for item in table.fields
                if not item.is_custom and item.semantic != SEMANTIC_ID
            ]
            lines.append(
                f"- {table.name}（{'；'.join(words)}）：{table.desc or table.label}"
                f"；常用列 {', '.join(useful[:8])}"
            )
        return lines

    def describe(self) -> dict[str, Any]:
        """``GET /ai/schema`` 的可视化输出（脱敏后的有效卡片）。"""
        return {
            "version": self.version,
            "fingerprint": self.fingerprint,
            "scopeKey": self.scope_key,
            "tenantId": self.tenant_id,
            "tableCount": len(self.tables),
            "tables": [
                {
                    "name": table.name,
                    "label": table.label,
                    "desc": table.desc,
                    "kind": table.kind,
                    "entity": table.entity,
                    "aliases": list(table.aliases),
                    "feature": table.feature,
                    "fieldCount": len(table.fields),
                    "customFieldCount": len(table.custom_fields()),
                    "fields": [
                        {
                            "name": item.name,
                            "label": item.label,
                            "type": item.type,
                            "semantic": item.semantic,
                            "unit": item.unit,
                            "aliases": list(item.aliases),
                            "enum": dict(item.enum),
                            "custom": item.is_custom,
                            "layer": item.layer,
                            "aggregatable": item.aggregatable,
                            "filterable": item.filterable,
                        }
                        for item in table.fields
                    ],
                }
                for table in self.tables.values()
            ],
            "metrics": [
                {
                    "key": item.key,
                    "label": item.label,
                    "base": item.base,
                    "expr": item.expr,
                    "unit": item.unit,
                }
                for item in self.metrics.values()
            ],
            "conventions": list(self.conventions),
        }


# ---------------------------------------------------------------------------
# 基线加载
# ---------------------------------------------------------------------------
def _build_table(raw: dict[str, Any]) -> TableCard:
    fields = tuple(
        FieldCard(
            name=str(item["name"]),
            label=str(item.get("label") or item["name"]),
            type=str(item.get("type") or "TEXT"),
            semantic=str(item.get("semantic") or SEMANTIC_DIMENSION),
            unit=item.get("unit"),
            enum=tuple((str(k), str(v)) for k, v in (item.get("enum") or {}).items()),
            aliases=tuple(str(x) for x in (item.get("aliases") or ())),
            note=item.get("note"),
            source=str(item.get("source") or "system"),
        )
        for item in (raw.get("fields") or ())
    )
    return TableCard(
        name=str(raw["name"]),
        label=str(raw.get("label") or raw["name"]),
        desc=str(raw.get("desc") or ""),
        kind=str(raw.get("kind") or "fact"),
        entity=raw.get("entity") or None,
        aliases=tuple(str(x) for x in (raw.get("aliases") or ())),
        feature=raw.get("feature") or None,
        queryable=bool(raw.get("queryable", True)),
        fields=fields,
        joins=tuple(raw.get("joins") or ()),
    )


def _build_metric(key: str, raw: dict[str, Any]) -> MetricCard:
    return MetricCard(
        key=key,
        label=str(raw.get("label") or key),
        base=str(raw.get("base") or ""),
        expr=str(raw.get("expr") or ""),
        aliases=tuple(str(x) for x in (raw.get("aliases") or ())),
        unit=raw.get("unit"),
        note=raw.get("note"),
        needs_counted=bool(raw.get("needs_counted", True)),
    )


def parse_card(payload: dict[str, Any]) -> SchemaCard:
    """把 ``schema_card.json`` 的内容解析成 :class:`SchemaCard`。"""
    tables = {raw["name"]: _build_table(raw) for raw in payload.get("tables") or ()}
    metrics = {
        key: _build_metric(key, raw) for key, raw in (payload.get("metrics") or {}).items()
    }
    return SchemaCard(
        version=str(payload.get("version") or "0"),
        fingerprint=str(payload.get("sourceFingerprint") or ""),
        built_at=str(payload.get("builtAt") or ""),
        tables=tables,
        metrics=metrics,
        counted_predicate=str(payload.get("countedPredicate") or ""),
        joins=tuple(payload.get("joins") or ()),
        conventions=tuple(str(x) for x in (payload.get("conventions") or ())),
        time_columns={
            key: tuple(value) for key, value in (payload.get("timeColumns") or {}).items()
        },
        scope_key=str(payload.get("sourceFingerprint") or ""),
    )


@functools.lru_cache(maxsize=1)
def _load_cached(path: str, mtime: float) -> SchemaCard:
    # ``mtime`` 只用于让 ``reload()`` 之外的热更新自然生效（本地开发友好）
    del mtime
    return parse_card(json.loads(Path(path).read_text(encoding="utf-8")))


def load_baseline(path: Path | str | None = None) -> SchemaCard:
    """加载基线卡片（进程内缓存，文件变更后自动失效）。"""
    target = Path(path) if path else CARD_PATH
    if not target.exists():
        raise CardMissing(
            f"缺少基线卡片 {target}，请先执行：python -m tools.build_schema_card"
        )
    return _load_cached(str(target), target.stat().st_mtime)


def reload_baseline() -> None:
    """丢弃缓存（测试 / 构建后热更新用）。"""
    _load_cached.cache_clear()


def baseline_fingerprint(path: Path | str | None = None) -> str:
    target = Path(path) if path else CARD_PATH
    if not target.exists():
        return ""
    return str(json.loads(target.read_text(encoding="utf-8")).get("sourceFingerprint") or "")


__all__ = [
    "CARD_PATH",
    "CardMissing",
    "FieldCard",
    "MetricCard",
    "SchemaCard",
    "TableCard",
    "SEMANTIC_DIMENSION",
    "SEMANTIC_ENUM",
    "SEMANTIC_ID",
    "SEMANTIC_MEASURE",
    "SEMANTIC_TIME",
    "baseline_fingerprint",
    "load_baseline",
    "parse_card",
    "reload_baseline",
]
