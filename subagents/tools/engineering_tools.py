# -*- coding: utf-8 -*-
"""工程类工具：SQL 审查、实体/仓储/表单生成、路线配置、条码、DDL 与看板查询。"""
from __future__ import annotations

import re

from subagents.core import dictionary
from subagents.core.sql_guard import strip_comments_and_literals, validate_sql
from subagents.core.tooling import sql_tool

TYPE_MAP = {
    "bigint": "int", "int": "int", "smallint": "int", "tinyint": "int",
    "bit": "bool", "decimal": "float", "numeric": "float", "money": "float",
    "float": "float", "real": "float", "datetime": "datetime", "datetime2": "datetime",
    "date": "date", "time": "str", "nvarchar": "str", "varchar": "str",
    "nchar": "str", "char": "str", "text": "str", "ntext": "str",
    "uniqueidentifier": "str", "varbinary": "bytes", "binary": "bytes", "image": "bytes",
}


def _py_type(col: dict) -> str:
    return TYPE_MAP.get(str(col.get("type", "")).lower(), "str")


@sql_tool
def review_mes_sql(sql: str) -> str:
    """Review SQL against the MES dictionary: read-only policy, real tables, per-table soft-delete column, string status enums, SELECT *, Chinese N-prefix and known aggregation traps."""
    check = validate_sql(sql)
    body = strip_comments_and_literals(sql)
    issues: list[tuple[str, str]] = []
    for err in check.errors:
        issues.append(("高", err))
    if "SELECT *" in re.sub(r"\s+", " ", body).upper():
        issues.append(("中", "SELECT * 会放大 I/O 并造成契约漂移，列名必须显式。"))
    if re.search(r"[\u4e00-\u9fff]", sql) and re.search(r"(?<![Nn])'[^']*[\u4e00-\u9fff][^']*'", sql):
        issues.append(("中", "中文字面量缺少 N 前缀，可能因排序规则丢字。"))
    if re.search(r"\bPrint_(Job|JobReceipt)\b", body, re.I) and re.search(r"\bstatus\s*(=|<>|!=|NOT\s+IN)\s*\(?\s*\d", body, re.I):
        issues.append(("高", "Print_Job/Print_JobReceipt.status 是字符串枚举，禁止与整数比较。"))
    if re.search(r"\bfinal_judge_status\s*=\s*1\b", body, re.I):
        issues.append(("高", "final_judge_status 表示未使用/已使用/复投，不是合格判定。"))
    if re.search(r"MIN\s*\(\s*CASE\s+WHEN\s+UPPER\s*\(\s*TestResult", body, re.I):
        issues.append(("高", "MIN(CASE WHEN TestResult='OK') 不是首次通过率；需按首次测试事件排序。"))
    if re.search(r"UPPER\s*\(\s*TestResult\s*\)", body, re.I):
        issues.append(("提示", "已使用 UPPER(TestResult)，保持该归一化；历史值存在 ok/OK 混写。"))
    if re.search(r"AVG\s*\(\s*(?:CAST\s*\(\s*)?CycleSeconds", body, re.I) and "StepLevel" not in body:
        issues.append(("高", "父子工步混算 CycleSeconds 会拉低节拍；必须按 StepLevel/ProcessCode 分层。"))

    tables = list(dict.fromkeys(
        raw for raw in re.findall(
            r"(?:FROM|JOIN)\s+(?:\[?dbo\]?\.)?\[?([A-Za-z_][A-Za-z0-9_]*)\]?", body, re.I
        )
    ))
    tables = [table for table in tables if table in dictionary.table_map()]
    soft_delete_tables = [table for table in tables if dictionary.soft_delete_column(table)]
    no_soft_delete_tables = [table for table in tables if not dictionary.soft_delete_column(table)]
    for table in tables:
        sd = dictionary.soft_delete_column(table)
        if sd and sd.lower() == "isdeleted":
            if not re.search(r"\bIsDeleted\b\s*=\s*0", body, re.I):
                issues.append(("中", f"`{table}` 有软删除列 `{sd}`，未检测到 `IsDeleted = 0` 过滤。"))
        elif sd:
            if not re.search(rf"\b{re.escape(sd)}\b\s+IS\s+NULL", body, re.I):
                issues.append(("中", f"`{table}` 的时间软删除列 `{sd}` 应使用 `IS NULL` 过滤。"))
        if table.startswith("Pack_Test") is False and dictionary.time_columns(table) and not re.search(r">=|<|BETWEEN", body, re.I):
            issues.append(("低", f"`{table}` 有时间列，建议带时间范围以限制扫描。"))
    if re.search(r"\bIsDeleted\b", body, re.I) and no_soft_delete_tables and not soft_delete_tables:
        issues.append(("高", f"这些表字典无 IsDeleted：{', '.join(no_soft_delete_tables)}；硬加会报列名无效。"))
    elif re.search(r"\bIsDeleted\b", body, re.I) and no_soft_delete_tables and soft_delete_tables:
        issues.append(("提示", f"IsDeleted 只适用于 {', '.join(soft_delete_tables)}；不要套到 {', '.join(no_soft_delete_tables)}。"))
    if not issues:
        return "未发现明确问题。仍需结合执行计划和样本数据验证业务口径。"
    lines = ["| 严重度 | 问题 |", "|---|---|"]
    lines += [f"| {level} | {text.replace('|', '/')} |" for level, text in issues]
    if check.warnings:
        lines += ["", "补充提示："] + [f"- {w}" for w in check.warnings]
    return "\n".join(lines)


