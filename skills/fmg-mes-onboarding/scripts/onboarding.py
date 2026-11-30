# -*- coding: utf-8 -*-
"""新人上手：领域地图、术语对照、必读清单与踩坑清单。

口径来源：``skills/fmg-mes-onboarding/SKILL.md``

`--domain` 只是过滤视图，不改变数据；术语与踩坑都来自本仓库的既定口径，
不是通用 MES 知识，写错会直接把新人带到沟里。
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

SKILL = "fmg-mes-onboarding"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("误用已弃用表", "`pitfalls` 里点名的弃用表出现在自己的 SQL 中", "重要", "按 `must-read` 换成现行表，旧表仅作历史查询", "数据管理员", "24 小时内"),
    ("口径记错（含不含返修 / 复测）", "看板数字与现场差一个口径", "重要", "以对应 SKILL.md 的口径段为准，不确定就标注「口径待确认」", "数据管理员", "24 小时内"),
    ("找不到表 / 字段", "`mes.py search` 搜不到", "提示", "换关键词再搜，或按前缀 `tables --prefix` 浏览；确实没有就登记需求", "数据管理员", "记入周报"),
]

DOMAINS = {
    "pack": ("电池包总装", ["fmg-mes-tightening", "fmg-mes-gluing", "fmg-mes-welding",
                            "fmg-mes-route-config", "fmg-mes-lifecycle"]),
    "module": ("模组/电芯", ["fmg-mes-module-cell", "fmg-mes-ocv-recipe", "fmg-mes-barcode-rule"]),
    "quality": ("质量管理", ["fmg-mes-spc-cpk", "fmg-mes-ng-rootcause", "fmg-mes-test-quality",
                             "fmg-mes-data-audit"]),
    "order": ("计划/物料", ["fmg-mes-workorder-bom", "fmg-mes-material-bind"]),
    "platform": ("平台/集成", ["fmg-mes-equipment", "fmg-mes-integration", "fmg-mes-permission",
                               "fmg-mes-ddl-impact", "fmg-mes-print-label"]),
    "analysis": ("报表/看板", ["fmg-mes-dashboard", "fmg-mes-oee", "fmg-mes-trace", "fmg-mes-dict"]),
}

TERMS = [
    ["电池包 / BatteryPack", "Pack_BatteryPackInfo", "成品件主档，条码是唯一件标识"],
    ["工步 / LifeCycle", "Pack_RouteProcessLifeCycle", "工步级事实表，节拍取 CycleSeconds"],
    ["过站 / CrossInfo", "Pack_StationCrossInfo", "进出站事件，无 IsDeleted"],
    ["进站 / StationVisit", "StationVisitId", "一次进站；统计件数应去重到这一层"],
    ["扭矩", "Pack_BatteryScrew", "按 ScrewBoltNo 逐颗记录"],
    ["FPY", "TestResult", "首次通过率，分母是尝试次数不是件数"],
    ["齐套", "Factory_BomItem.Quantity", "单包用量 × 台数 = 需求"],
    ["混档", "primary_voltage_range", "同一模组内出现多个电压档"],
    ["传导率", "前道 NG → 后道结果", "判断前道拦截还是漏判"],
]

PITFALLS = [
    "给 `LOG_*` 表加 `IsDeleted = 0` —— 这些表没有该列，直接报错。",
    "拿 Pack 良品数算所有工单进度 —— 模组/电芯没有 Pack 良品；已生产优先 ProducedQty，按 OrderType 对账。",
    "FPY 用电池包数当分母 —— 重测会被算成新件，良率虚高。",
    "孤儿检查时在主档侧筛 `IsDeleted = 0` —— 软删主档会把正常明细判成孤儿。",
    "节拍用 `EndTime - StartTime` 重算 —— 人工补录会污染，一律用 `CycleSeconds`。",
    "跨产品混用条码校验规则 —— 每个 `ProductPN` 一份 43 倍权映射。",
    "整型状态码直接当布尔用 —— 必须先 `SELECT DISTINCT` 确认语义。",
    "`TestDetail` 当普通文本 group by —— 它是 JSON，必须先解析。",
]

MUST_READ = [
    ("README.md", "项目结构与启动方式"),
    ("docs/ 下的数据字典说明", "表与字段的权威口径"),
    ("skills/fmg-mes-dict/SKILL.md", "字典技能的用法，多数分析都靠它"),
    ("skills/fmg-mes-lifecycle/SKILL.md", "工步/节拍/重复进站口径"),
    ("skills/fmg-mes-test-quality/SKILL.md", "FPY 两种分母"),
    ("skills/fmg-mes-workorder-bom/SKILL.md", "工单进度与齐套"),
    ("skills/fmg-mes-trace/SKILL.md", "全链路追溯与断点"),
    ("skills/fmg-mes-spc-cpk/SKILL.md", "CPK 需要双限"),
    ("skills/fmg-mes-permission/SKILL.md", "菜单/按钮权限编码"),
    ("skills/_shared/check_skills.py", "文档一致性检查规则"),
]

PATHS = {
    "新人": ["fmg-mes-dict", "fmg-mes-lifecycle", "fmg-mes-trace", "fmg-mes-data-audit"],
    "质量": ["fmg-mes-spc-cpk", "fmg-mes-ng-rootcause", "fmg-mes-test-quality", "fmg-mes-data-audit"],
    "工艺": ["fmg-mes-tightening", "fmg-mes-gluing", "fmg-mes-welding", "fmg-mes-route-config"],
    "计划": ["fmg-mes-workorder-bom", "fmg-mes-material-bind", "fmg-mes-oee"],
    "平台": ["fmg-mes-equipment", "fmg-mes-integration", "fmg-mes-permission", "fmg-mes-ddl-impact"],
}


def cmd_map(args):
    print("# MES 领域地图")
    print()
    print("```mermaid")
    print("graph TD")
    print('  ROOT["华翔 MES"]')
    for key, (label, skills) in DOMAINS.items():
        node = key.upper()
        print(f'  ROOT --> {node}["{label}"]')
        for skill in skills:
            safe = skill.replace("-", "_")
            print(f'  {node} --> {safe}["{skill}"]')
    print("```")
    print()
    if args.domain:
        if args.domain not in DOMAINS:
            K.fail(f"未知领域 {args.domain}，可选：{', '.join(DOMAINS)}")
        label, skills = DOMAINS[args.domain]
        print(f"## 领域 `{args.domain}` · {label}")
        print()
        print(K.md([[s, f"skills/{s}/SKILL.md"] for s in skills], ["技能", "入口"]))
    else:
        print("## 领域与技能")
        print()
        table = [[key, label, ", ".join(skills)] for key, (label, skills) in DOMAINS.items()]
        print(K.md(table, ["领域", "名称", "技能"]))
        print()
        print("> 用 `--domain pack` 只展开单个领域，输出可直接贴进文档。")
    return 0


def cmd_stats(args):
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    skills_dir = root
    if not os.path.isdir(skills_dir):
        K.fail(f"找不到 skills 目录：{skills_dir}")
    rows = []
    total_chars = 0
    total_docs = 0
    for name in sorted(os.listdir(skills_dir)):
        if name.startswith("_") or not name.startswith("fmg-mes-"):
            continue
        path = os.path.join(skills_dir, name, "SKILL.md")
        if not os.path.isfile(path):
            rows.append([name, "-", "0", "缺少 SKILL.md"])
            continue
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        total_chars += len(text)
        total_docs += 1
        scripts_dir = os.path.join(skills_dir, name, "scripts")
        count = 0
        if os.path.isdir(scripts_dir):
            count = sum(1 for f in os.listdir(scripts_dir) if f.endswith(".py"))
        rows.append([name, str(len(text)), str(count), "可执行" if count else "仅文档"])
    print(f"# 技能库规模（{total_docs} 个技能，{total_chars} 字符文档）")
    print()
    print(K.md(rows, ["技能", "SKILL.md 字符数", "脚本数", "状态"]))
    print()
    docs_only = [r[0] for r in rows if r[3] != "可执行"]
    if docs_only:
        print(f"**仅文档的技能**：{', '.join(docs_only)}")
    else:
        print("所有技能都带可执行脚本。")
    return 0


def cmd_terms(args):
    print("# 术语对照表")
    print()
    print(K.md([TERMS[i] for i in _pick(args.term)], ["术语", "落地位置", "说明"]))
    print()
    print("> 术语以本仓库口径为准，通用 MES 教材里的同名词含义可能不同。")
    return 0


def _pick(term):
    if not term:
        return range(len(TERMS))
    indexes = [i for i, row in enumerate(TERMS) if term.lower() in row[0].lower()]
    if not indexes:
        K.fail(f"没有匹配 `{term}` 的术语，试 `--term 矩阵` 之类更短的关键词")
    return indexes


def cmd_must_read(args):
    print("# 必读清单（按顺序）")
    print()
    print(K.md([[str(i + 1), path, why] for i, (path, why) in enumerate(MUST_READ)],
               ["#", "文件", "为什么"]))
    print()
    print("> 前 3 项读不完不要动手写 SQL，口径全在这几份文档里。")
    return 0


def cmd_pitfalls(args):
    print(f"# 踩坑清单（{len(PITFALLS)} 条）")
    print()
    print(K.md([[str(i + 1), text] for i, text in enumerate(PITFALLS)], ["#", "坑"]))
    print()
    print("> 每条都对应一次真实误判，写 SQL 前过一遍能省半天。")
    return 0


def cmd_path(args):
    if not args.role:
        K.fail(f"请给 `--role`，可选：{', '.join(PATHS)}")
    if args.role not in PATHS:
        K.fail(f"未知角色 {args.role}，可选：{', '.join(PATHS)}")
    skills = PATHS[args.role]
    print(f"# 学习路径 · {args.role}")
    print()
    print("```mermaid")
    print("graph LR")
    for index, skill in enumerate(skills):
        node = f"S{index}"
        print(f'  {node}["{skill}"]')
        if index:
            print(f"  S{index - 1} --> {node}")
    print("```")
    print()
    print(K.md([[str(i + 1), skill, f"skills/{skill}/SKILL.md"] for i, skill in enumerate(skills)],
               ["顺序", "技能", "入口"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="onboarding", description="新人上手材料")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("map", help="领域地图（Mermaid）")
    p.add_argument("--domain", default=None)
    p.set_defaults(func=cmd_map)

    p = sub.add_parser("stats", help="技能库规模统计")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("terms", help="术语对照")
    p.add_argument("--term", default=None)
    p.set_defaults(func=cmd_terms)

    p = sub.add_parser("must-read", help="必读清单")
    p.set_defaults(func=cmd_must_read)

    p = sub.add_parser("pitfalls", help="踩坑清单")
    p.set_defaults(func=cmd_pitfalls)

    p = sub.add_parser("path", help="按角色的学习路径")
    p.add_argument("--role", default=None)
    p.set_defaults(func=cmd_path)

    K.add_triage(sub, INCIDENTS, skill=SKILL)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "输出本仓库的领域地图（Mermaid）、术语对照、必读清单、踩坑清单与按角色的学习路径，"
            "并统计技能库规模。",
            [
                ("map", "领域地图（Mermaid）", "离线"),
                ("map --domain pack", "单领域展开", "离线"),
                ("stats", "技能库规模", "离线"),
                ("terms --term 齐套", "术语对照", "离线"),
                ("must-read", "必读清单", "离线"),
                ("pitfalls", "踩坑清单", "离线"),
                ("path --role 质量", "学习路径", "离线"),
            ],
            tables=[],
            notes=["`stats` 会扫描 skills/ 目录，需要在仓库根目录运行。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
