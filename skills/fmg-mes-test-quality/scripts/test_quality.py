# -*- coding: utf-8 -*-
"""测试数据质量与 FPY 统计。

口径来源：``skills/fmg-mes-test-quality/SKILL.md``

* FPY（一次通过率）= `UPPER(TestResult) = 'OK'` 的**首次测试**条数 / 总测试条数；
  分母是「测试尝试次数」而不是「电池包数」——不做这个区分就会把重测算成新件；
* 返修后通过要看 `PackStatus`/`ReworkStatus` 显式码，1/2 的语义必须先 `SELECT DISTINCT` 确认；
* `TestDetail` 是 JSON 字符串，分析前必须解析，不能当普通文本 group by。
"""
import argparse
import json
import os
import statistics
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

SKILL = "fmg-mes-test-quality"

#: 数据异常处置清单：(异常, 判定依据, 严重度, 处置, 责任角色, 时限)
INCIDENTS = [
    ("FPY 口径混淆（含不含返修 / 复测）", "`fpy` 与 `--rework` 结果差很多", "重要", "1) 明确采用哪个口径并写进报表标题；2) 对外交付统一用首次通过率", "质量", "24 小时内"),
    ("整段 LIKE 匹配 JSON 字符串", "`json-keys` 提示某字段需 LIKE 抽取", "提示", "改用 JSON 函数（`JSON_VALUE`）取键，LIKE 会误命中子串", "开发", "记入周报"),
    ("同包多次测试未取最终值", "`pack` 命中同包多条测试记录", "重要", "口径固定为「末次有效测试」，复测结论要能区分", "工艺", "24 小时内"),
    ("测试项缺失", "`schema` 显示应测项有缺列/全空", "阻断", "补测或补齐采集，缺项批次不出货", "质量", "立即"),
    ("NG 异常集中在单站", "`ng --group StationCode` 某站占比突出", "重要", "联动 `fmg-mes-ng-rootcause drill` 定位，不要只看总数", "工艺", "24 小时内"),
]

SQL_TEST = """
-- 六张测试表结构兼容；Pack_TestOCV 结构不同，不能并入。
SELECT 'Pack_TestEOL' AS TestTable, Id, BatteryPackCode, StationCode,
       TestResult, TestDetail, StartTime AS TestTime, EndTime
FROM Pack_TestEOL
WHERE IsDeleted = 0 AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
UNION ALL
SELECT 'Pack_TestBoxAir', Id, BatteryPackCode, StationCode,
       TestResult, TestDetail, StartTime, EndTime
FROM Pack_TestBoxAir
WHERE IsDeleted = 0 AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
UNION ALL
SELECT 'Pack_TestDCR', Id, BatteryPackCode, StationCode,
       TestResult, TestDetail, StartTime, EndTime
FROM Pack_TestDCR
WHERE IsDeleted = 0 AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
UNION ALL
SELECT 'Pack_TestCapacity', Id, BatteryPackCode, StationCode,
       TestResult, TestDetail, StartTime, FinishTime
FROM Pack_TestCapacity
WHERE IsDeleted = 0 AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
UNION ALL
SELECT 'Pack_TestProcessInsulate', Id, BatteryPackCode, StationCode,
       TestResult, TestDetail, StartTime, EndTime
FROM Pack_TestProcessInsulate
WHERE IsDeleted = 0 AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
UNION ALL
SELECT 'Pack_TestSoftFlashing', Id, BatteryPackCode, StationCode,
       TestResult, TestDetail, StartTime, EndTime
FROM Pack_TestSoftFlashing
WHERE IsDeleted = 0 AND StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
ORDER BY TestTime;
"""


def _result(rows):
    return K.column(rows, "TestResult", "Result", "JudgeResult")


def _is_ok(value):
    return str(value or "").strip().upper() in {"OK", "1", "1.0", "PASS", "TRUE"}


