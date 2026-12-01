"""语义分类修正规则（生成器用的补丁表，避免在 YAML 里逐条写）。

作用：把「整型但语义是标记 / 序号」的列从 ``measure`` 纠正为 ``dimension``。
只影响提示词里给大模型看的语义标签，不影响数据库。
"""

from __future__ import annotations

#: ``(table, column) -> semantic`` 强制覆盖
SEMANTIC_PATCH: dict[tuple[str, str], str] = {
    # 布尔标记（非 is_ 前缀，生成器猜不出来）
    ("work_report", "price_missing"): "dimension",
    ("work_report", "wage_locked"): "dimension",
    ("work_report", "is_counted"): "dimension",
    ("work_report", "is_reverse"): "dimension",
    ("wage_detail", "locked"): "dimension",
    ("rework_order", "backfilled"): "dimension",
    ("process", "require_approve"): "dimension",
    ("process", "require_sop"): "dimension",
    ("process", "allow_over_report"): "dimension",
    ("unit", "allow_entry"): "dimension",
    ("unit", "is_base"): "dimension",
    # 序号 / 层级
    ("work_order_task", "seq"): "dimension",
    ("work_order_task", "rework_to"): "id",
    ("dept", "level"): "dimension",
    ("dept", "sort_no"): "dimension",
    # 方向：1=入库 -1=出库
    ("stock_txn", "direction"): "dimension",
}

#: ``(table, column) -> 中文标签`` 兜底（FIELD_LABELS 里没有的）
LABEL_PATCH: dict[tuple[str, str], str] = {
    ("unit", "is_base"): "是否基本单位",
    ("unit", "allow_entry"): "允许录入",
    ("work_order_task", "rework_to"): "返工目标任务ID",
    ("work_order_task", "seq"): "工序顺序号",
    ("dept", "level"): "层级",
}


def semantic_of(table: str, column: str, default: str) -> str:
    return SEMANTIC_PATCH.get((table, column), default)


def label_of(table: str, column: str, default: str) -> str:
    return LABEL_PATCH.get((table, column), default)
