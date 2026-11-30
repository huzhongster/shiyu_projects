# -*- coding: utf-8 -*-
"""表结构变更影响面评估。

口径来源：``skills/fmg-mes-ddl-impact/SKILL.md``

改表前必须回答四个问题：

1. 谁在读这张表 / 这个字段（`relations()` 能给出大部分下游）；
2. `LOG_*` 表的 payload 是不是把字段名写死进了 JSON；
3. 打印模板、看板、外部接口有没有绑定字段；
4. 是否只能加列不能删列——`DROP COLUMN` 会让历史数据永久丢失。

`SYS_SchemaMigration` 目前**不在**数据字典里，涉及它时要显式说明。
"""
import argparse
import os
import sys

_d = os.path.dirname(os.path.abspath(__file__))
while True:
    _p = os.path.join(_d, "skills", "_shared")
    if os.path.isdir(_p):
        sys.path.insert(0, _p)
        break
    _parent = os.path.dirname(_d)
    if _parent == _d:
        break
    _d = _parent

import skillkit as K  # noqa: E402

SKILL = "fmg-mes-ddl-impact"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("未知下游引用", "`impact` 提示「未在字典登记但字段名相同」", "重要", "1) 全库再搜一次关键字；2) 结论里必须标注「推断」；3) 与开发确认后再改", "IT + DBA", "24 小时内"),
    ("缩短长度导致截断", "`impact` 目标列长度变短且现有数据 reten 超长", "阻断", "1) 先跑 `max(LEN(col))` 校验；2) 有超长就分批清洗或先扩列后迁移", "DBA", "立即"),
    ("改类型精度丢失（decimal / float 互转）", "`plan` 输出类型变更", "重要", "1) 在副本库验证最大小数位与极值；2) 通过后再上生产", "DBA", "24 小时内"),
    ("迁移不可回滚", "`plan` 生成的变更没有对应回滚语句", "重要", "补回滚脚本（DROP / 反向 ALTER）并在预发演练一次", "DBA", "24 小时内"),
    ("字典版本未升级", "改表后 `db_schema/sql` 未同步版本号", "提示", "同步更新 DDL 脚本与 data_dict.json，否则后续技能全部按旧结构分析", "IT", "记入周报"),
    ("大表锁表风险", "目标表行数超过 500 万", "阻断", "改走在线变更工具或分批迁移，安排在非生产窗口执行", "DBA + 生产", "立即"),
]

SQL_REFS = """
-- 视图/存储过程里引用该表的地方
SELECT o.name AS ObjectName, o.type_desc
FROM sys.sql_modules m
JOIN sys.objects o ON o.object_id = m.object_id
WHERE m.definition LIKE '%{table}%';

-- 列级依赖（SQL Server）
SELECT OBJECT_NAME(referencing_id) AS Referencing, referenced_entity_name
FROM sys.sql_expression_dependencies
WHERE referenced_entity_name = '{table}';
"""

SQL_MIGRATION = """
-- 迁移审计：现网未部署 `SYS_SchemaMigration`，先用元数据自查确认是否存在台账表
SELECT TOP 10 TABLE_SCHEMA, TABLE_NAME
FROM INFORMATION_SCHEMA.TABLES
WHERE TABLE_NAME IN ('SYS_SchemaMigration', 'SYS_DdlLog', 'SYS_DdlHistory');
"""


def _relations(table):
    try:
        lib = K.meslib()
        return lib.relations(table) or []
    except Exception as exc:  # noqa: BLE001 - 字典缺失时降级
        print(f"> 无法从数据字典读取关系（{exc}），已降级为关键字扫描。")
        return []


def cmd_impact(args):
    table = args.table
    K.table_check(table)
    print(f"# 变更影响面 · `{table}`")
    print()
    relations = _relations(table)
    if relations:
        table_rows = []
        for rel in relations:
            if isinstance(rel, dict):
                table_rows.append([str(rel.get("table") or rel.get("name") or "-"),
                                   str(rel.get("column") or rel.get("via") or "-")])
            else:
                table_rows.append([str(rel), "-"])
        print("## 字典中的关联表")
        print()
        print(K.md(table_rows, ["关联表", "关联列"]))
        print()
    if args.col:
        print(f"## 字段 `{args.col}` 专项检查")
        print()
        if table.startswith("LOG_") or "_Log" in table:
            print("- 该表是日志表，**payload 可能把字段名写死进 JSON**，"
                  "改列名不会报错但会让历史解析全部失效。")
        print("- 打印模板 / 看板 / 外部接口是否绑定该字段，需人工确认。")
        print("- 若字段被 `SYS_SchemaMigration` 记录过，回滚脚本要一起改。")
        print()
    print("## 建议执行顺序")
    print()
    print(K.md([
        ["1", "只加可空列", "向后兼容，先发布代码再补数据"],
        ["2", "加默认值", "老数据自动填充，避免 NULL 判空遗漏"],
        ["3", "写迁移脚本", "正向 + 回滚成对，编号入库"],
        ["4", "禁止 DROP COLUMN", "历史数据无法恢复，改为标记废弃"],
        ["5", "版本号 semver", "破坏性变更必须 major +1"],
    ], ["步骤", "动作", "原因"]))
    print()
    print("## 引用扫描 SQL")
    print()
    K.sql_block("引用扫描", SQL_REFS.format(table=table))
    return 0


