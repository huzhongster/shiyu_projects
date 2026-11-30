# -*- coding: utf-8 -*-
"""标签打印链路排障。

口径来源：``skills/fmg-mes-print-label/SKILL.md``

链路：`Print_Template` → `Print_TemplateDraft` → `Print_TemplateVersion` → `Print_Job`
→ `Print_JobReceipt` → `Print_Printer`。打不出来时按这条链路逐段确认，
不要直接从打印机往上猜。

* 幂等：同 `idempotency_key` 多条且 `request_hash` 不同 = 重复提交但内容不同（最危险）；
* 版本漂移：`created_at > published_at + 1h` 说明改了草稿但没重新发布；
* 字段缺失：模板引用的字段在 `data_source` schema 里不存在；
* 纸张/分辨率：`paper_size` 与 `dpi` 不匹配会打出缩放或截断的标签。
"""
import argparse
import os
import sys
from datetime import timedelta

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

SKILL = "fmg-mes-print-label"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("打印链路断点", "`chain` 显示某环节无响应", "阻断", "出货暂停：打不出标签就无法发货，按链路逐段排查（模板 → 数据 → 打印机）", "IT", "立即"),
    ("幂等键冲突（同包重复打印不同内容）", "`version` 命中同包多版本", "阻断", "追溯风险：锁定包码，确认哪一版为有效标签，其余作废并留证", "IT + 质量", "立即"),
    ("模板版本漂移", "`fields` / `version` 版本号 ≠ 字典登记", "重要", "同步版本并记录变更原因，避免旧模板打出旧口径", "数据管理员", "24 小时内"),
    ("标签字段为空", "`check` 命中必填字段空值", "重要", "补采数据源；补不了就停该批次打印，不要打空字段标签", "工艺", "24 小时内"),
    ("纸张 DPI / 尺寸不匹配", "`printer` 命中模板尺寸与打印机不符", "提示", "调模板尺寸或换打印机配置，先试样一张再批量", "IT", "记入周报"),
]

SQL_CHAIN = """
SELECT t.TemplateCode, t.TemplateName, d.DraftVersion, v.Version AS PublishedVersion,
       j.JobId, j.IdempotencyKey, j.RequestHash, j.JobStatus, j.CreatedAt,
       r.ReceiptStatus, p.PrinterName, p.PaperSize, p.Dpi
FROM Print_Template t
LEFT JOIN Print_TemplateDraft d ON d.TemplateId = t.Id
LEFT JOIN Print_TemplateVersion v ON v.TemplateId = t.Id AND v.IsPublished = 1
LEFT JOIN Print_Job j ON j.TemplateCode = t.TemplateCode
LEFT JOIN Print_JobReceipt r ON r.JobId = j.JobId
LEFT JOIN Print_Printer p ON p.PrinterName = j.PrinterName
WHERE t.IsDeleted = 0;
"""


def cmd_check(args):
    rows = K.read_rows(args.csv)
    print(f"# 打印链路体检（{len(rows)} 行）")
    print()
    stages = [
        ("模板", ("TemplateCode", "TemplateName")),
        ("草稿", ("DraftVersion",)),
        ("已发布版本", ("PublishedVersion", "Version")),
        ("打印任务", ("JobId",)),
        ("打印机回执", ("ReceiptStatus",)),
    ]
    table = []
    for label, names in stages:
        col = None
        for name in names:
            try:
                col = K.column(rows, name)
                break
            except SystemExit:
                continue
        if not col:
            table.append([label, "-", "-", "字段不存在"])
            continue
        filled = sum(1 for row in rows if str(K.field(row, col, default="")).strip() not in {"", "NULL", "None"})
        table.append([label, col, str(filled), "正常" if filled else "全部为空"])
    print(K.md(table, ["环节", "字段", "有值行数", "判定"]))
    print()
    empty = [row[0] for row in table if row[3] != "正常"]
    if empty:
        print(f"**断点环节**：{', '.join(empty)} —— 从最早为空的环节开始查。")
    else:
        print("链路上每个环节都有数据，问题更可能在打印机侧或模板渲染。")
    return 0