def cmd_fpy(args):
    rows = K.read_rows(args.csv)
    result_col = _result(rows)
    pack_col = K.column(rows, "BatteryPackCode", "PackCode", "SN")
    attempts = len(rows)
    first_ok = 0
    final_ok = 0
    retest_packs = 0
    seen = {}
    for row in rows:
        pack = str(K.field(row, pack_col, default="")).strip()
        ok = _is_ok(K.field(row, result_col))
        seen.setdefault(pack, []).append(ok)
        if ok:
            final_ok += 1
    for pack, results in seen.items():
        if len(results) > 1:
            retest_packs += 1
        if results and results[0]:
            first_ok += 1
    first_test_rows = None
    try:
        flag_col = K.column(rows, "IsFirstTest")
        first_test_rows = sum(1 for row in rows if str(K.field(row, flag_col, default="0")).strip() in {"1", "1.0", "true", "True"})
    except SystemExit:
        first_test_rows = None
    print("# 测试一次通过率")
    print()
    print(K.md([
        ["测试尝试次数", str(attempts)],
        ["涉及电池包数", str(len(seen))],
        ["重测包数（尝试 > 1）", str(retest_packs)],
        ["首次测试即 OK", f"{first_ok}（按包）"],
        ["首次测试行数", "-" if first_test_rows is None else str(first_test_rows)],
        ["FPY（按包首次 OK / 包数）", f"{K.pct(first_ok, len(seen))}"],
        ["一次合格率（OK 行 / 尝试次数）", f"{K.pct(final_ok, attempts)}"],
    ], ["指标", "值"]))
    print()
    print("> 两个比率的**分母不同**：按包看良率、按尝试看过程能力，汇报时要说清用哪个。")
    return 0


def cmd_pack(args):
    rows = K.read_rows(args.csv)
    pack_col = K.column(rows, "BatteryPackCode", "PackCode", "SN")
    result_col = _result(rows)
    status_col = None
    for name in ("PackStatus", "ReworkStatus", "Status"):
        try:
            status_col = K.column(rows, name)
            break
        except SystemExit:
            continue
    groups = {}
    for row in rows:
        pack = str(K.field(row, pack_col, default="")).strip()
        if not pack:
            continue
        entry = groups.setdefault(pack, {"attempts": 0, "ok": 0, "status": set()})
        entry["attempts"] += 1
        if _is_ok(K.field(row, result_col)):
            entry["ok"] += 1
        if status_col:
            entry["status"].add(str(K.field(row, status_col, default="")).strip())
    retest = [[pack, str(e["attempts"]), str(e["ok"]), ", ".join(sorted(s for s in e["status"] if s)) or "-"]
              for pack, e in groups.items() if e["attempts"] > 1]
    retest.sort(key=lambda r: -int(r[1]))
    print(f"# 电池包测试履历（{len(groups)} 包，其中重测 {len(retest)} 包）")
    print()
    print(K.md(retest[:30], ["电池包", "尝试次数", "OK 次数", "状态码"]) if retest
          else "所有电池包均为一次测试。")
    print()
    print("> 尝试次数 ≥ 3 的包建议抽查返修记录，确认是否有系统性漏判。")
    return 0


def cmd_ng(args):
    rows = K.read_rows(args.csv)
    result_col = _result(rows)
    ng_rows = [row for row in rows if not _is_ok(K.field(row, result_col))]
    if not ng_rows:
        print("# NG 分布\n\n没有 NG 记录。")
        return 0
    if args.group == "detail":
        col = K.column(ng_rows, "TestDetail")
        counter = {}
        for row in ng_rows:
            raw = str(K.field(row, col, default="")).strip()
            try:
                detail = json.loads(raw) if raw else {}
            except ValueError:
                counter["(TestDetail 非法 JSON)"] = counter.get("(TestDetail 非法 JSON)", 0) + 1
                continue
            keys = detail.get("fail_items") or detail.get("FailItems") or detail.keys()
            for item in (keys if isinstance(keys, (list, tuple)) else [keys]):
                key = str(item)
                counter[key] = counter.get(key, 0) + 1
    else:
        col = K.column(ng_rows, *{"station": ("StationCode", "Station"), "pack": ("BatteryPackCode", "PackCode")}.get(
            args.group, ("StationCode",)))
        counter = {}
        for row in ng_rows:
            key = str(K.field(row, col, default="(空)")).strip() or "(空)"
            counter[key] = counter.get(key, 0) + 1
    table = [[key, str(count), K.pct(count, len(ng_rows))] for key, count in counter.items()]
    table.sort(key=lambda r: -int(r[1]))
    print(f"# NG 分布 · 维度 = {args.group}（NG 记录 {len(ng_rows)} 条）")
    print()
    print(K.md(table[:25], [args.group, "次数", "占比"]))
    print()
    print("> TOP 1 占比 > 50% 优先处理单项；否则按「工站 × 失效项」交叉表看。")
    return 0


