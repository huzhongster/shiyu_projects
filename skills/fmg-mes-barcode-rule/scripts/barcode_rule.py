# -*- coding: utf-8 -*-
"""条码规则解析与校验。

口径来源：``skills/fmg-mes-barcode-rule/SKILL.md``

* 电池包条码是 **43 倍权校验**：字符映射 `0-9 → 0..9`、`A-Z → 10..35`、`-` `_` 等特殊符按
  `Pack_BatteryMagnificationRule.DefinedValue` 查表，加权求和后 `% 43`；
* 日期段含义由「位置 + DatePart」共同决定（同一个位置上可能是 yyMMdd 也可能是 yyDDD）；
* 铭牌标签的分段用分隔符切，段数不一致通常是标签模板改了而规则没同步。
"""
import argparse
import os
import sys
from datetime import datetime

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

SKILL = "fmg-mes-barcode-rule"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("条码长度不符", "`decode <code>` 报长度与规则不一致，或 `check --csv` 长度列不齐", "阻断", "1) 该包暂停过站，人工扫码复核；2) 核对规则版本与供应商打码机；3) 补规则或要求重打码", "工艺 + 供应商质量", "立即"),
    ("字符集违规（出现 O / I 等易混字符）", "`decode` 提示非法字符", "重要", "1) 判为供应商打码问题，整批退回；2) 要求供应商换码制并出整改报告", "供应商质量", "24 小时内"),
    ("日期段非法（未来日期或超期 90 天）", "`decode` 解析出的生产日期不合理", "重要", "1) 核对打码机时钟（NTP）；2) 该码段全部人工复核，不放行", "设备 + 工艺", "24 小时内"),
    ("校验位不符", "`decode` 校验位校验失败", "阻断", "扫码即失败，流程直接断点：按不良码处理，不收料、不过站", "工艺", "立即"),
    ("多版本规则并存", "`rules` 显示同一码长有两条有效规则", "重要", "1) 指定唯一生效版本；2) 其余置为停用并留生效日期", "工艺", "24 小时内"),
    ("铭牌规则取错版本", "`nameplate` 输出与产线实际铭牌不一致", "提示", "核对铭牌表版本号，确认后更新字典；未确认前禁止改标", "数据管理员", "记入周报"),
]

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-_."
SQL_RULE = """
SELECT Id, Character, DefinedValue
FROM Pack_BatteryMagnificationRule
WHERE IsDeleted = 0
ORDER BY DefinedValue;
"""

SQL_PACKS = """
SELECT TOP 5000 Id, BatteryPackCode, BatteryPackType, WorkOrderCode, CreateTime
FROM Pack_BatteryPackInfo
WHERE IsDeleted = 0
  AND CreateTime >= '2026-10-01' AND CreateTime < '2026-12-01'
ORDER BY CreateTime DESC;
"""


def _load_weights(path):
    if not path:
        return {}
    rows = K.read_rows(path)
    char_col = K.column(rows, "Character", "Char")
    value_col = K.column(rows, "DefinedValue", "Value")
    weights = {}
    for row in rows:
        char = str(K.field(row, char_col, default="")).strip()
        value = K.as_int(K.field(row, value_col))
        if char and value is not None:
            weights[char] = value
    return weights


def _checksum(code, weights):
    total = 0
    detail = []
    for index, char in enumerate(code):
        value = weights.get(char)
        if value is None:
            value = ALPHABET.find(char)
        if value is None or value < 0:
            detail.append((char, None))
            continue
        weighted = value * index
        total += weighted
        detail.append((char, weighted))
    return total % 43, detail


def cmd_decode(args):
    code = (args.code or "").strip()
    if not code:
        K.fail("请给 `--code <条码>`")
    weights = _load_weights(args.rule_file)
    remainder, detail = _checksum(code, weights)
    print(f"# 条码解析 · `{code}`")
    print()
    print(K.md([
        ["长度", str(len(code))],
        ["权重来源", "自定义规则表" if weights else "内置 0-9A-Z"],
        ["加权和 % 43", str(remainder)],
        ["末位字符", code[-1]],
    ], ["项", "值"]))
    print()
    table = [[str(i), char, "-" if w is None else str(w)] for i, (char, w) in enumerate(detail)]
    print("## 逐位加权")
    print()
    print(K.md(table, ["位置", "字符", "加权值 = 值 × 位置"]))
    print()
    if weights:
        missing = sorted({c for c in code if c not in weights})
        if missing:
            print(f"**规则缺字符**：{', '.join(missing)} 不在规则表里，已回退内置映射。")
    else:
        print("> 未提供 `--rule-file`，使用的是内置 `0-9A-Z-_` 顺序映射；"
              "真实校验必须带规则表，否则校验位对不上。")
    return 0


