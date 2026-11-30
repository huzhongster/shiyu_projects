# -*- coding: utf-8 -*-
"""字典服务 —— 把 92 表 / 1869 字段的数据字典以**结构化 JSON** 暴露。

## 定位

数据字典页面 / 关系推断页面已下线，本模块不再是页面接口，而是两处**内部依赖**：

* ``services/spec_store.py`` —— 规格限校验要拿真实列名与类型（``list_tables`` /
  ``table_detail``）；
* ``GET /api/v1/catalog/tables`` —— 质量中心「规格限」页用来列真实表（只用到
  ``list_tables``）。

因此 ``domains`` / ``stats`` / ``search`` 目前只被测试与 agent 侧复用，保留是因为
它们读的是同一份内存字典，删掉省不了任何启动开销。

## 数据来源只有一处

全部来自 ``skills/fmg-mes-dict/scripts/meslib.py``（它读
``subagents/assets/data_dict.json``，而后者由
``docs/HSMES_FengMei_SH_MP表结构信息.html`` 解析而来，并有
``tests/test_schema_matches_doc.py`` 保证与物理库一致）。这里**不读物理库**，
所以离线可用、零延迟。
"""
from __future__ import annotations

from typing import Any

from core.api_errors import ApiError, ErrorCode

__all__ = [
    "DOMAIN_LABELS",
    "domain_of",
    "domains",
    "list_tables",
    "table_detail",
    "search",
    "stats",
]

#: 表名前缀 → 业务域中文名。新增前缀时这里不识别也能工作（回落成前缀本身）。
DOMAIN_LABELS: dict[str, str] = {
    "Pack": "包装线",
    "Module": "模组线",
    "Factory": "工厂主数据",
    "Basic": "基础配置",
    "SYS": "系统权限",
    "Print": "标签打印",
    "LOG": "运行日志",
}

#: 审计列：几乎每张表都有，展示与选列时默认折叠，避免淹没业务字段。
AUDIT_COLUMNS = ("IsDeleted", "CreateTime", "CreateUser", "UpdateTime", "UpdateUser")


def _meslib() -> Any:
    """延迟导入 ``meslib``（住 ``skills/fmg-mes-dict/scripts``，由 skillkit 置路径）。"""
    from services.data_service import ensure_shared_path  # 局部导入避免循环

    ensure_shared_path()
    try:
        import skillkit
    except ImportError as exc:  # pragma: no cover
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "字典内核不可用（skills/_shared/skillkit.py 导入失败）",
            hint="确认 skills/_shared 与 skills/fmg-mes-dict 目录存在",
            detail=str(exc),
        ) from exc
    try:
        return skillkit.meslib()
    except SystemExit as exc:  # meslib 用 SystemExit 表示「找不到字典文件」
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "数据字典文件缺失",
            hint="确认 subagents/assets/data_dict.json 存在（或设置 FMGMES_DICT）",
            detail=str(exc),
        ) from None


def domain_of(table: str) -> str:
    """表名 → 业务域前缀。``mes_upload_log_*`` 这类小写表归到 ``LOG``。"""
    name = str(table)
    if "." in name:
        name = name.split(".")[-1]
    if name.lower().startswith("mes_upload_log"):
        return "LOG"
    if "_" in name:
        return name.split("_", 1)[0]
    return name or "其它"


def _column_brief(col: dict[str, Any], *, with_enum: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": col.get("name", ""),
        "type": col.get("type", ""),
        "len": col.get("len", ""),
        "scale": col.get("scale", ""),
        "nullable": bool(col.get("nullable")),
        "pk": bool(col.get("pk")),
        "identity": bool(col.get("identity")),
        "comment": col.get("comment") or "",
        "audit": col.get("name") in AUDIT_COLUMNS,
    }
    if with_enum:
        try:
            enum = _meslib().col_semantics(col)
        except Exception:  # 注释解析失败不该让整个字典报错
            enum = {}
        if enum:
            item["enum"] = enum
    return item


def _table_brief(table: dict[str, Any], meslib: Any) -> dict[str, Any]:
    name = meslib.short(table.get("table", ""))
    columns = table.get("columns") or []
    try:
        business_key = meslib.business_key(name)
    except Exception:
        business_key = ""
    return {
        "table": name,
        "comment": table.get("comment") or "",
        "domain": domain_of(name),
        "domain_label": DOMAIN_LABELS.get(domain_of(name), domain_of(name)),
        "column_count": len(columns),
        "primary_keys": [c.get("name") for c in columns if c.get("pk")],
        "business_key": business_key,
        "is_log": name.startswith("LOG_") or name.lower().startswith("mes_upload_log"),
    }