@sql_tool
def generate_entity_model(table: str, language: str = "python", namespace: str = "FengMei.Mes") -> str:
    """Generate an entity/model skeleton for a real table in python, typescript or csharp."""
    try:
        info = dictionary.get_table(table)
    except Exception as exc:
        return f"表无效：{exc}"
    tname = dictionary.short(info["table"])
    lang = language.lower()
    cols = [c for c in info["columns"] if c["name"] not in {"IsDeleted", "CreaterID", "CreateTime", "ModifierID", "ModifyTime", "CreaterName", "ModifierName"}]
    if lang in {"ts", "typescript"}:
        body = "\n".join(
            f"  {c['name'][:1].lower() + c['name'][1:]}{'?' if c.get('nullable') else ''}: {_ts_type(c)};"
            for c in cols
        )
        return f"```typescript\nexport interface {tname} {{\n{body}\n}}\n```"
    if lang in {"cs", "csharp"}:
        body = "\n".join(
            f"    public {_cs_type(c)}{'?' if c.get('nullable') else ''} {c['name']} {{ get; set; }}"
            for c in cols
        )
        return f"```csharp\nnamespace {namespace}.Entities;\n\npublic sealed class {tname}\n{{\n{body}\n}}\n```"
    body = "\n".join(
        f"    {c['name']}: {_py_type(c)}{' | None' if c.get('nullable') else ''}"
        for c in cols
    )
    return f"```python\nfrom dataclasses import dataclass\nfrom datetime import date, datetime\n\n@dataclass\nclass {tname}:\n{body}\n```"


def _ts_type(col: dict) -> str:
    kind = _py_type(col)
    return {"int": "number", "float": "number", "bool": "boolean", "datetime": "string", "date": "string", "bytes": "Uint8Array"}.get(kind, "string")


def _cs_type(col: dict) -> str:
    kind = _py_type(col)
    return {"int": "long", "float": "decimal", "bool": "bool", "datetime": "DateTime", "date": "DateOnly", "bytes": "byte[]"}.get(kind, "string")