def cmd_json_keys(args):
    rows = K.read_rows(args.csv)
    col = K.column(rows, "TestDetail", "Detail")
    counter = {}
    bad = 0
    for row in rows:
        raw = str(K.field(row, col, default="")).strip()
        if not raw:
            bad += 1
            continue
        try:
            detail = json.loads(raw)
        except ValueError:
            bad += 1
            continue
        if not isinstance(detail, dict):
            bad += 1
            continue
        for key in detail:
            counter[str(key)] = counter.get(str(key), 0) + 1
    table = [[key, str(count), K.pct(count, len(rows))] for key, count in counter.items()]
    table.sort(key=lambda r: -int(r[1]))
    print(f"# TestDetail JSON 字段出现率（{len(rows)} 行，无法解析 {bad} 行）")
    print()
    print(K.md(table, ["字段", "出现次数", "覆盖率"]) if table else "（无可用 JSON）")
    print()
    if bad:
        print(f"> {bad} 行 TestDetail 为空或非法 JSON，先修数据再谈统计。")
    return 0


def cmd_schema(args):
    print("# 测试表建议字段（六张同构表）")
    print()
    print(K.md([
        ["BatteryPackCode", "电池包条码", "唯一件标识"],
        ["StationCode", "测试工站", "区分 EOL/DCIR 等"],
        ["TestResult", "文本 OK/NG", "统计一律 `UPPER()` 归一"],
        ["TestDetail", "JSON 明文", "失败项与实测值"],
        ["TestTime", "datetime", "FPY 分母的时间过滤字段"],
        ["RetestCount", "int", "重测次数（若无则按包聚合推算）"],
    ], ["字段", "含义", "用法"]))
    return 0


def cmd_sql(args):
    K.sql_block("测试数据取数", SQL_TEST, ["`TestResult` 是文本，比较前统一 `UPPER()`。"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="test-quality", description="测试数据质量与 FPY")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("fpy", help="一次通过率（两种分母）")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_fpy)

    p = sub.add_parser("pack", help="按电池包看测试履历/重测")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("ng", help="NG 分布")
    p.add_argument("--csv", required=True)
    p.add_argument("--group", default="station", choices=["station", "pack", "detail"])
    p.set_defaults(func=cmd_ng)

    p = sub.add_parser("json-keys", help="TestDetail JSON 字段覆盖率")
    p.add_argument("--csv", required=True)
    p.set_defaults(func=cmd_json_keys)

    p = sub.add_parser("schema", help="建议字段说明")
    p.set_defaults(func=cmd_schema)

    K.add_triage(sub, INCIDENTS, skill=SKILL)
    p = sub.add_parser("sql", help="打印取数 SQL")
    K.add_sql(p)
    p.set_defaults(func=cmd_sql)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "统计测试一次通过率（按包 / 按尝试两种口径）、重测履历、NG 分布与 `TestDetail` "
            "JSON 字段覆盖率，先保证数据可用再谈良率。",
            [
                ("fpy --csv test.csv", "两种口径的 FPY", "离线"),
                ("pack --csv test.csv", "重测履历", "离线"),
                ("ng --csv test.csv --group detail", "NG 失效项分布", "离线"),
                ("json-keys --csv test.csv", "JSON 字段覆盖率", "离线"),
                ("schema", "字段说明", "-"),
                ("sql", "打印取数 SQL", "需取数"),
            ],
            tables=["Pack_TestEOL", "Pack_TestBoxAir", "Pack_TestDCR",
                    "Pack_TestCapacity", "Pack_TestProcessInsulate",
                    "Pack_TestSoftFlashing", "Pack_BatteryPackInfo"],
            notes=["分母不同结论不同，务必在看板上标注口径。"],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