def list_tables(
    *,
    prefix: str = "",
    domain: str = "",
    keyword: str = "",
) -> list[dict[str, Any]]:
    """列出表（可按前缀 / 业务域 / 关键词过滤）。关键词匹配表名与表注释。"""
    meslib = _meslib()
    tables = meslib.tables()
    out: list[dict[str, Any]] = []
    needle = (keyword or "").strip().lower()
    for table in tables:
        brief = _table_brief(table, meslib)
        if prefix and not brief["table"].startswith(prefix):
            continue
        if domain and brief["domain"].lower() != domain.lower():
            continue
        if needle and needle not in brief["table"].lower() and needle not in brief["comment"].lower():
            continue
        out.append(brief)
    out.sort(key=lambda item: (item["domain"], item["table"]))
    return out


def table_detail(table: str, *, with_audit: bool = True) -> dict[str, Any]:
    """单表明细：完整列定义（含枚举解码）+ 主键 / 业务键 / 日志表标记。"""
    meslib = _meslib()
    try:
        info = meslib.get(table)
    except SystemExit as exc:
        raise ApiError(
            ErrorCode.UNKNOWN_TABLE,
            f"未知表：{table}",
            hint="GET /api/v1/catalog/tables 可列出全部 92 张表",
            detail=str(exc),
        ) from None

    name = meslib.short(info.get("table", ""))
    columns = [
        _column_brief(col, with_enum=True)
        for col in (info.get("columns") or [])
        if with_audit or col.get("name") not in AUDIT_COLUMNS
    ]
    brief = _table_brief(info, meslib)
    brief["columns"] = columns
    brief["numeric_columns"] = [
        col["name"]
        for col in columns
        if any(k in str(col["type"]).lower() for k in ("decimal", "numeric", "float", "real", "money"))
    ]
    brief["time_columns"] = [
        col["name"] for col in columns if str(col["type"]).lower() in ("datetime", "datetime2", "smalldatetime", "date")
    ]
    brief["enum_columns"] = [col["name"] for col in columns if col.get("enum")]
    return brief


def domains() -> list[dict[str, Any]]:
    """按业务域汇总（表数 / 列数），供侧边栏树使用。"""
    meslib = _meslib()
    buckets: dict[str, dict[str, Any]] = {}
    for table in meslib.tables():
        brief = _table_brief(table, meslib)
        key = brief["domain"]
        bucket = buckets.setdefault(
            key,
            {
                "domain": key,
                "label": brief["domain_label"],
                "table_count": 0,
                "column_count": 0,
                "tables": [],
            },
        )
        bucket["table_count"] += 1
        bucket["column_count"] += brief["column_count"]
        bucket["tables"].append(brief["table"])
    out = sorted(buckets.values(), key=lambda item: (-item["table_count"], item["domain"]))
    for bucket in out:
        bucket["tables"].sort()
    return out


def search(keyword: str, *, limit: int = 50) -> dict[str, Any]:
    """同时搜表名 / 表注释 / 列名 / 列注释，返回结构化命中。"""
    needle = (keyword or "").strip()
    if not needle:
        raise ApiError(ErrorCode.BAD_PARAM, "keyword 不能为空", hint="例如 拧紧 / 涂胶 / Torque")
    meslib = _meslib()
    tables_hit, columns_hit = meslib.search(needle)
    return {
        "keyword": needle,
        "tables": [_table_brief(t, meslib) for t in tables_hit][:limit],
        "columns": [
            {
                "table": meslib.short(table.get("table", "")),
                "column": col.get("name", ""),
                "type": col.get("type", ""),
                "comment": col.get("comment") or "",
            }
            for table, col in columns_hit
        ][: limit * 4],
        "total_tables": len(tables_hit),
        "total_columns": len(columns_hit),
    }


def stats() -> dict[str, Any]:
    """字典总览：表数 / 列数 / 主键齐全度 —— 前端首页的「数据地基」卡片用。"""
    meslib = _meslib()
    tables = meslib.tables()
    column_total = sum(len(t.get("columns") or []) for t in tables)
    with_pk = sum(1 for t in tables if any(c.get("pk") for c in (t.get("columns") or [])))
    domains_list = domains()
    return {
        "table_count": len(tables),
        "column_count": column_total,
        "tables_with_pk": with_pk,
        "domains": [
            {"domain": d["domain"], "label": d["label"], "table_count": d["table_count"]}
            for d in domains_list
        ],
        "source": "subagents/assets/data_dict.json",
        "authority": "docs/HSMES_FengMei_SH_MP表结构信息.html",
    }
