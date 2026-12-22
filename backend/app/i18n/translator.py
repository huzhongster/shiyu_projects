"""业务内容译文读取工具。

中文原字段永远是事实源；本模块只负责在英文请求下按 (entity, entity_id, field)
读取 ``content_translations`` 的英文译文。缺失译文时回退中文原值。
"""
from __future__ import annotations

from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import ContentTranslation
from app.i18n.locale import get_locale


class Translator:
    """按请求使用的译文缓存。

    一个 Service 实例生命周期内只加载一次英文译文（数据量很小），
    避免序列化循环里产生 N+1 查询。
    """

    def __init__(self, db: Session) -> None:
        self.db = db
        self._loaded = False
        self._map: dict[tuple[str, int, str], str] = {}

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        rows = self.db.execute(
            select(ContentTranslation).where(ContentTranslation.locale == "en")
        ).scalars()
        for row in rows:
            self._map[(row.entity, row.entity_id, row.field)] = row.text

    def invalidate(self) -> None:
        self._loaded = False
        self._map.clear()

    def field(self, entity: str, entity_id: int | None, field: str, fallback: str) -> str:
        """返回当前语言下的字段文本；非英文请求直接返回中文原值。"""
        if get_locale() != "en" or entity_id is None:
            return fallback
        self._load()
        return self._map.get((entity, int(entity_id), field), fallback)

    def en_field(self, entity: str, entity_id: int | None, field: str, fallback: str) -> str:
        """无论当前请求语言，始终取英文译文（供告警扫描落库双语快照）。"""
        if entity_id is None:
            return fallback
        self._load()
        return self._map.get((entity, int(entity_id), field), fallback)

    def set_field(self, entity: str, entity_id: int, field: str, text: str) -> None:
        row = self.db.get(ContentTranslation, {
            "entity": entity, "entity_id": int(entity_id),
            "field": field, "locale": "en",
        })
        if row is None:
            row = ContentTranslation(
                entity=entity, entity_id=int(entity_id), field=field, locale="en", text=text
            )
            self.db.add(row)
        else:
            row.text = text
        self.invalidate()

    def localizer(self) -> Callable[[Any, str, str], str]:
        """生成 (obj, entity, field, fallback) 形式的便捷函数。"""
        def pick(obj: Any, entity: str, field: str, fallback: str | None = None) -> str:
            raw = fallback if fallback is not None else str(getattr(obj, field, "") or "")
            return self.en_field(entity, getattr(obj, "id", None), field, raw)
        return pick


def tr_field(
    tr: Translator,
    entity: str,
    obj: Any,
    field: str,
    fallback: str | None = None,
) -> str:
    raw = fallback if fallback is not None else str(getattr(obj, field, "") or "")
    return tr.field(entity, getattr(obj, "id", None), field, raw)