def cmd_chain(args):
    print("# 打印链路")
    print()
    print("```mermaid")
    print("graph LR")
    print('  T["Print_Template"] --> D["Print_TemplateDraft"]')
    print('  D --> V["Print_TemplateVersion(已发布)"]')
    print('  V --> J["Print_Job"]')
    print('  J --> R["Print_JobReceipt"]')
    print('  R --> P["Print_Printer"]')
    print("```")
    print()
    print(K.md([
        ["1", "模板在不在", "`Print_Template.IsDeleted = 0`"],
        ["2", "有没有草稿", "改了模板没保存草稿 = 什么都没变"],
        ["3", "发布了吗", "有草稿没发布，线上仍是旧版本"],
        ["4", "任务生成了吗", "没有 `Print_Job` 说明前端没触发"],
        ["5", "回执成功吗", "有任务无成功回执 = 打印机/驱动问题"],
    ], ["步", "确认", "字段"]))
    print()
    K.sql_block("链路合表查询", SQL_CHAIN, ["每一段都 LEFT JOIN，缺哪段一目了然。"])
    return 0


def cmd_fields(args):
    rows = K.read_rows(args.csv)
    template_col = None
    for name in ("TemplateCode", "TemplateName"):
        try:
            template_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    field_col = K.column(rows, "FieldName", "Field", "Placeholder")
    source_col = None
    for name in ("DataSourceField", "SourceField", "SchemaKey"):
        try:
            source_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    if not source_col:
        K.fail("CSV 需要数据源字段列（DataSourceField/SourceField/SchemaKey）")
    issues = []
    for row in rows:
        field = str(K.field(row, field_col, default="")).strip()
        source = str(K.field(row, source_col, default="")).strip()
        if not source:
            issues.append([str(K.field(row, template_col, default="-")) if template_col else "-",
                           field, "数据源里没有该字段"])
        elif field and source and field != source:
            issues.append([str(K.field(row, template_col, default="-")) if template_col else "-",
                           f"{field} → {source}", "模板字段与实际字段名不一致（大小写或拼写）"])
    print(f"# 模板字段映射检查（{len(rows)} 个占位符）")
    print()
    print(K.md(issues[:30], ["模板", "字段", "问题"]) if issues else "所有占位符都能在数据源里找到。")
    print()
    print("> 字段缺失时标签上会打印成空白，不会报错——这是最容易漏的一类问题。")
    return 0


def cmd_version(args):
    rows = K.read_rows(args.csv)
    key_col = K.column(rows, "IdempotencyKey", "Idempotencykey", "Key")
    hash_col = None
    for name in ("RequestHash", "request_hash", "BodyHash"):
        try:
            hash_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    created_col = None
    for name in ("CreatedAt", "created_at", "CreateTime"):
        try:
            created_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    published_col = None
    for name in ("PublishedAt", "published_at", "PublishTime"):
        try:
            published_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    dup_keys = {}
    for row in rows:
        key = str(K.field(row, key_col, default="")).strip()
        if not key:
            continue
        entry = dup_keys.setdefault(key, {"count": 0, "hashes": set()})
        entry["count"] += 1
        if hash_col:
            entry["hashes"].add(str(K.field(row, hash_col, default="")).strip())
    risky = []
    safe = []
    for key, entry in dup_keys.items():
        if entry["count"] <= 1:
            continue
        if len(entry["hashes"]) > 1:
            risky.append([key, str(entry["count"]), str(len(entry["hashes"]))])
        else:
            safe.append([key, str(entry["count"])])
    print("# 幂等与版本漂移检查")
    print()
    print(K.md([
        ["唯一幂等键", str(len(dup_keys))],
        ["重复键（内容不同）", str(len(risky))],
        ["重复键（内容相同）", str(len(safe))],
    ], ["指标", "值"]))
    print()
    if risky:
        print("## 重复键且内容不同（高危）")
        print()
        print(K.md(risky[:20], ["幂等键", "条数", "不同内容数"]))
        print()
        print("> 同一幂等键出现不同报文，说明客户端重试时改了内容，会导致重复打印不一致的标签。")
    if created_col and published_col:
        drift = 0
        samples = []
        for row in rows:
            created = K.parse_dt(K.field(row, created_col))
            published = K.parse_dt(K.field(row, published_col))
            if created and published and created > published + timedelta(hours=1):
                drift += 1
                if len(samples) < 10:
                    samples.append([created.strftime("%m-%d %H:%M"), published.strftime("%m-%d %H:%M")])
        print()
        print(f"## 版本漂移：{drift} 行草稿时间晚于发布时间 1 小时以上")
        print()
        if samples:
            print(K.md(samples, ["草稿时间", "发布时间"]))
            print()
            print("> 改了草稿但没重新发布，线上标签仍是旧版本。")
    return 0