def cmd_plan(args):
    table = args.table
    K.table_check(table)
    actions = [a.strip() for a in (args.actions or "").split(",") if a.strip()]
    print(f"# 变更计划 · `{table}`")
    print()
    if not actions:
        actions = ["add_column"]
    risk = {"add_column": ("低", "可空列 + 默认值，在线可执行"),
            "add_index": ("低", "大表建议 ONLINE=ON，避开高峰"),
            "modify_type": ("中", "变宽安全，变窄/改语义需停机 + 数据校验"),
            "drop_column": ("高", "数据不可恢复，必须走废弃流程"),
            "rename": ("高", "所有下游 SQL/模板同时失效")}
    table_rows = []
    for action in actions:
        level, note = risk.get(action, ("中", "未识别的变更类型，按中风险处理"))
        table_rows.append([action, level, note])
    print(K.md(table_rows, ["动作", "风险", "说明"]))
    print()
    print("## 回滚预案")
    print()
    print(K.md([
        ["add_column", "`ALTER TABLE ... DROP COLUMN`", "仅当该列为空时可用"],
        ["modify_type", "改回原类型", "先备份受影响行"],
        ["drop_column", "从备份表回灌", "必须提前建备份表"],
    ], ["动作", "回滚", "前置条件"]))
    print()
    print("> `SYS_SchemaMigration` 不在数据字典中，写迁移记录时字段名要以实际库为准。")
    return 0


def cmd_release(args):
    version = args.version or "1.0.0"
    parts = version.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        K.fail(f"版本号必须是 semver（x.y.z），当前 {version}")
    major, minor, patch = (int(p) for p in parts)
    print(f"# 发布版本建议 · 当前 {version}")
    print()
    print(K.md([
        ["仅加可空列 / 修文档", f"{major}.{minor}.{patch + 1}", "patch"],
        ["加索引 / 加表 / 新增接口", f"{major}.{minor + 1}.0", "minor"],
        ["删列 / 改类型 / 改语义", f"{major + 1}.0.0", "major（破坏性）"],
    ], ["变更内容", "建议版本", "级别"]))
    print()
    print("> 客户端有 `MinSupportedVersion` 校验，major 变更前要确认客户端已升级。")
    return 0


def cmd_checklen(args):
    rows = K.read_rows(args.csv)
    table_col = K.column(rows, "TableName", "Table", "表名")
    column_col = K.column(rows, "ColumnName", "Column", "字段名")
    len_col = None
    for name in ("MaxLen", "Length", "CharLength", "Precision"):
        try:
            len_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not len_col:
        K.fail("CSV 缺少长度列（MaxLen/Length）")
    issues = []
    for row in rows:
        length = K.as_int(K.field(row, len_col))
        if length is None:
            continue
        label = f"{K.field(row, table_col, default='-')}.{K.field(row, column_col, default='-')}"
        if length <= 0:
            issues.append([label, str(length), "长度非法"])
        elif length in (10, 20, 50) and "Code" in str(K.field(row, column_col, default="")):
            issues.append([label, str(length), "编码类字段长度可能不够（建议 ≥ 64）"])
        elif length < 64 and "Remark" in str(K.field(row, column_col, default="")):
            issues.append([label, str(length), "备注字段过短（建议 ≥ 200）"])
    print(f"# 字段长度体检（{len(rows)} 行）")
    print()
    print(K.md(issues[:30], ["表.字段", "长度", "建议"]) if issues else "未发现明显偏短字段。")
    print()
    print("> 变宽（varchar(50) → varchar(200)）在 SQL Server 上是在线操作；变窄需要业务校验。")
    return 0


def cmd_sql(args):
    K.sql_block("引用扫描", SQL_REFS.format(table=args.table or "<表名>"))
    K.sql_block("迁移记录", SQL_MIGRATION, ["现网没有迁移台账表，需靠 DDL 触发器或人工台账补充。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ddl-impact", description="表结构变更影响面")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("impact", help="影响面总览")
    p.add_argument("--table", required=True)
    p.add_argument("--col", default=None)
    p.set_defaults(func=cmd_impact)

    p = sub.add_parser("plan", help="变更计划与回滚")
    p.add_argument("--table", required=True)
    p.add_argument("--actions", default=None,
                   help="逗号分隔：add_column,add_index,modify_type,drop_column,rename")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("release", help="semver 版本建议")
    p.add_argument("--version", default="1.0.0")
    p.set_defaults(func=cmd_release)

    p = sub.add_parser("checklen", help="字段长度体检")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_checklen)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印引用扫描 SQL")
    p.add_argument("--table", default=None)
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "评估改表/改字段的影响面：上下游引用、日志 payload 冻结、打印模板绑定、"
            "迁移与回滚预案，并给出 semver 版本建议。",
            [
                ("impact --table Pack_TestEOL", "影响面总览", "离线"),
                ("impact --table Pack_TestEOL --col TestDetail", "字段专项", "离线"),
                ("plan --table Pack_TestEOL --actions add_column,add_index", "变更计划", "离线"),
                ("release --version 1.4.2", "版本建议", "-"),
                ("checklen --csv schema.csv", "字段长度体检", "离线"),
                ("sql --table Pack_TestEOL", "引用扫描 SQL", "需取数"),
            ],
            tables=["Pack_TestEOL", "LOG_StationCrossPushLog", "Print_Template"],
            notes=["`SYS_SchemaMigration` 不在数据字典中。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
