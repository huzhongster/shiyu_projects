"""自定义字段的实体注册表（F-PLT-009）。

职责单一：告诉引擎「哪些业务对象允许挂自定义字段，对应哪个 ORM 模型、中文名叫什么」。
单独成模块是为了让 ``FieldStorageService``（写值）与 ``CustomFieldService``（读写+元数据）
都能引用它而互不依赖，避免循环 import。

新增一个支持自定义字段的业务对象只需两步：

1. 模型继承 ``app.models.ext.CustomFieldMixin``（拿到 ``cf_ext`` JSON 投影列）；
2. 在下面的 ``ENTITY_MODELS`` 里加一行，并写一条 alembic 迁移加列。
"""

from __future__ import annotations

import re
from typing import Any

from app.models.after_sales import Complaint
from app.models.drawing import Drawing
from app.models.master import Customer, Product, Supplier
from app.models.org import User
from app.models.purchase import PurchaseOrder
from app.models.sales import SalesOrder
from app.models.stock import StockOrder
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import WorkReport

#: 业务对象编码 → ORM 模型。编码即 ``custom_field.entity`` 的取值。
ENTITY_MODELS: dict[str, type] = {
    "work_order": WorkOrder,
    "work_order_task": WorkOrderTask,
    "work_report": WorkReport,
    "product": Product,
    "customer": Customer,
    "supplier": Supplier,
    "stock_order": StockOrder,
    "purchase_order": PurchaseOrder,
    "sales_order": SalesOrder,
    "sys_user": User,
    # 第四批：图纸（RD-001~009）与客诉（AS-001~023）
    "drawing": Drawing,
    "complaint": Complaint,
}

#: 实体中文名（前端下拉、错误提示）
ENTITY_LABELS: dict[str, str] = {
    "work_order": "生产工单",
    "work_order_task": "工序任务",
    "work_report": "报工记录",
    "product": "产品",
    "customer": "客户",
    "supplier": "供应商",
    "stock_order": "库存单据",
    "purchase_order": "采购订单",
    "sales_order": "销售订单",
    "sys_user": "用户",
    "drawing": "图纸",
    "complaint": "客诉单",
}

#: 允许的自定义字段类型。``MONEY`` 与 ``NUMBER`` 存储相同，仅前端控件/精度不同。
FIELD_TYPES: tuple[str, ...] = ("TEXT", "NUMBER", "MONEY", "DATE", "SELECT", "MULTI", "BOOL")

#: 字段标识命名规范：小写字母开头，只允许小写字母/数字/下划线（会拼成 ``cf_<key>``）
FIELD_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,62}$"

#: 编译后的同一条规则，供服务层直接 ``match``
KEY_RE = re.compile(FIELD_KEY_PATTERN)

#: 单实体字段数硬上限（与 PRD 15 册 F-PLT-009 的 200 保持一致，按套餐再细化）
MAX_FIELDS_PER_ENTITY = 200


def slug_key(raw: str) -> str:
    """把用户输入（中文标签 / 驼峰 / 带空格）规整成候选 ``field_key``。

    ``"终端类型" -> ""``（无法转写）；``"Terminal Type" -> "terminal_type"``。
    返回空串即表示“需要自动生成编号”。
    """
    text = re.sub(r"[^0-9A-Za-z]+", "_", str(raw or "").strip())
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text).lower()
    text = re.sub(r"_+", "_", text).strip("_")
    if text and text[0].isdigit():
        text = f"f_{text}"
    return text


def model_of(entity: str) -> type | None:
    return ENTITY_MODELS.get((entity or "").strip())


def label_of(entity: str) -> str:
    return ENTITY_LABELS.get((entity or "").strip(), entity or "")


def supports(entity: str) -> bool:
    return model_of(entity) is not None


def entities() -> list[dict[str, Any]]:
    """给前端下拉用的实体清单。"""
    return [
        {"entity": code, "label": ENTITY_LABELS[code], "fields": FIELD_TYPES}
        for code in ENTITY_MODELS
    ]
