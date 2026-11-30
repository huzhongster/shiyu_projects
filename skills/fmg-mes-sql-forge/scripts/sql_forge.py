# -*- coding: utf-8 -*-
"""元技能①：只读 SQL 生成器。

把「我要看 X 的分布 / 合格率 / Cpk 输入 / Pareto」这类需求，翻译成**列名经过
字典校验**、可直接交给 ``fmg-mes-db-read`` 或 ``fmg-mes-csv-export`` 执行的
单条 SELECT。本技能不连库、不落盘、不算数。

用法::

    python skills/fmg-mes-sql-forge/scripts/sql_forge.py                # 能力总览
    python skills/fmg-mes-sql-forge/scripts/sql_forge.py catalog        # 有哪些模板
    python skills/fmg-mes-sql-forge/scripts/sql_forge.py build --table Pack_GlueData --cols GlueSpeed,GlueWidth
    python skills/fmg-mes-sql-forge/scripts/sql_forge.py metric histogram --table Pack_GlueData --col GlueSpeed
    python skills/fmg-mes-sql-forge/scripts/sql_forge.py from-question "涂胶胶宽分布"
    python skills/fmg-mes-sql-forge/scripts/sql_forge.py lint --file q.sql
"""
import argparse
import os
import re
import sys
from typing import Sequence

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

SKILL = "fmg-mes-sql-forge"

INCIDENTS = [
    ("表名 / 列名写错",
     "`build` / `metric` 报「未知表」或「没有列」", "重要",
     "1) 按提示里的真实列名重跑；2) 先 `python skills/fmg-mes-dict/scripts/mes.py search 关键词` 定位", "数据管理员", "24 小时内"),
    ("时间窗缺失导致全表扫描",
     "`metric` 未给 `--from/--to` 且表是事件表", "重要",
     "补 `--from/--to`；事件表无时间窗会让 SQL Server 扫全表并拖垮在线业务", "数据管理员", "立即"),
    ("生成的 SQL 被守卫拒绝",
     "`lint` 输出「级别 = 阻断」", "提示",
     "按提示改写：只允许单条 SELECT/WITH、禁止写关键字、表名必须在字典中", "数据管理员", "记入周报"),
    ("日志表被加了 IsDeleted 过滤",
     "`build` 输出里出现 `LOG_*` 或 `Module_Mes*` 且带 `IsDeleted`", "提示",
     "日志表没有该列；用 `--no-soft-delete` 重新生成", "数据管理员", "记入周报"),
]

#: 模板注册表：名字 -> (说明, 必需参数, 生成函数)
TEMPLATES: dict[str, tuple[str, tuple[str, ...]]] = {
    "summary": ("单列摘要：样本量 / 最小 / 最大 / 均值 / 标准差", ("table", "col")),
    "histogram": ("单列 10 段直方图（等宽分箱，含空值剔除）", ("table", "col")),
    "passrate": ("单列判定的合格率（默认 1=OK）", ("table", "col")),
    "cpk-input": ("能力分析取数：值 + 分组列，供导出 CSV 后算 Cp/Cpk", ("table", "col")),
    "pareto": ("分类列 Pareto（含累计占比），用于不良 Top-N", ("table", "col")),
    "trend": ("按日/班次的时间趋势（计数 + 均值）", ("table", "col")),
    "group-compare": ("分组对比：每组 N / 均值 / 标准差 / 最小 / 最大", ("table", "col", "group")),
    "distinct": ("某列的取值分布（枚举解码用）", ("table", "col")),
    "rowcount": ("表行数与时间窗覆盖（先确认有没有数据）", ("table",)),
}


# ------------------------------------------------------------------ 工具

def _quote(name: str) -> str:
    return "[" + str(name).replace("]", "]]") + "]"


def _check_column(table: str, name: str) -> str:
    """列名必须来自字典；否则 exit 2 并列出真实列名。"""
    available = D.column_names(table)
    for candidate in available:
        if candidate.lower() == str(name).lower():
            return candidate
    K.fail(
        f"{D.table_info(table)['table']} 没有列 {name}；"
        f"实际列：{', '.join(available[:24])}"
    )
    return name  # pragma: no cover


def _date_col(table: str, given: str) -> str:
    """没给时间列就按字典猜一个；猜不到返回空。"""
    if given:
        return _check_column(table, given)
    candidates = D.time_columns(table)
    return candidates[0] if candidates else ""


def _where(table: str, where: str, date_col: str, date_from: str, date_to: str,
           soft_delete: bool = True) -> str:
    parts = []
    if soft_delete:
        clause = D.soft_delete_filter(table)
        if clause:
            parts.append(clause)
    if where:
        parts.append(f"({where.strip()})")
    if date_col and date_from:
        parts.append(f"{_quote(date_col)} >= '{date_from}'")
    if date_col and date_to:
        parts.append(f"{_quote(date_col)} < '{date_to}'")
    return ("\nWHERE " + "\n  AND ".join(parts)) if parts else ""


def metric_sql(name: str, args: argparse.Namespace) -> tuple[str, str, list[str]]:
    """返回 ``(标题, SQL, 口径注记)``。"""
    table = D.table_info(args.table)["table"].replace("dbo.", "")
    col = _check_column(table, args.col) if getattr(args, "col", "") else ""
    group = _check_column(table, args.group) if getattr(args, "group", "") else ""
    date_col = _date_col(table, getattr(args, "date_col", "") or "")
    top = max(1, min(int(getattr(args, "top", 200) or 200), 5000))
    where = _where(table, getattr(args, "where", "") or "", date_col,
                   getattr(args, "date_from", None), getattr(args, "date_to", None),
                   soft_delete=not getattr(args, "no_soft_delete", False))
    notes = [f"表 `{table}`；行数上限 TOP {top}（`rowcount` 模板除外）。"]
    if date_col:
        notes.append(f"时间列 `{date_col}`" + ("（已加时间窗）" if args.date_from or args.date_to
                                              else "（未加时间窗，事件表请补 --from/--to）"))
    elif D.is_log_table(table):
        notes.append("日志表：没有 `IsDeleted` 列，未加软删过滤。")

    qc = _quote(col)
    tq = _quote(table)

    if name == "summary":
        sql = (
            f"SELECT TOP {top}\n"
            f"       COUNT(*) AS 样本量,\n"
            f"       MIN({qc}) AS 最小值, MAX({qc}) AS 最大值,\n"
            f"       AVG(CAST({qc} AS float)) AS 均值,\n"
            f"       STDEV(CAST({qc} AS float)) AS 标准差\n"
            f"FROM {tq}{where};"
        )
        return f"{table}.{col} 摘要", sql, notes

    if name == "histogram":
        sql = (
            f"WITH s AS (\n"
            f"    SELECT MIN(CAST({qc} AS float)) AS lo, MAX(CAST({qc} AS float)) AS hi\n"
            f"    FROM {tq}{where}{' AND ' if where else chr(10) + 'WHERE '}{qc} IS NOT NULL\n"
            f"), b AS (\n"
            f"    SELECT CAST({qc} AS float) AS v, lo, hi,\n"
            f"           CASE WHEN hi = lo THEN 0\n"
            f"                ELSE (10 * (CAST({qc} AS float) - lo)) / (hi - lo) END AS bin\n"
            f"    FROM {tq} CROSS JOIN s"
            f"{where}{' AND ' if where else chr(10) + 'WHERE '}{qc} IS NOT NULL\n"
            f")\n"
            f"SELECT bin AS 分箱序号, COUNT(*) AS 样本量,\n"
            f"       MIN(v) AS 区间下界, MAX(v) AS 区间上界\n"
            f"FROM b GROUP BY bin ORDER BY bin;"
        )
        notes.append("分箱宽度 = (max-min)/10；`hi = lo`（常量列）时全部落在 0 号箱 —— 那说明该列没采集到变化。")
        return f"{table}.{col} 直方图", sql, notes

    if name == "passrate":
        ok_value = getattr(args, "ok", "1") or "1"
        sql = (
            f"SELECT TOP {top}\n"
            f"       COUNT(*) AS 样本量,\n"
            f"       SUM(CASE WHEN {qc} = {ok_value} THEN 1 ELSE 0 END) AS 合格数,\n"
            f"       SUM(CASE WHEN {qc} = {ok_value} THEN 0 ELSE 1 END) AS 不合格数,\n"
            f"       CAST(100.0 * SUM(CASE WHEN {qc} = {ok_value} THEN 1 ELSE 0 END) / NULLIF(COUNT(*), 0) AS decimal(10,2)) AS 合格率百分比\n"
            f"FROM {tq}{where}{' AND ' if where else chr(10) + 'WHERE '}{qc} IS NOT NULL;"
        )
        notes.append(f"判定口径：`{col} = {ok_value}` 记为合格；枚举含义以列注释为准，先跑 `distinct` 确认。")
        return f"{table}.{col} 合格率", sql, notes

    if name == "cpk-input":
        select_cols = f"{qc} AS 数值" + (f", {_quote(group)} AS 分组" if group else "")
        sql = (
            f"SELECT TOP {top} {select_cols}\n"
            f"FROM {tq}{where}{' AND ' if where else chr(10) + 'WHERE '}{qc} IS NOT NULL\n"
            f"ORDER BY {qc};"
        )
        notes.append("把这条导出成 CSV（`csv-export export --sql ...`），再算 Cp/Cpk；"
                     "样本量 < 30 时 Cpk 不可信。")
        return f"{table}.{col} 能力分析取数", sql, notes

    if name == "pareto":
        sql = (
            f"SELECT TOP {top} {qc} AS 类别, COUNT(*) AS 次数\n"
            f"FROM {tq}{where}{' AND ' if where else chr(10) + 'WHERE '}{qc} IS NOT NULL\n"
            f"GROUP BY {qc}\n"
            f"ORDER BY 次数 DESC;"
        )
        notes.append("按此结果再算累计占比（Pareto）；类别过多时先 `--top 15`。")
        return f"{table}.{col} Pareto", sql, notes

    if name == "trend":
        if not date_col:
            K.fail(f"{table} 找不到时间列，请显式给 --date-col")
        bucket = _quote(date_col)
        sql = (
            f"SELECT TOP {top} CAST({bucket} AS date) AS 日期,\n"
            f"       COUNT(*) AS 次数,\n"
            f"       AVG(CAST({qc} AS float)) AS 均值\n"
            f"FROM {tq}{where}\n"
            f"GROUP BY CAST({bucket} AS date)\n"
            f"ORDER BY 日期;"
        )
        notes.append(f"按 `{date_col}` 的天粒度聚合；要班次粒度改 `CAST(... AS date)` 为按小时/班次表达式。")
        return f"{table}.{col} 日趋势", sql, notes

    if name == "group-compare":
        if not group:
            K.fail("group-compare 需要 --group 指定分组列")
        gq = _quote(group)
        sql = (
            f"SELECT TOP {top} {gq} AS 分组, COUNT(*) AS 样本量,\n"
            f"       AVG(CAST({qc} AS float)) AS 均值,\n"
            f"       STDEV(CAST({qc} AS float)) AS 标准差,\n"
            f"       MIN({qc}) AS 最小值, MAX({qc}) AS 最大值\n"
            f"FROM {tq}{where}{' AND ' if where else chr(10) + 'WHERE '}{qc} IS NOT NULL\n"
            f"GROUP BY {gq}\n"
            f"ORDER BY 样本量 DESC;"
        )
        notes.append(f"按 `{group}` 分组；结果直接喂 `spc-cpk` 做分组能力对比。")
        return f"{table}.{col} 分组对比", sql, notes

    if name == "distinct":
        sql = (
            f"SELECT TOP {top} {qc} AS 取值, COUNT(*) AS 次数\n"
            f"FROM {tq}{where}\n"
            f"GROUP BY {qc}\n"
            f"ORDER BY 次数 DESC;"
        )
        enum = D.enum_map(table, col)
        if enum:
            notes.append("字典注释给出的枚举：" + "，".join(f"{k}={v}" for k, v in enum.items()))
        else:
            notes.append("字典注释里没有枚举定义 —— 语义待确认，不要按猜测下结论。")
        return f"{table}.{col} 取值分布", sql, notes

    if name == "rowcount":
        earliest = latest = ""
        if date_col:
            earliest, latest = f"MIN({_quote(date_col)}) AS 最早,", f"MAX({_quote(date_col)}) AS 最晚,"
        sql = (
            f"SELECT TOP {top} COUNT(*) AS 总行数,\n"
            f"       {earliest} {latest}\n"
            f"       COUNT(DISTINCT {_quote(date_col)}) AS 时间点个数\n"
            f"FROM {tq}{where};" if date_col else
            f"SELECT TOP {top} COUNT(*) AS 总行数\nFROM {tq}{where};"
        )
        notes.append("先跑这条确认有没有数据，再谈分布与合格率。")
        return f"{table} 行数核查", sql, notes

    K.fail(f"未知模板 {name}；可用：{', '.join(sorted(TEMPLATES))}")
    return "", "", []  # pragma: no cover


# ------------------------------------------------------------------ 子命令

def cmd_catalog(_args) -> int:
    print("# SQL 模板目录")
    print()
    print("| 模板 | 说明 | 必需参数 |")
    print("|---|---|---|")
    for name, (desc, required) in TEMPLATES.items():
        print(f"| `{name}` | {desc} | {', '.join('--' + r for r in required)} |")
    print()
    print("> 所有模板都会做**列名校验**（来自 `data_dict.json`）与**只读守卫**；"
          "事件表请务必带 `--from/--to`。")
    return 0


def cmd_build(args) -> int:
    table = args.table
    columns_ = [c.strip() for c in (args.cols or "").split(",") if c.strip()]
    order = args.order or ""
    if order:
        head = order.split()[0]
        if head not in ("-", "") and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", head):
            K.fail(f"--order 只能是列名或列名 ASC/DESC：{order}")
        if head not in ("-", ""):
            order = f"[{head}]" + order[len(head):]
    sql = D.build_select(
        table, columns_ or None, where=args.where or "", order_by=order,
        top=args.top, soft_delete=not args.no_soft_delete,
    )
    check = D.guard(sql)
    if not check.ok:
        print(f"## 生成的 SQL 未通过守卫\n\n{check.message()}", file=sys.stderr)
        return 2
    K.sql_block(f"{D.table_info(table)['table']} 查询", sql,
                [f"行数上限 {args.top}；`IsDeleted = 0` 软删过滤见 WHERE。"]
                + ("日志表：未加软删过滤。" if D.is_log_table(table) else ""))
    for warning in check.warnings:
        print(f"> 提示：{warning}")
    return 0


def cmd_metric(args) -> int:
    title, sql, notes = metric_sql(args.metric, args)
    check = D.guard(sql)
    if not check.ok:
        print(f"## 模板 `{args.metric}` 生成的 SQL 未通过守卫\n\n{check.message()}", file=sys.stderr)
        return 2
    K.sql_block(title, sql, notes + check.warnings)
    print(D.suggest_next(
        f"执行：`python skills/fmg-mes-db-read/scripts/db_read.py run --sql <上面的SQL>`",
        f"或落盘：`python skills/fmg-mes-csv-export/scripts/csv_export.py export --table {args.table} ...`",
    ).lstrip("\n"))
    return 0


#: 中文问句的停用词，切词后直接丢掉（保留「涂胶」「胶宽」这类业务词）。
_STOPWORDS = {
    "帮我", "查询", "统计", "分析", "一下", "看看", "请问", "怎么", "如何", "为什么",
    "多少", "哪些", "是否", "有没有", "以及", "并且", "然后", "现在", "今天", "最近",
    "数据", "情况", "结果", "记录", "按照", "根据", "进行", "所有",
    "分布", "偏大", "偏小", "过高", "过低", "趋势", "对比", "排名", "占比", "问题",
}


def _pick_column(table: str, keywords: Sequence[str]) -> str:
    """在数值列里挑与问句最相关的一列；挑不到就给第一个数值列。"""
    numeric = D.numeric_columns(table)
    if not numeric:
        return ""
    best, best_score = numeric[0], 0
    for name in numeric:
        meta = D.column_meta(table, name)
        haystack = (str(name) + " " + str(meta.get("comment") or "")).lower()
        score = sum(len(k) for k in keywords if k.lower() in haystack)
        if score > best_score:
            best, best_score = name, score
    return best


def _keywords(question: str, limit: int = 14) -> list[str]:
    """把中文问句切成可用于 ``meslib.search`` 的关键词（去停用词、只留最长匹配）。"""
    text = question
    for word in sorted(_STOPWORDS, key=len, reverse=True):
        text = text.replace(word, " ")
    words: list[str] = []
    for chunk in re.split(r"[\s,，。？?、；;：:（）()\[\]/\\\"'“”‘’]+", text):
        if not chunk:
            continue
        if re.match(r"^[A-Za-z0-9_.]+$", chunk):
            if len(chunk) >= 2:
                words.append(chunk)
            continue
        if len(chunk) <= 6:
            words.append(chunk)
            continue
        # 超长片段：4 字滑窗，保证能落到字典注释上
        words.extend(chunk[i:i + 4] for i in range(0, len(chunk) - 3))

    unique: list[str] = []
    for word in sorted(set(words), key=lambda w: (-len(w), w)):
        if len(word) < 2:
            continue
        if any(word in kept for kept in unique):
            continue  # 已被更长的关键词覆盖
        unique.append(word)
    return unique[:limit]


