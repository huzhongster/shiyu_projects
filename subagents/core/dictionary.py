# -*- coding: utf-8 -*-
"""MES 数据字典查询内核：仅依赖标准库。"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any, Iterable

from .config import DICT_PATH

AUDIT_COLUMNS = {
    "Id", "ID", "id", "CreaterID", "CreaterId", "CreateTime", "ModifierID",
    "ModifierId", "ModifyTime", "IsDeleted", "CreaterName", "ModifierName",
    "Remark", "RowVersion", "row_version", "created_at", "updated_at", "deleted_at",
}

# 关系提示只表示“字典层面最可信的候选父表”，不是物理外键。
MASTER_HINTS = {
    "BatteryPackCode": "Pack_BatteryPackInfo",
    "ModuleBarcode": "Module_ModuleInfo",
    "cell_barcode": "Module_CellIncomingData",
    "WorkOrderCode": "Factory_WorkOrder",
    "OrderCode": "Factory_WorkOrder",
    "RouteCode": "Pack_Route",
    "BomCode": "Factory_BomMain",
    "MaterialCode": "Factory_Material",
    "MaterialBarcode": "Pack_BatteryMaterial",
    "CustomerPartNo": "Factory_WorkOrderType",
    "LotNo": "Pack_BatteryMaterialBatch",
    "RecipeCode": "Module_OcvRecipe",
    "ExecutionId": "Pack_RouteProcessLifeCycle",
    "StationVisitId": "Pack_RouteProcessLifeCycle",
    "StationCode": "Pack_StationParam",
    "EquipmentCode": "Pack_EquipmentStatus",
    "ProcessCode": "Pack_RouteProcess",
    "RouteProcessID": "Pack_RouteProcess",
    "RouteID": "Pack_Route",
    "TemplateId": "Print_Template",
    "template_id": "Print_Template",
    "job_id": "Print_Job",
}

KEY_PRIORITY = (
    "BatteryPackCode", "ModuleBarcode", "cell_barcode", "Barcode",
    "MaterialBarcode", "WorkOrderCode", "OrderCode", "RouteCode",
    "ProcessCode", "StationCode", "EquipmentCode", "LotNo",
    "CustomerPartNo", "ProductCode", "Code",
)


@lru_cache(maxsize=1)
def load_dict() -> tuple[dict[str, Any], ...]:
    if not DICT_PATH.exists():
        raise FileNotFoundError(f"找不到数据字典：{DICT_PATH}")
    with DICT_PATH.open(encoding="utf-8") as fh:
        raw = json.load(fh)
    return tuple(t for t in raw if t.get("columns"))


@lru_cache(maxsize=1)
def table_map() -> dict[str, dict[str, Any]]:
    return {short(t["table"]): t for t in load_dict()}


def short(name: str) -> str:
    return str(name).replace("dbo.", "").strip().strip("[]")


def table_names() -> list[str]:
    return sorted(table_map())


def get_table(name: str) -> dict[str, Any]:
    key = short(name)
    tables = table_map()
    if key in tables:
        return tables[key]
    lowered = key.lower()
    for candidate, table in tables.items():
        if candidate.lower() == lowered:
            return table
    hits = [t for k, t in tables.items() if lowered in k.lower()]
    if len(hits) == 1:
        return hits[0]
    if hits:
        names = ", ".join(short(t["table"]) for t in hits[:10])
        raise KeyError(f"表名不唯一：{name}；候选：{names}")
    raise KeyError(f"表不存在：{name}")


def columns(name: str, with_audit: bool = True) -> list[dict[str, Any]]:
    cols = get_table(name)["columns"]
    if with_audit:
        return cols
    return [c for c in cols if c["name"] not in AUDIT_COLUMNS]


def column_names(name: str) -> set[str]:
    return {c["name"] for c in get_table(name)["columns"]}


def primary_keys(name: str) -> list[str]:
    return [c["name"] for c in get_table(name)["columns"] if c.get("pk")]


def business_key(name: str) -> str | None:
    available = column_names(name)
    for key in KEY_PRIORITY:
        if key in available:
            return key
    return next((c for c in available if c.endswith("Code") and c not in AUDIT_COLUMNS), None)


def soft_delete_column(name: str) -> str | None:
    cols = column_names(name)
    for candidate in ("IsDeleted", "deleted_at", "DeletedAt", "is_deleted"):
        if candidate in cols:
            return candidate
    return None


def time_columns(name: str) -> list[str]:
    candidates = (
        "CreateTime", "created_at", "InBoundTime", "OutBoundTime", "TestTime",
        "CollectTime", "EventTime", "PushTime", "FinishTime", "StartTime",
        "EndTime", "ModifyTime", "updated_at",
    )
    cols = column_names(name)
    return [c for c in candidates if c in cols]


def describe(name: str) -> str:
    table = get_table(name)
    tname = short(table["table"])
    pk = set(primary_keys(tname))
    sd = soft_delete_column(tname)
    lines = [
        f"# {tname}",
        f"表说明：{table.get('comment') or '（字典未写）'}",
        f"字段数：{len(table['columns'])}；主键：{', '.join(sorted(pk)) or '字典未记录'}；软删除列：{sd or '无'}",
        "",
        "| 列名 | 类型 | 可空 | 主键 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for col in table["columns"]:
        typ = col.get("type", "")
        if col.get("len") and typ.lower() not in {"text", "ntext", "image", "xml"}:
            typ += f"({col['len']}" + (f",{col['scale']}" if col.get("scale") else "") + ")"
        lines.append(
            "| `{}` | {} | {} | {} | {} |".format(
                col["name"], typ, "是" if col.get("nullable") else "否",
                "PK" if col["name"] in pk else "",
                (col.get("comment") or "").replace("|", "\\|").replace("\n", " "),
            )
        )
    return "\n".join(lines)


def search(keyword: str, limit: int = 30) -> str:
    kw = keyword.strip().lower()
    if not kw:
        return "请提供非空关键词。"
    table_hits: list[tuple[int, str, str]] = []
    column_hits: list[tuple[str, str, str]] = []
    for table in load_dict():
        tname = short(table["table"])
        comment = table.get("comment") or ""
        score = 3 if kw in tname.lower() else (2 if kw in comment.lower() else 0)
        if score:
            table_hits.append((score, tname, comment))
        for col in table["columns"]:
            if kw in col["name"].lower() or kw in (col.get("comment") or "").lower():
                column_hits.append((tname, col["name"], col.get("comment") or ""))
    table_hits.sort(key=lambda x: (-x[0], x[1]))
    lines = [f"## 表命中（{len(table_hits)}）"]
    for _, tname, comment in table_hits[:limit]:
        lines.append(f"- `{tname}` — {comment}")
    lines.append(f"\n## 字段命中（{len(column_hits)}）")
    for tname, cname, comment in column_hits[:limit]:
        lines.append(f"- `{tname}.{cname}` — {comment}")
    if len(table_hits) == 0 and len(column_hits) == 0:
        lines.append("未命中。换用业务同义词或英文列名再试。")
    return "\n".join(lines)


def relations(name: str | None = None) -> str:
    target = short(name) if name else None
    by_column: dict[str, list[dict[str, Any]]] = {}
    for table in load_dict():
        for col in table["columns"]:
            by_column.setdefault(col["name"], []).append({"table": short(table["table"]), "col": col})
    rows = []
    for col_name, owners in by_column.items():
        if len(owners) < 2 or col_name in {"Code", "ID", "Name", "Type", "Status", "Sort", "Result"}:
            continue
        parent = MASTER_HINTS.get(col_name)
        if not parent:
            for owner in owners:
                if business_key(owner["table"]) == col_name:
                    parent = owner["table"]
                    break
        if not parent or parent not in table_map():
            continue
        for owner in owners:
            if owner["table"] == parent:
                continue
            if target and target not in {owner["table"], parent}:
                continue
            confidence = "高（人工提示）" if col_name in MASTER_HINTS else "中（同名列推断）"
            rows.append((owner["table"], col_name, parent, confidence))
    if not rows:
        return f"`{target}` 未推断出关系。注意：本库多数表没有物理外键。" if target else "未推断出关系。"
    lines = ["| 子表 | 关联列 | 候选父表 | 置信度 |", "|---|---|---|---|"]
    for row in sorted(set(rows)):
        lines.append("| `{}` | `{}` | `{}` | {} |".format(*row))
    lines.append("\n> 关系来自同名列与人工主数据提示，不是数据库外键。写入结论前应抽样验证孤儿率。")
    return "\n".join(lines)


def field_impact(table: str, column: str) -> str:
    tname = short(table)
    if column not in column_names(tname):
        return f"列不存在：`{tname}.{column}`。"
    hits = []
    for other in load_dict():
        if any(c["name"] == column for c in other["columns"]):
            hits.append(short(other["table"]))
    rel = relations(tname)
    lines = [
        f"# 字段影响面：`{tname}.{column}`",
        f"- 同名列出现于 {len(hits)} 张表：{', '.join('`' + h + '`' for h in hits)}",
        "- 需联动检查：数据字典、接口契约、ETL/视图、打印模板、上位机读写、历史数据迁移。",
        "",
        "## 表级关系候选",
        rel,
    ]
    return "\n".join(lines)


def table_inventory(prefix: str | None = None) -> str:
    rows = []
    for table in sorted(load_dict(), key=lambda t: short(t["table"])):
        tname = short(table["table"])
        if prefix and not tname.startswith(prefix):
            continue
        rows.append(
            f"| `{tname}` | {len(table['columns'])} | {table.get('comment') or ''} |"
        )
    return "| 表 | 字段数 | 说明 |\n|---|---:|---|\n" + "\n".join(rows)


def check_identifiers(sql: str) -> list[str]:
    """检查 SQL 中的表名和逐表列名。仅检查可确定的方括号/裸标识符。"""
    errors: list[str] = []
    known_tables = set(table_map())
    for raw in re.findall(r"(?:FROM|JOIN)\s+(?:\[?dbo\]?\.)?\[?([A-Za-z_][A-Za-z0-9_]*)\]?", sql, re.I):
        if raw.upper() in {"SELECT", "WITH"} or raw.startswith("cte"):
            continue
        if raw not in known_tables:
            errors.append(f"未知表：{raw}")
    return errors


def tables_like(keyword: str) -> Iterable[str]:
    kw = keyword.lower()
    return (name for name in table_names() if kw in name.lower())
