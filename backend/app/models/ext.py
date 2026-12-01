"""自定义字段扩展列（F-PLT-009 / BR-PLT-097）。

只有**需要承载租户差异化字段**的主表才混入本 Mixin，不给全部 128 张表加列；
新增业务对象要支持自定义字段时，只要继承本 Mixin 并注册到
``app.services.cf_registry.ENTITY_MODELS`` 即可，DDL 一次性完成、此后不再变。

``cf_ext`` 是 ``custom_field_value``（EAV，**真相源**）的**投影/加速层**：

* 写入：先落 EAV，再按 EAV 全量重算 ``cf_ext``（双写，同一事务）；
* 读取：优先 ``cf_ext``（单表列，可用于筛选/排序/报表），缺失时回退 EAV 查询；
* 收益：解决 EAV「读一条要 join 一张大表、无法建索引筛选」的问题，
  同时保证换租户/换字段定义时不需要 ALTER 主表。

字段名故意取得很短（``cf_ext``），业务代码不应直接读写它，统一走
``app.services.custom_field_service.CustomFieldService``。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column


class CustomFieldMixin:
    #: 自定义字段投影 ``{field_key: value}``；未填写过则为 NULL
    #: ``none_as_null=True`` 很关键：默认 JSON 类型会把 Python ``None`` 写成 JSON
    #: 字面量 ``"null"``（列值非 NULL），导致 ``WHERE cf_ext IS NOT NULL`` 命中全表。
    cf_ext: Mapped[dict[str, Any] | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )
