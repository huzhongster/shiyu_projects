# -*- coding: utf-8 -*-
"""元技能④：按 CSV 字段元信息**生成 Python 分析代码**并执行。

输入一份 CSV（推荐来自 ``fmg-mes-csv-export``），本技能：

1. ``plan``：读表头 + 抽样，按**列的元信息**判断每列是数值 / 分类 / 时间 / 标识，
   决定该列能做哪些分析（分布、Cpk、Pareto、趋势、分组对比）；
2. ``gen``：生成一份**自包含、可读、可改**的 Python 脚本（只 import 标准库白名单）；
3. ``run``：生成 + 执行 + 输出结论（一次调用完成，省技能调用预算）。

生成的脚本落在 ``log/output/codegen-<时间戳>/analyze.py``，**不会**写进项目根或
``skills/``。执行环境受限：只用 ``csv/sys/math/statistics/json/argparse/datetime/
collections``。

用法::

    python skills/fmg-mes-analysis-codegen/scripts/codegen.py                # 总览
    python skills/fmg-mes-analysis-codegen/scripts/codegen.py metrics        # 可用指标
    python skills/fmg-mes-analysis-codegen/scripts/codegen.py plan --csv x.csv
    python skills/fmg-mes-analysis-codegen/scripts/codegen.py gen  --csv x.csv
    python skills/fmg-mes-analysis-codegen/scripts/codegen.py run  --csv x.csv --metric all
    python skills/fmg-mes-analysis-codegen/scripts/codegen.py run  --csv x.csv --metric cpk --lsl 3.8 --usl 4.2
"""
import argparse
import csv as _csv
import json
import os
import re
import subprocess
import sys
import time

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

import dbkit as D  # noqa: E402
import skillkit as K  # noqa: E402

SKILL = "fmg-mes-analysis-codegen"

INCIDENTS = [
    ("CSV 不存在或为空",
     "报「文件不存在」/「CSV 只有表头」", "阻断",
     "先用 `fmg-mes-csv-export export` 落盘；不要手工造 CSV", "数据管理员", "立即"),
    ("全列被判定为常量",
     "`plan` 输出里 `可用列` 为空", "重要",
     "该 CSV 在时间窗内没有变化（可能只导了一份快照）；换时间窗或换列重导", "数据管理员", "24 小时内"),
    ("Cpk 未计算",
     "输出「未给 LSL/USL，跳过 Cpk」", "提示",
     "从工艺卡/限值表拿上下限，用 `--lsl/--usl` 重跑；不要凭空设限值", "工艺", "记入周报"),
    ("样本量过小",
     "输出里 `N < 30` 告警", "重要",
     "Cpk/合格率在 N<30 时不可信：扩大时间窗，或只报描述统计不下能力结论", "工艺", "24 小时内"),
    ("生成脚本执行失败",
     "输出含 Traceback", "提示",
     "`gen` 出脚本后手工检查；把失败原文上报 IT，不要因此改结论", "数据管理员", "记入周报"),
]

#: 生成脚本允许使用的 import（白名单，防「生成的代码偷偷连库/发请求」）。
IMPORT_WHITELIST = ("csv", "sys", "math", "statistics", "json", "argparse",
                    "datetime", "collections")

#: 可用指标。
METRICS = {
    "describe": "数值列描述统计（N / 均值 / 标准差 / CV / 分位数 / 异常值）",
    "hist": "数值列 10 段 ASCII 直方图（看双峰 = 混批）",
    "cpk": "过程能力 Cp / Cpk / Ppk（需要 LSL/USL）",
    "pareto": "分类列取值分布 + 累计占比（不良 Top-N）",
    "group": "按分组列对比（每组 N / 均值 / 标准差 / Cpk）",
    "quality": "合格率（自动识别 Result 类列，1/2 与 OK/NG 都能认）",
}

_NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")
_RESULT_HINTS = ("result", "status", "judge", "结论", "判定")
#: 只有**整词**才算标识列（否则 `GlueWidth` 里的 `id` 会被误判成 ID）。
_HARD_ID_TOKENS = ("id", "no", "barcode", "serial", "sn", "guid", "uuid")
#: `xxxCode` 既可能是编码分组列（`ProgramCode`）也可能是流水号：只近乎唯一时才剔。
_SOFT_ID_TOKENS = ("code",)
_CODE_TYPES = ("int", "bigint", "smallint", "tinyint")


def _last_token(name: str) -> str:
    tokens = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]*|[a-z]+|\d+", str(name))
    return tokens[-1].lower() if tokens else ""


def _is_id_name(name: str) -> bool:
    return _last_token(name) in _HARD_ID_TOKENS


def _is_soft_id_name(name: str) -> bool:
    return _last_token(name) in _SOFT_ID_TOKENS


# ------------------------------------------------------------------ 读 CSV

def _read(csv_path: str, limit: int | None = None) -> tuple[list[str], list[list[str]]]:
    if not os.path.isfile(csv_path):
        K.fail(f"文件不存在：{csv_path}")
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        reader = _csv.reader(handle)
        try:
            header = next(reader)
        except StopIteration:
            K.fail(f"CSV 只有表头或为空：{csv_path}")
        rows = []
        for row in reader:
            rows.append(row)
            if limit and len(rows) >= limit:
                break
    if not header:
        K.fail(f"CSV 表头为空：{csv_path}")
    return header, rows


def _meta_path(csv_path: str) -> str:
    """导出时写的 ``.meta.json``（有则用它的表名去查字典，补列注释）。"""
    return os.path.splitext(csv_path)[0] + ".meta.json"


def _column_meta_map(csv_path: str) -> dict[str, dict]:
    """从导出元信息 + 数据字典补齐列的注释/类型（用于判断枚举与限值）。"""
    meta: dict[str, dict] = {}
    table = ""
    side = D.read_meta(csv_path)
    if side:
        table = str(side.get("table") or "")
    if not table:
        return meta
    try:
        for col in D.columns(table):
            meta[str(col["name"])] = col
    except Exception:
        return meta
    return meta


def _kind(name: str, values: list[str], meta: dict) -> str:
    """判定列类型：numeric / categorical / datetime / id / empty。

    ``meta`` 来自数据字典（``type`` / ``comment``），是本技能「按元信息生成代码」的核心：
    字典里是 int 且取值很少的列（如 ``ProgramCode``）是**编码**而不是量值，必须当分类用。
    """
    filled = [v for v in values if v not in ("", None)]
    if not filled:
        return "empty"
    numeric_hits = sum(1 for v in filled if _NUMERIC_RE.match(str(v).strip()))
    distinct = len(set(filled))
    if numeric_hits >= max(1, int(len(filled) * 0.95)):
        declared = str((meta or {}).get("type") or "").lower()
        if _is_id_name(name):
            return "id"  # 自增/外键类主键，算均值毫无意义
        if _is_soft_id_name(name) and distinct > len(filled) * 0.9:
            return "id"  # `xxxCode` 近乎唯一（流水号而不是分组编码）
        if declared in _CODE_TYPES and distinct <= 30:
            return "categorical"  # `ProgramCode` 是编码不是量值：当分类用
        return "numeric"
    if re.search(r"(Time|Date|At)$", name):
        return "datetime"
    return "categorical"


def _infer(header: list[str], rows: list[list[str]], csv_path: str) -> list[dict]:
    """逐列推断类型与可用性；常量列/全空列直接标死。"""
    meta = _column_meta_map(csv_path)
    total = len(rows) or 1
    out = []
    for index, name in enumerate(header):
        values = [row[index] if index < len(row) else "" for row in rows]
        filled = [v for v in values if v not in ("", None)]
        distinct = len(set(filled))
        item = {
            "column": str(name),
            "kind": _kind(str(name), values, meta.get(str(name)) or {}),
            "non_null": len(filled),
            "null_ratio": round(1 - len(filled) / total, 4),
            "distinct": distinct,
            "constant": bool(filled) and distinct == 1,
            "all_null": not filled,
            "comment": str((meta.get(str(name)) or {}).get("comment") or ""),
        }
        item["usable"] = not item["all_null"] and not item["constant"] and item["kind"] != "id"
        out.append(item)
    return out


# ------------------------------------------------------------------ 规划

def _plan(csv_path: str, limit: int = 500) -> dict:
    header, rows = _read(csv_path, limit=limit)
    columns = _infer(header, rows, csv_path)
    total_rows = max(1, len(rows))
    plan = {
        "csv": os.path.abspath(csv_path),
        "sampled_rows": total_rows,
        "columns": columns,
        "numeric": [c["column"] for c in columns if c["kind"] == "numeric" and c["usable"]],
        "categorical": [c["column"] for c in columns
                        if c["kind"] == "categorical" and c["usable"]],
        "datetime": [c["column"] for c in columns if c["kind"] == "datetime" and c["usable"]],
        "skipped": [c["column"] for c in columns if not c["usable"]],
    }
    plan["group_candidates"] = [
        c for c in plan["categorical"] + plan["datetime"]
        if 1 < next(x["distinct"] for x in columns if x["column"] == c) <= 30
    ]
    plan["result_columns"] = [
        c for c in plan["categorical"]
        if any(hint in c.lower() for hint in _RESULT_HINTS)
    ]
    return plan


def cmd_plan(args) -> int:
    plan = _plan(args.csv, limit=args.sample)
    print(f"# 分析规划 · `{os.path.basename(plan['csv'])}`（抽样 {plan['sampled_rows']} 行）")
    print()
    print("| 列 | 类型 | 非空 | 空值率 | distinct | 结论 | 注释 |")
    print("|---|---|---|---|---|---|---|")
    for item in plan["columns"]:
        if item["all_null"]:
            verdict = "**全空·跳过**"
        elif item["constant"]:
            verdict = "**常量·跳过**"
        elif item["kind"] == "id":
            verdict = "标识列·跳过"
        else:
            verdict = "可用"
        comment = item["comment"][:18] + ("…" if len(item["comment"]) > 18 else "")
        print(f"| `{item['column']}` | {item['kind']} | {item['non_null']} | "
              f"{item['null_ratio']:.1%} | {item['distinct']} | {verdict} | {comment or '-'} |")
    print()
    print("## 可做的分析")
    print()
    print(f"- 数值列（描述统计 / 直方图 / Cpk / 分组对比）：{', '.join(f'`{c}`' for c in plan['numeric']) or '（无）'}")
    print(f"- 分类列（Pareto / 合格率）：{', '.join(f'`{c}`' for c in plan['categorical'][:10]) or '（无）'}")
    print(f"- 时间列（趋势）：{', '.join(f'`{c}`' for c in plan['datetime']) or '（无）'}")
    print(f"- 跳过的列：{', '.join(f'`{c}`' for c in plan['skipped'][:12]) or '（无）'}")
    if plan["result_columns"]:
        print(f"- 疑似判定列：{', '.join(f'`{c}`' for c in plan['result_columns'])}")
    if plan["group_candidates"]:
        print(f"- 可用的分组列（2~30 个取值）：{', '.join(f'`{c}`' for c in plan['group_candidates'][:8])}")
    print()
    if not plan["numeric"] and not plan["categorical"]:
        print("> **没有任何可用列**：这份 CSV 在时间窗内没有变化。换时间窗或换列重导，"
              "不要在这样的数据上出结论。")
        return 0
    print("## 建议命令")
    print()
    print("```bash")
    target = plan["numeric"][0] if plan["numeric"] else ""
    print(f"python skills/fmg-mes-analysis-codegen/scripts/codegen.py run --csv {args.csv} "
          f"--metric all" + (f" --col {target}" if target else ""))
    print("```")
    return 0


# ------------------------------------------------------------------ 生成

_TEMPLATE = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本文件由 fmg-mes-analysis-codegen 生成于 @@GENERATED_AT@@。

数据源 : @@CSV@@
分组列 : @@GROUP@@
数值列 : @@NUMERIC@@
分类列 : @@CATEGORICAL@@
限值   : @@LIMITS@@
跳过   : @@SKIPPED@@   (全空/常量/标识列，参与结论会出错)

只依赖 Python 标准库；可直接阅读、修改、再跑：

    python analyze.py
"""
import csv
import json
import math
import statistics
import sys

CSV_PATH = @@CSV_LITERAL@@
GROUP_COL = @@GROUP_LITERAL@@
NUMERIC_COLS = @@NUMERIC_LITERAL@@
CATEGORICAL_COLS = @@CATEGORICAL_LITERAL@@
DATETIME_COLS = @@DATETIME_LITERAL@@
LIMITS = @@LIMITS_LITERAL@@
RESULT_COLS = @@RESULT_LITERAL@@
SKIPPED = @@SKIPPED_LITERAL@@
METRICS = @@METRICS_LITERAL@@


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return [row for row in reader]


def to_number(value):
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def values_of(rows, column):
    return [to_number(row.get(column)) for row in rows]


def histogram(values, bins=10):
    clean = [v for v in values if v is not None]
    if not clean:
        return []
    low, high = min(clean), max(clean)
    if high == low:
        return [(low, high, len(clean))]
    width = (high - low) / bins
    counts = [0] * bins
    for value in clean:
        index = int((value - low) / width)
        counts[min(index, bins - 1)] += 1
    return [(low + i * width, low + (i + 1) * width, counts[i]) for i in range(bins)]


def describe(values):
    clean = [v for v in values if v is not None]
    if not clean:
        return None
    ordered = sorted(clean)
    mean = statistics.fmean(clean)
    stdev = statistics.stdev(clean) if len(clean) > 1 else 0.0
    def pct(p):
        index = (len(ordered) - 1) * p
        low = math.floor(index)
        high = math.ceil(index)
        if low == high:
            return ordered[low]
        return ordered[low] + (ordered[high] - ordered[low]) * (index - low)
    q1, q3 = pct(0.25), pct(0.75)
    iqr = q3 - q1
    outliers = [v for v in clean if v < q1 - 1.5 * iqr or v > q3 + 1.5 * iqr]
    return {
        "n": len(clean),
        "mean": mean,
        "stdev": stdev,
        "cv": (stdev / mean) if mean else None,
        "min": ordered[0],
        "p25": q1,
        "p50": pct(0.5),
        "p75": q3,
        "max": ordered[-1],
        "outliers": outliers,
    }


def capability(values, lsl, usl):
    stats = describe(values)
    if stats is None:
        return None
    sigma = stats["stdev"]
    mean = stats["mean"]
    if not sigma:
        return {"cp": None, "cpk": None, "note": "标准差为 0，Cpk 无定义（数据无波动或样本太少）"}
    cp = ((usl - lsl) / (6 * sigma)) if (lsl is not None and usl is not None) else None
    candidates = []
    if usl is not None:
        candidates.append((usl - mean) / (3 * sigma))
    if lsl is not None:
        candidates.append((mean - lsl) / (3 * sigma))
    cpk = min(candidates) if candidates else None
    return {"cp": cp, "cpk": cpk, "note": ""}


def fmt(value, digits=3):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def main():
    rows = read_rows(CSV_PATH)
    total = len(rows)
    print(f"# 分析结果 · `{CSV_PATH}`")
    print()
    print(f"- 数据行数：{total}")
    if GROUP_COL:
        print(f"- 分组列：`{GROUP_COL}`")
    if SKIPPED:
        print(f"- 已剔除（全空/常量/标识）：{', '.join('`' + c + '`' for c in SKIPPED)}")
    print()
    if total < 30:
        print(f"> **样本量告警**：N = {total} < 30，Cpk 与合格率不可信，只能作描述性参考。")
        print()

    if "describe" in METRICS and NUMERIC_COLS:
        print("## 描述统计")
        print()
        print("| 列 | N | 均值 | 标准差 | CV | min | P25 | P50 | P75 | max | 异常值 |")
        print("|---|---|---|---|---|---|---|---|---|---|---|")
        for column in NUMERIC_COLS:
            stats = describe(values_of(rows, column))
            if stats is None:
                continue
            print(f"| `{column}` | {stats['n']} | {fmt(stats['mean'])} | {fmt(stats['stdev'])} | "
                  f"{fmt(stats['cv'])} | {fmt(stats['min'])} | {fmt(stats['p25'])} | "
                  f"{fmt(stats['p50'])} | {fmt(stats['p75'])} | {fmt(stats['max'])} | "
                  f"{len(stats['outliers'])} |")
        print()

    if "hist" in METRICS and NUMERIC_COLS:
        print("## 分布（10 段直方图）")
        print()
        for column in NUMERIC_COLS:
            bins = histogram(values_of(rows, column))
            if not bins:
                continue
            peak = max(b for _l, _h, b in bins) or 1
            print(f"### `{column}`")
            print()
            for low, high, count in bins:
                bar = "#" * int(round(30 * count / peak))
                print(f"  [{low:8.3f}, {high:8.3f})  {count:6d}  {bar}")
            counts = [b for _l, _h, b in bins]
            active = [i for i, c in enumerate(counts) if c > peak * 0.6]
            if len(active) >= 2 and (active[-1] - active[0]) >= 4:
                middles = [i for i in range(active[0], active[-1] + 1) if counts[i] < peak * 0.25]
                if middles:
                    print()
                    print("> **疑似双峰**：中间存在低谷，通常是两个批次 / 两台设备 / 两套程序混在一起。"
                          "先按分组列拆开再看。")
            print()

    if "cpk" in METRICS and NUMERIC_COLS:
        print("## 过程能力")
        print()
        print("| 列 | LSL | USL | Cp | Cpk | 结论 |")
        print("|---|---|---|---|---|---|")
        for column in NUMERIC_COLS:
            limits = LIMITS.get(column) or {}
            lsl, usl = limits.get("lsl"), limits.get("usl")
            if lsl is None and usl is None:
                print(f"| `{column}` | - | - | - | - | 未给 LSL/USL，跳过 Cpk |")
                continue
            stats = capability(values_of(rows, column), lsl, usl)
            if stats is None:
                continue
            cpk = stats["cpk"]
            if cpk is None or stats["note"]:
                verdict = stats["note"] or "无法判定"
            elif cpk >= 1.33:
                verdict = "能力充足"
            elif cpk >= 1.0:
                verdict = "勉强（需改进）"
            else:
                verdict = "**不足**"
            print(f"| `{column}` | {fmt(lsl)} | {fmt(usl)} | {fmt(stats['cp'])} | "
                  f"{fmt(cpk)} | {verdict} |")
        print()

    if "pareto" in METRICS and CATEGORICAL_COLS:
        print("## 分类分布 / Pareto")
        print()
        for column in CATEGORICAL_COLS:
            counts = {}
            for row in rows:
                value = str(row.get(column) or "").strip() or "(空)"
                counts[value] = counts.get(value, 0) + 1
            ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
            total_count = sum(counts.values()) or 1
            print(f"### `{column}`")
            print()
            print("| 取值 | 次数 | 占比 | 累计 |")
            print("|---|---|---|---|")
            cumulative = 0.0
            for value, count in ordered:
                share = 100.0 * count / total_count
                cumulative += share
                print(f"| `{value}` | {count} | {share:.1f}% | {cumulative:.1f}% |")
            print()

    if "quality" in METRICS and RESULT_COLS:
        print("## 合格率")
        print()
        print("| 列 | 样本 | 合格 | 不合格 | 合格率 | 口径 |")
        print("|---|---|---|---|---|---|")
        for column in RESULT_COLS:
            counts = {}
            for row in rows:
                value = str(row.get(column) or "").strip()
                counts[value] = counts.get(value, 0) + 1
            ok_tokens = {"1", "OK", "ok", "Ok", "合格", "TRUE", "True", "true", "PASS"}
            ok = sum(c for v, c in counts.items() if v in ok_tokens)
            total_count = sum(counts.values()) or 1
            share = 100.0 * ok / total_count
            used = "1/OK 记为合格" if "1" in counts or any(t in counts for t in ok_tokens) else "无法识别合格口径"
            print(f"| `{column}` | {total_count} | {ok} | {total_count - ok} | "
                  f"{share:.2f}% | {used} |")
        print()
        print("> 合格口径按 `1`/`OK` 统计；若本库用 `2` 表示 OK，请改脚本里的 `ok_tokens`。")
        print()

    if "group" in METRICS and GROUP_COL and NUMERIC_COLS:
        print(f"## 按 `{GROUP_COL}` 分组对比")
        print()
        groups = {}
        for row in rows:
            key = str(row.get(GROUP_COL) or "").strip() or "(空)"
            groups.setdefault(key, []).append(row)
        if len(groups) > 30:
            print(f"> 分组过多（{len(groups)} 组），只显示前 30 组。")
        compare_cols = [c for c in NUMERIC_COLS if c != GROUP_COL]
        with_cpk = any(LIMITS.get(c) for c in compare_cols)
        head = "| 分组 | N | 列 | 均值 | 标准差 | min | max |" + (" Cpk |" if with_cpk else "")
        rule = "|---|---|---|---|---|---|---|" + ("---|" if with_cpk else "")
        print(head)
        print(rule)
        for key in sorted(groups, key=lambda k: -len(groups[k]))[:30]:
            subset = groups[key]
            for column in compare_cols:
                values = [to_number(row.get(column)) for row in subset]
                stats = describe(values)
                if stats is None:
                    continue
                limits = LIMITS.get(column) or {}
                cap = capability(values, limits.get("lsl"), limits.get("usl"))
                row = (f"| `{key}` | {stats['n']} | `{column}` | {fmt(stats['mean'])} | "
                       f"{fmt(stats['stdev'])} | {fmt(stats['min'])} | {fmt(stats['max'])} |")
                if with_cpk:
                    row += f" {fmt(cap['cpk'] if cap else None)} |"
                print(row)
        print()

    print("## 结论提示")
    print()
    print("- 只报了本 CSV 覆盖的列与行；跨时间窗 / 跨表的结论需要另外取数。")
    print("- 若某列在本 CSV 里是常量或全空，它**没有**参与上面的任何统计。")
    print("- 样本量 < 30 时不要用 Cpk 下能力结论。")


if __name__ == "__main__":
    sys.exit(main())
'''


def _limits_from_args(args, columns: list[str]) -> dict[str, dict]:
    """限值只来自命令行（工艺卡），不猜。多个数值列时共用一组限值。"""
    limits: dict[str, dict] = {}
    if args.lsl is None and args.usl is None:
        return limits
    targets = [args.col] if args.col else list(columns)
    for column in targets:
        limits[column] = {"lsl": args.lsl, "usl": args.usl}
    return limits


def _render(plan: dict, metrics: list[str], limits: dict[str, dict]) -> str:
    source = _TEMPLATE
    numeric = plan["numeric"]
    replace = {
        "@@GENERATED_AT@@": time.strftime("%Y-%m-%d %H:%M:%S"),
        "@@CSV@@": plan["csv"],
        "@@GROUP@@": plan.get("group") or "(未指定)",
        "@@NUMERIC@@": ", ".join(numeric) or "(无)",
        "@@CATEGORICAL@@": ", ".join(plan["categorical"]) or "(无)",
        "@@LIMITS@@": json.dumps(limits, ensure_ascii=False) if limits else "(未给)",
        "@@SKIPPED@@": ", ".join(plan["skipped"]) or "(无)",
        "@@CSV_LITERAL@@": json.dumps(plan["csv"], ensure_ascii=False),
        "@@GROUP_LITERAL@@": json.dumps(plan.get("group"), ensure_ascii=False),
        "@@NUMERIC_LITERAL@@": json.dumps(numeric, ensure_ascii=False),
        "@@CATEGORICAL_LITERAL@@": json.dumps(plan["categorical"], ensure_ascii=False),
        "@@DATETIME_LITERAL@@": json.dumps(plan["datetime"], ensure_ascii=False),
        "@@LIMITS_LITERAL@@": json.dumps(limits, ensure_ascii=False),
        "@@RESULT_LITERAL@@": json.dumps(plan["result_columns"], ensure_ascii=False),
        "@@SKIPPED_LITERAL@@": json.dumps(plan["skipped"], ensure_ascii=False),
        "@@METRICS_LITERAL@@": json.dumps(metrics, ensure_ascii=False),
    }
    for key, value in replace.items():
        source = source.replace(key, value)
    _check_imports(source)
    return source


def _check_imports(source: str) -> None:
    """生成的代码只允许白名单 import（防止「动态生成」变成任意代码执行）。"""
    for line in source.splitlines():
        stripped = line.strip()
        if not stripped.startswith(("import ", "from ")):
            continue
        module = re.split(r"[\s.]+", stripped.split()[1])[0] if len(stripped.split()) > 1 else ""
        if module not in IMPORT_WHITELIST:
            K.fail(f"生成脚本出现非白名单 import：{stripped}（允许：{', '.join(IMPORT_WHITELIST)}）")


def _code_dir() -> str:
    """生成代码统一落在 ``log/output/codegen-<时间戳>/``（会话产物目录）。"""
    base = D.PROJECT_ROOT / "log" / "output"
    directory = base / ("codegen-" + time.strftime("%Y%m%d-%H%M%S"))
    directory.mkdir(parents=True, exist_ok=True)
    return str(directory)


def _write(source: str, out_dir: str) -> str:
    path = os.path.join(out_dir, "analyze.py")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(source)
    return path


def _resolve_metrics(raw: str) -> list[str]:
    if not raw or raw == "all":
        return list(METRICS)
    chosen = [item.strip() for item in raw.split(",") if item.strip()]
    unknown = [item for item in chosen if item not in METRICS]
    if unknown:
        K.fail(f"未知指标 {', '.join(unknown)}；可用：{', '.join(METRICS)}")
    return chosen


def _build(args) -> tuple[dict, list[str], dict[str, dict], str, str]:
    plan = _plan(args.csv)
    metrics = _resolve_metrics(args.metric)
    limits = _limits_from_args(args, plan["numeric"])
    if args.group:
        if args.group not in [c["column"] for c in plan["columns"]]:
            K.fail(f"CSV 里没有分组列 {args.group}")
        plan["group"] = args.group
    elif plan["group_candidates"] and "group" in metrics:
        plan["group"] = plan["group_candidates"][0]
    else:
        plan["group"] = None
        if "group" in metrics:
            metrics = [m for m in metrics if m != "group"]
    source = _render(plan, metrics, limits)
    out_dir = _code_dir()
    path = _write(source, out_dir)
    return plan, metrics, limits, path, source


def cmd_gen(args) -> int:
    plan, metrics, limits, path, source = _build(args)
    rel = os.path.relpath(path, D.PROJECT_ROOT)
    print("# 已生成分析脚本")
    print()
    print(f"- 脚本：`{rel}`")
    print(f"- 数据：`{plan['csv']}`")
    print(f"- 指标：{', '.join(f'`{m}`' for m in metrics)}")
    print(f"- 数值列：{', '.join(f'`{c}`' for c in plan['numeric']) or '（无）'}")
    print(f"- 分组列：`{plan['group'] or '（无）'}`")
    print(f"- 限值：{json.dumps(limits, ensure_ascii=False) if limits else '（未给，Cpk 会跳过）'}")
    print(f"- 已剔除：{', '.join(f'`{c}`' for c in plan['skipped'][:12]) or '（无）'}")
    print()
    print("## 生成的代码")
    print()
    print("```python")
    print(source.rstrip())
    print("```")
    print()
    print(D.suggest_next(f"执行：`python {rel}`").lstrip("\n"))
    return 0


def cmd_run(args) -> int:
    plan, metrics, limits, path, _source = _build(args)
    rel = os.path.relpath(path, D.PROJECT_ROOT)
    print(f"> 生成脚本：`{rel}`（指标：{', '.join(metrics)}）")
    if limits:
        print(f"> 限值：{json.dumps(limits, ensure_ascii=False)}")
    print()
    try:
        completed = subprocess.run(
            [sys.executable, path], capture_output=True, text=True, timeout=args.timeout,
            cwd=str(D.PROJECT_ROOT),
        )
    except subprocess.TimeoutExpired:
        print(f"## 执行超时（>{args.timeout}s）\n")
        print(f"CSV 行数过多。先 `fmg-mes-csv-export export --max-rows 20000` 缩小范围，"
              f"或直接跑 `python {rel}` 观察。")
        return 3 if args.strict else 0
    output = (completed.stdout or "").strip()
    error = (completed.stderr or "").strip()
    if output:
        print(output)
    if completed.returncode != 0:
        print()
        print(f"## 生成脚本执行失败（退出码 {completed.returncode}）")
        print()
        print("```text")
        print(error[:4000] or "(没有 stderr)")
        print("```")
        print()
        print(f"> 这是**生成代码的问题**，不是数据结论。脚本保留在 `{rel}` 便于复现。")
        return 3 if args.strict else 0
    if error:
        print()
        print("> 生成脚本有 stderr 输出（未影响结果）：")
        print("```text")
        print(error[:1000])
        print("```")
    return 0


def cmd_metrics(_args) -> int:
    print("# 可用指标")
    print()
    print("| 指标 | 说明 |")
    print("|---|---|")
    for name, desc in METRICS.items():
        print(f"| `{name}` | {desc} |")
    print()
    print(f"> `--metric all` 表示全部。生成的脚本只允许 import：{', '.join(IMPORT_WHITELIST)}。")
    return 0


# ------------------------------------------------------------------ 入口

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="codegen", description="元技能：按 CSV 字段元信息生成并执行 Python 分析代码")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("plan", help="按列元信息给出分析规划")
    p.add_argument("--csv", required=True)
    p.add_argument("--sample", type=int, default=500)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("gen", help="生成分析脚本并打印源码")
    p.add_argument("--csv", required=True)
    p.add_argument("--metric", default="all")
    p.add_argument("--col", default="", help="限值作用到哪一列（缺省=全部数值列）")
    p.add_argument("--group", default="")
    p.add_argument("--lsl", type=float, default=None)
    p.add_argument("--usl", type=float, default=None)
    p.set_defaults(func=cmd_gen)

    p = sub.add_parser("run", help="生成 + 执行 + 输出结论")
    p.add_argument("--csv", required=True)
    p.add_argument("--metric", default="all")
    p.add_argument("--col", default="")
    p.add_argument("--group", default="")
    p.add_argument("--lsl", type=float, default=None)
    p.add_argument("--usl", type=float, default=None)
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--strict", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("metrics", help="列出可用指标")
    p.set_defaults(func=cmd_metrics)

    K.add_triage(sub, INCIDENTS, skill=SKILL)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "按 CSV 的**字段元信息**（类型 / 空值率 / distinct / 字典注释）自动生成一份自包含的"
            " Python 分析脚本，并可直接执行：描述统计、10 段直方图（含双峰提示）、Cp/Cpk、"
            "Pareto、合格率、分组对比。常量列 / 全空列 / 标识列会被自动剔除并在结论里声明。",
            [
                ("plan --csv <文件>", "按列元信息给出分析规划（哪些列能用/跳过）", "离线"),
                ("gen --csv <文件> [--metric all] [--lsl --usl]", "生成脚本并打印源码", "离线"),
                ("run --csv <文件> [--metric all] [--col --lsl --usl]", "生成 + 执行 + 输出结论", "离线"),
                ("metrics", "列出可用指标", "离线"),
            ],
            tables=["Pack_GlueData"],
            notes=[
                "CSV 建议由 `fmg-mes-csv-export export` 产出（带 `.meta.json` 可关联字典）。",
                "生成脚本落在 `log/output/codegen-<时间戳>/analyze.py`，只允许标准库白名单 import。",
                "`--lsl/--usl` 必须来自工艺卡；不给就不算 Cpk，绝不猜限值。",
            ],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