def cmd_check(args):
    rows = K.read_rows(args.csv)
    code_col = K.column(rows, args.col)
    type_col = None
    if args.type_col:
        type_col = K.column(rows, args.type_col)
    weights = _load_weights(args.rule_file)
    groups = {}
    for row in rows:
        code = str(K.field(row, code_col, default="")).strip()
        if not code:
            continue
        key = str(K.field(row, type_col, default="(全部)")).strip() if type_col else "(全部)"
        groups.setdefault(key, []).append(code)
    bad_chars = {" ", "\t", "　"}
    issues = []
    lengths = {}
    for code in [str(K.field(r, code_col, default="")).strip() for r in rows]:
        if not code:
            continue
        if any(ch in bad_chars for ch in code):
            issues.append([code, "含空白字符", "首尾/中间空格会导致主键不匹配"])
        if code != code.upper():
            issues.append([code, "含小写", "建议统一大写"])
    for key, codes in groups.items():
        counter = {}
        for code in codes:
            counter[len(code)] = counter.get(len(code), 0) + 1
        lengths[key] = counter
        if len(counter) > 1:
            issues.append([key, "长度不一致", ", ".join(f"{n}位×{c}" for n, c in sorted(counter.items()))])
    print(f"# 条码批量校验（{len(rows)} 行）")
    print()
    print("## 各类型长度分布")
    print()
    table = [[key, ", ".join(f"{n}位×{c}" for n, c in sorted(counter.items()))] for key, counter in lengths.items()]
    print(K.md(table, ["类型", "长度分布"]) if table else "（无有效条码）")
    print()
    print(f"## 问题（{len(issues)} 条）")
    print()
    print(K.md(issues[:30], ["条码", "问题", "说明"]) if issues else "未发现格式问题。")
    return 0


def cmd_nameplate(args):
    rows = K.read_rows(args.csv)
    col = K.column(rows, args.col)
    counter = {}
    samples = {}
    for row in rows:
        raw = str(K.field(row, col, default="")).strip()
        parts = [p for p in raw.replace("|", ",").replace(";", ",").replace("，", ",").split(",") if p]
        counter[len(parts)] = counter.get(len(parts), 0) + 1
        samples.setdefault(len(parts), raw)
    table = [[f"{n} 段", str(c), samples.get(n, "")[:60]] for n, c in sorted(counter.items())]
    print("# 铭牌分段检查")
    print()
    print(K.md(table, ["段数", "行数", "样例"]) if table else "（无数据）")
    print()
    print("> 段数不统一说明标签模板改过而规则未同步；以出现最多的段数为基准。")
    return 0


def cmd_rules(args):
    print("# 43 倍权字符映射规则")
    print()
    print(K.md([[str(i), ch] for i, ch in enumerate(ALPHABET[:20])], ["DefinedValue", "Character"]))
    print()
    print("> 完整映射需从 `Pack_BatteryMagnificationRule` 取，见下方 SQL。")
    print()
    print("## 内置顺序（前 20 位，其余见 SQL 结果）")
    print()
    K.sql_block("校验规则取数", SQL_RULE, ["映射表是字符→定义值 1:1，不存在 ProductPN 维度；产品差异在 `Pack_BatteryDateRule` / `Pack_BatteryCodeRule`。"])
    return 0


def cmd_sql(args):
    pack = getattr(args, "pack", "all") or "all"
    if pack in ("all", "rule"):
        K.sql_block("校验规则取数", SQL_RULE)
    if pack in ("all", "packs"):
        K.sql_block("待校验条码取数", SQL_PACKS,
                    ["`check`/`nameplate` 的 `--csv` 用本块导出的 CSV。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="barcode-rule", description="条码规则解析与校验")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("decode", help="单条码解析与校验位")
    p.add_argument("--code", default=None)
    p.add_argument("--rule-file", dest="rule_file", default=None)
    p.set_defaults(func=cmd_decode)

    p = sub.add_parser("check", help="批量条码格式校验")
    p.add_argument("--csv", required=True)
    p.add_argument("--col", default="BatteryPackCode")
    p.add_argument("--type-col", dest="type_col", default=None, help="按产品/类型分组")
    p.add_argument("--rule-file", dest="rule_file", default=None)
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("nameplate", help="铭牌分段一致性")
    p.add_argument("--csv", required=True)
    p.add_argument("--col", default="NamePlate")
    p.set_defaults(func=cmd_nameplate)

    p = sub.add_parser("rules", help="规则映射说明")
    p.set_defaults(func=cmd_rules)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "解析电池包 43 倍权校验条码（逐位加权 + mod 43），批量校验长度/大小写/空白，"
            "并检查铭牌分段一致性。",
            [
                ("decode --code PACK0001 --rule-file rule.csv", "单码解析", "离线"),
                ("check --csv packs.csv --col BatteryPackCode --type-col BatteryPackType", "批量校验", "离线"),
                ("nameplate --csv packs.csv --col NamePlate", "铭牌分段", "离线"),
                ("rules", "映射说明", "-"),
                ("sql", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_BatteryMagnificationRule", "Pack_BatteryPackInfo", "Print_Template"],
            notes=["倍权映射表无 ProductPN 列，按产品区分的规则在 `Pack_BatteryDateRule`。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