def cmd_printer(args):
    rows = K.read_rows(args.csv)
    name_col = K.column(rows, "PrinterName", "Name")
    paper_col = None
    for name in ("PaperSize", "paper_size", "MediaSize"):
        try:
            paper_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    dpi_col = None
    for name in ("Dpi", "DPI", "Resolution"):
        try:
            dpi_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    issues = []
    table = []
    for row in rows:
        name = str(K.field(row, name_col, default="-"))
        paper = str(K.field(row, paper_col, default="")).strip() if paper_col else ""
        dpi = K.as_int(K.field(row, dpi_col)) if dpi_col else None
        table.append([name, paper or "-", "-" if dpi is None else str(dpi)])
        if paper and dpi:
            if paper.upper().startswith("A4") and dpi < 200:
                issues.append([name, f"A4 + {dpi}dpi", "分辨率偏低，条码可能扫不出"])
            elif paper.upper().startswith(("40X30", "50X30", "60X40")) and dpi > 300:
                issues.append([name, f"{paper} + {dpi}dpi", "小标签高分辨率，打印速度会很慢"])
    print(f"# 打印机配置（{len(rows)} 台）")
    print()
    print(K.md(table, ["打印机", "纸张", "DPI"]) if table else "（无数据）")
    print()
    print(K.md(issues, ["打印机", "配置", "风险"]) if issues else "纸张与分辨率搭配合理。")
    print()
    print("> 纸张与 DPI 不匹配不会报错，只会打出缩放或截断的标签。")
    return 0


def cmd_sql(args):
    K.sql_block("打印链路合表", SQL_CHAIN)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="print-label", description="标签打印排障")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("check", help="链路分段体检")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("chain", help="链路图与五步排查")
    p.set_defaults(func=cmd_chain)

    p = sub.add_parser("fields", help="模板字段映射")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_fields)

    p = sub.add_parser("version", help="幂等键与版本漂移")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("printer", help="打印机纸张/DPI 配置")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_printer)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印链路 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "沿模板→草稿→发布版本→任务→回执→打印机 逐段排查标签打不出来的问题，"
            "并检查字段映射、幂等键重复与版本漂移。",
            [
                ("check --csv chain.csv", "链路分段体检", "离线"),
                ("chain", "链路图与五步排查", "-"),
                ("fields --csv fields.csv", "字段映射", "离线"),
                ("version --csv job.csv", "幂等/版本漂移", "离线"),
                ("printer --csv printer.csv", "纸张与 DPI", "离线"),
                ("sql", "打印链路 SQL", "需取数"),
            ],
            tables=["Print_Template", "Print_TemplateDraft", "Print_TemplateVersion",
                    "Print_Job", "Print_JobReceipt", "Print_Printer"],
            notes=["字段缺失只会打出空白，不会报错。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