@sql_tool
def generate_repository_sql(table: str) -> str:
    """Generate repository SQL for get/insert/soft-delete/paging, respecting each table's real key and soft-delete column."""
    try:
        info = dictionary.get_table(table)
    except Exception as exc:
        return f"表无效：{exc}"
    tname = dictionary.short(info["table"])
    keys = dictionary.primary_keys(tname)
    key_inferred = False
    if not keys and "id" in dictionary.column_names(tname):
        keys = ["id"]
        key_inferred = True
    identity = [c["name"] for c in info["columns"] if c.get("identity")]
    sd = dictionary.soft_delete_column(tname)
    audit = {
        "created_at", "updated_at", "deleted_at", "row_version", "IsDeleted",
        "CreaterID", "CreateTime", "ModifierID", "ModifyTime", "CreaterName", "ModifierName",
    }
    writable = [c["name"] for c in info["columns"] if c["name"] not in set(keys) | set(identity) | audit]
    cols = ", ".join(f"[{c}]" for c in writable)
    vals = ", ".join(f"@{c}" for c in writable)
    where_key = " AND ".join(f"[{k}] = @{k}" for k in keys) if keys else ""
    if sd == "IsDeleted":
        active_filter = f"[{sd}] = 0"
        delete_sql = f"UPDATE [{tname}] SET [{sd}] = 1 WHERE {where_key};" if where_key else "-- 未识别主键，禁止生成批量软删除。"
    elif sd:
        active_filter = f"[{sd}] IS NULL"
        delete_sql = f"UPDATE [{tname}] SET [{sd}] = SYSUTCDATETIME() WHERE {where_key};" if where_key else "-- 未识别主键，禁止生成批量软删除。"
    else:
        active_filter = "1 = 1"
        delete_sql = "-- 该表字典未记录软删除列，禁止生成物理删除。"
    if not where_key:
        where_key = "1 = 1 /* 警告：字典未记录主键且无 id 列，禁止用于更新/删除 */"
    order_by = keys[0] if keys else ("id" if "id" in dictionary.column_names(tname) else info["columns"][0]["name"])
    key_note = "-- 主键由 id 列推断，需开发确认；" if key_inferred else ""
    return f"""```sql
-- GET
SELECT * FROM [{tname}] WHERE {where_key} AND {active_filter};

-- INSERT
INSERT INTO [{tname}] ({cols}) VALUES ({vals});
{key_note}{("-- 自增主键：" + ", ".join(identity)) if identity else "-- 主键需由调用方提供，未记录自增列。"}

-- PAGED
SELECT * FROM [{tname}]
WHERE {where_key} AND {active_filter}
ORDER BY [{order_by}]
OFFSET @offset ROWS FETCH NEXT @size ROWS ONLY;

-- SOFT DELETE
{delete_sql}
```

> 这是骨架，不替代并发控制、租约、唯一键和权限校验。复合主键必须全部带入。`deleted_at` 是时间列，只能判 `IS NULL`，不能与 0 比较。"""


@sql_tool
def generate_form_schema(table: str) -> str:
    """Generate a Vue-style form field schema from real columns, skipping audit fields and marking required fields."""
    try:
        info = dictionary.get_table(table)
    except Exception as exc:
        return f"表无效：{exc}"
    tname = dictionary.short(info["table"])
    skip = {"Id", "CreaterID", "CreateTime", "ModifierID", "ModifyTime", "IsDeleted", "CreaterName", "ModifierName"}
    fields = []
    for col in info["columns"]:
        if col["name"] in skip:
            continue
        kind = _py_type(col)
        control = "number" if kind in {"int", "float"} else ("switch" if kind == "bool" else ("datetime" if kind in {"datetime", "date"} else "input"))
        fields.append({
            "prop": col["name"],
            "label": col.get("comment") or col["name"],
            "control": control,
            "required": not col.get("nullable") and not col.get("identity") and not col.get("pk"),
            "maxLength": col.get("len") if kind == "str" and col.get("len") else None,
        })
    import json
    return f"```json\n{json.dumps({'table': tname, 'fields': fields}, ensure_ascii=False, indent=2)}\n```"


@sql_tool
def build_route_config_queries() -> str:
    """Build route configuration health checks for inverted limits, missing tighten points and version drift."""
    return """## 参数上下限倒挂
```sql
SELECT RouteID, RouteProcessID, ProcessCode, ParamterMapCode, Location,
       LowerControlLimit, UpperControlLimit
FROM [Pack_RouteProcessParameter]
WHERE IsDeleted = 0 AND LowerControlLimit IS NOT NULL AND UpperControlLimit IS NOT NULL
  AND LowerControlLimit > UpperControlLimit;
```
## 拧紧参数倒挂
```sql
SELECT RouteCode, ProcessCode, ProcessName,
       ScrewTorqueMin, ScrewTorqueMax, ScrewAngleMin, ScrewAngleMax,
       ScrewElectricMin, ScrewElectricMax
FROM [Pack_RouteProcess]
WHERE IsDeleted = 0
  AND ((ScrewTorqueMin IS NOT NULL AND ScrewTorqueMax IS NOT NULL AND ScrewTorqueMin > ScrewTorqueMax)
    OR (ScrewAngleMin IS NOT NULL AND ScrewAngleMax IS NOT NULL AND ScrewAngleMin > ScrewAngleMax)
    OR (ScrewElectricMin IS NOT NULL AND ScrewElectricMax IS NOT NULL AND ScrewElectricMin > ScrewElectricMax));
```
## 路线版本
```sql
SELECT RouteCode, RouteName, ProductType, Version, IsEnable, CreateTime
FROM [Pack_Route]
WHERE IsDeleted = 0
ORDER BY RouteCode, Version DESC;
```
> 本库没有路线发布状态机表；“版本漂移”只能比较路线版本、工站参数版本和生产记录版本，不能假装有发布审批链。"""