def _search_backoff(M, keyword: str, depth: int = 0) -> tuple[list, list, str]:
    """精确搜不到就二分回退（``涂胶胶宽`` → ``涂胶``/``胶宽``）。返回命中与生效关键词。"""
    hits_t, hits_c = M.search(keyword)
    if hits_t or hits_c or len(keyword) <= 2 or depth >= 3:
        return hits_t, hits_c, keyword
    mid = max(2, len(keyword) // 2)
    left_t, left_c, left_kw = _search_backoff(M, keyword[:mid], depth + 1)
    right_t, right_c, right_kw = _search_backoff(M, keyword[mid:], depth + 1)
    right_kw = right_kw or keyword[mid:]
    return left_t + right_t, left_c + right_c, f"{left_kw}/{right_kw}"


def cmd_from_question(args) -> int:
    question = (args.question or "").strip()
    if not question:
        K.fail("请给出问题文本，例如 \"涂胶胶宽分布\"")
    M = K.meslib()
    keywords = _keywords(question)
    total_tables = max(1, len(M.tables()))
    scored: dict[str, int] = {}
    matched: dict[str, set[str]] = {}
    for keyword in keywords:
        hits_t, hits_c, effective = _search_backoff(M, keyword)
        # IDF 式权重：命中越多的词越不区分（「设备」几乎每张表都有）
        narrow = {M.short(t["table"]) for t in hits_t} | {M.short(t["table"]) for t, _c in hits_c}
        weight = max(1, 8 - min(7, len(narrow) * 8 // total_tables))
        for table in hits_t:
            name = M.short(table["table"])
            scored[name] = scored.get(name, 0) + weight * 2
            matched.setdefault(name, set()).add(effective)
        for table, _col in hits_c:
            name = M.short(table["table"])
            scored[name] = scored.get(name, 0) + weight
            matched.setdefault(name, set()).add(effective)
    # 问句里通常夹着表名/列名的英文片段，单独再扫一遍
    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", question):
        for table in M.tables():
            name = M.short(table["table"])
            if token.lower() in name.lower():
                scored[name] = scored.get(name, 0) + 3
                matched.setdefault(name, set()).add(token)
            for col in table["columns"]:
                if str(col["name"]).lower() == token.lower():
                    scored[name] = scored.get(name, 0) + 3
                    matched.setdefault(name, set()).add(token)

    print("# 从问句反查（确定性打分，非 LLM 猜测）")
    print()
    print(f"问题：`{question}`")
    print(f"关键词：{', '.join('`' + k + '`' for k in keywords) or '（未切出）'}")
    print()
    if not scored:
        print("**没有命中任何表**。请先用关键词检索字典：")
        print()
        print(f"```bash\npython skills/fmg-mes-dict/scripts/mes.py search {question[:20]}\n```")
        return 0

    ranked = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))[:6]
    print("| 候选表 | 置信度 | 命中关键词 |")
    print("|---|---|---|")
    for name, score in ranked:
        words = "、".join(sorted(matched.get(name, ()))[:4])
        print(f"| `{name}` | {score} | {words} |")
    print()

    best = ranked[0][0]
    cols = [c["name"] for c in D.columns(best, with_audit=False)]
    numeric = D.numeric_columns(best)
    times = D.time_columns(best)
    print(f"## 建议起点：`{best}`")
    print()
    print(f"- 数值列（可做分布/Cpk）：{', '.join(f'`{c}`' for c in numeric[:10]) or '（无）'}")
    print(f"- 时间列（时间窗必带）：{', '.join(f'`{c}`' for c in times[:6]) or '（无）'}")
    print(f"- 主要编码列：{', '.join(f'`{c}`' for c in cols if c.endswith('Code'))[:400] or '（无）'}")
    print()
    print("推荐命令：")
    print()
    recommended = _pick_column(best, keywords)
    if recommended:
        print("```bash")
        print(f"python skills/fmg-mes-sql-forge/scripts/sql_forge.py metric histogram "
              f"--table {best} --col {recommended} --from 2026-10-01 --to 2026-11-24")
        print("```")
    else:
        enum_cols = [c["name"] for c in D.columns(best, with_audit=False)
                     if c.get("comment") and re.search(r"\d\s*[:：]", str(c.get("comment")))]
        if enum_cols:
            print("```bash")
            print(f"python skills/fmg-mes-sql-forge/scripts/sql_forge.py metric distinct "
                  f"--table {best} --col {enum_cols[0]}")
            print("```")
    print()
    print("> 打分只说明「哪张表最像」，**不代表列选对了**；执行前先 `mes.py cols <表>` 核对。")
    return 0


def cmd_lint(args) -> int:
    if args.file:
        if not os.path.isfile(args.file):
            K.fail(f"文件不存在：{args.file}")
        sql = open(args.file, encoding="utf-8-sig").read()
        source = args.file
    else:
        sql = sys.stdin.read()
        source = "<stdin>"
    check = D.guard(sql)
    print(f"# SQL 只读自检 · `{source}`")
    print()
    if check.ok and not check.warnings:
        print("**通过**：单条只读查询，表名与关键字均合规。")
        return 0
    print("| 级别 | 说明 |")
    print("|---|---|")
    for error in check.errors:
        print(f"| 阻断 | {error} |")
    for warning in check.warnings:
        print(f"| 提示 | {warning} |")
    print()
    print(f"结论：**{'通过（含提示）' if check.ok else '不通过'}**。"
          f"规则与 `subagents/core/sql_guard.py` 一致。")
    return 0


# ------------------------------------------------------------------ 入口

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="sql_forge", description="元技能：只读 SQL 生成（列名经字典校验）")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("build", help="按表/列拼一条 SELECT")
    p.add_argument("--table", required=True)
    p.add_argument("--cols", default="", help="逗号分隔；缺省取全部非审计列")
    p.add_argument("--where", default="", help="附加过滤条件（不加 WHERE 前缀）")
    p.add_argument("--order", default="", help="排序，如 CreateTime DESC")
    p.add_argument("--top", type=int, default=100)
    p.add_argument("--no-soft-delete", action="store_true", help="日志表或不加 IsDeleted 过滤")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("metric", help="按模板生成分析 SQL")
    p.add_argument("metric", choices=sorted(TEMPLATES))
    p.add_argument("--table", required=True)
    p.add_argument("--col", default="")
    p.add_argument("--group", default="")
    p.add_argument("--date-col", dest="date_col", default="")
    p.add_argument("--from", dest="date_from", default=None)
    p.add_argument("--to", dest="date_to", default=None)
    p.add_argument("--where", default="")
    p.add_argument("--ok", default="1", help="passrate 的合格取值，默认 1")
    p.add_argument("--top", type=int, default=200)
    p.add_argument("--no-soft-delete", action="store_true")
    p.set_defaults(func=cmd_metric)

    p = sub.add_parser("from-question", help="从自然语言问句反查候选表（确定性打分）")
    p.add_argument("question")
    p.set_defaults(func=cmd_from_question)

    p = sub.add_parser("lint", help="对已有 SQL 做只读自检")
    p.add_argument("--file", default="", help="SQL 文件；不给则读 stdin")
    p.set_defaults(func=cmd_lint)

    p = sub.add_parser("catalog", help="列出全部模板")
    p.set_defaults(func=cmd_catalog)

    K.add_triage(sub, INCIDENTS, skill=SKILL)

    args = ap.parse_args(argv)
    if not args.cmd:
        K.overview(
            SKILL,
            "把分析需求翻译成**列名经字典校验**的单条只读 SELECT：摘要 / 直方图 / 合格率 / "
            "Cpk 取数 / Pareto / 趋势 / 分组对比 / 枚举分布 / 行数核查，并自带只读自检（lint）。\n\n"
            "本技能**不连库**（只产出 SQL），执行请交给 `fmg-mes-db-read` 或 `fmg-mes-csv-export`。",
            [
                ("build --table <表> [--cols a,b] [--where ...] [--top N]", "按表/列拼查询", "离线"),
                ("metric <模板> --table <表> [--col] [--group] [--from --to]", "按分析模板生成 SQL", "离线"),
                ("from-question \"<问句>\"", "问句反查候选表 + 推荐命令", "离线"),
                ("lint [--file q.sql]", "只读自检（不通过返 0，明细见输出）", "离线"),
                ("catalog", "列出全部模板", "离线"),
            ],
            tables=["Pack_GlueData", "Pack_RouteProcessParameter"],
            notes=[
                "`metric` 的模板：`" + "`、`".join(sorted(TEMPLATES)) + "`。",
                "列名不来自字典会直接 exit 2 并列出真实列名 —— 不要改脚本绕过去，改表名/列名。",
            ],
        )
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