@sql_tool
def inspect_pack_barcode(barcode: str) -> str:
    """Inspect a pack barcode position by position and produce rule/date/43-multiplier lookup SQL. It does not claim validation without rule rows."""
    code = barcode.strip()
    digits = re.findall(r"\d{6,8}", code)
    lines = [
        "# 条码结构检查",
        f"- 总长度：{len(code)}",
        f"- 原文：`{code}`",
        "- 逐位：" + " ".join(f"{i}:{ch}" for i, ch in enumerate(code, 1)),
        f"- 日期候选片段：{', '.join(digits) or '未识别'}",
        "",
        "## 需查询的规则",
        "```sql",
        "SELECT * FROM [Pack_BatteryCodeRule] WHERE IsDeleted = 0;",
        "SELECT * FROM [Pack_BatteryDateRule] WHERE IsDeleted = 0 ORDER BY Position;",
        "SELECT * FROM [Pack_BatteryMagnificationRule] WHERE IsDeleted = 0 ORDER BY DefinedValue;",
        "SELECT * FROM [Pack_BatteryNameplateRule] WHERE IsEnabled = 1 ORDER BY RuleVersion DESC;",
        "```",
        "> 没有规则数据行时，只能报告结构候选，不能断言条码合法或校验位正确。",
    ]
    return "\n".join(lines)


@sql_tool
def build_ddl_migration(table: str, change: str) -> str:
    """Generate a review-only SQL Server migration skeleton for an added nullable column, including impact checks and rollback."""
    try:
        tname = dictionary.short(dictionary.get_table(table)["table"])
    except Exception as exc:
        return f"表无效：{exc}"
    match = re.match(r"\s*(?:add|新增)\s+(?:column\s+)?\[?([A-Za-z_][A-Za-z0-9_]*)\]?\s+([A-Za-z]+(?:\([^)]*\))?)", change, re.I)
    if not match:
        return "请用 `add 列名 类型` 描述，例如 `add SourceSystem nvarchar(32)`。"
    column, sql_type = match.group(1), match.group(2)
    return f"""```sql
-- 1) 现状与依赖核对（只读）
SELECT c.name, t.name AS type_name, c.max_length, c.is_nullable
FROM sys.columns c JOIN sys.types t ON t.user_type_id = c.user_type_id
WHERE c.object_id = OBJECT_ID(N'[{tname}]') ORDER BY c.column_id;

-- 2) 变更（低峰期执行，建议 ONLINE 索引维护策略）
ALTER TABLE [{tname}] ADD [{column}] {sql_type} NULL;
GO

-- 3) 回滚
ALTER TABLE [{tname}] DROP COLUMN [{column}];
```

> 迁移前必须核对同名列影响面、接口契约、视图/存储过程、上位机读写和打印数据源；历史大表需评估锁与日志增长。工具不自动执行 DDL。"""


@sql_tool
def build_dashboard_queries(domain: str = "quality") -> str:
    """Return a KPI-to-SQL starter pack for quality, oee, trace, integration or print dashboards."""
    packs = {
        "quality": """FPY：按电池包首次测试事件计算；NG Pareto：按 TestResult/Station/Equipment 分层；Cpk：导出实测值离线计算。""",
        "oee": """节拍：`Pack_RouteProcessLifeCycle` 按 `StepLevel` 分层；产量：`Pack_StationCrossInfo` 去重电池包；返修：ExecutionType。完整 OEE 缺少计划停机数据。""",
        "trace": """在制分布：`Pack_BatteryPackInfo.NowPosition`；追溯覆盖：生命周期与测试事件齐套率；卡站：超时未出站。""",
        "integration": """报工、进出站、工单接收、BH 推送按 `PushStatus/HandleStatus` 分组；伪成功要看 `ResponseCode`。""",
        "print": """任务积压按字符串 `status`；模板版本一致性比较 `template_version_id`；回执只证明发送事件。""",
    }
    return packs.get(domain.lower(), "可选 domain：quality、oee、trace、integration、print。")


ENGINEERING_TOOLS = [
    review_mes_sql,
    generate_entity_model,
    generate_repository_sql,
    generate_form_schema,
    build_route_config_queries,
    inspect_pack_barcode,
    build_ddl_migration,
    build_dashboard_queries,
]
