# -*- coding: utf-8 -*-
"""技能脚本公共工具（纯标准库，供 ``skills/<name>/scripts/*.py`` 使用）。

设计约束（与 ``core/skill_bridge.py`` / ``skills/_shared/selftest.py`` 对齐）：

* **无参数调用必须 exit 0 且输出「能力总览」** —— 自检会用空 argv 跑每个可执行技能；
* 只往 stdout 写 Markdown，**不落盘**（自检会检查项目根目录是否被污染）；
* 参数错误统一 exit 2（``run_skill`` 才会判 ``exec_error``）；
* 需要数据库的能力一律降级为 **打印可直接执行的只读 SQL**（``sql`` 子命令），
  本机没有 pymssql/pyodbc，脚本绝不在运行时连库。

``meslib`` 提供的数据字典能力（表/列/关系/sql 片段/统计）全部离线可用。
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from typing import Any, Iterable, Sequence

_MESLIB: Any = None


# ---------------------------------------------------------------- 基础

def fail(message: str, code: int = 2) -> "NoReturn":  # type: ignore[name-defined]
    """统一的失败出口：中文提示写 stderr，退出码默认 2。"""
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(code)


def meslib():
    """导入 ``skills/fmg-mes-dict/scripts/meslib.py``（向上搜索，任意 cwd 都可用）。"""
    global _MESLIB
    if _MESLIB is not None:
        return _MESLIB
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [os.path.join(os.path.dirname(here), "fmg-mes-dict", "scripts")]
    walk = here
    while True:
        candidates.append(os.path.join(walk, "skills", "fmg-mes-dict", "scripts"))
        parent = os.path.dirname(walk)
        if parent == walk:
            break
        walk = parent
    for path in candidates:
        if os.path.isdir(path):
            if path not in sys.path:
                sys.path.insert(0, path)
            break
    try:
        import meslib as M  # type: ignore
    except ImportError as exc:  # pragma: no cover - 环境损坏时的兜底
        fail(f"无法导入 meslib（{exc}），请确认 skills/fmg-mes-dict/scripts 存在")
    _MESLIB = M
    return M


def md(rows: Iterable[Any], header: Sequence[str] | None = None) -> str:
    """Markdown 表格（复用 meslib.md_table，保持全项目一致）。"""
    rows = list(rows)
    return meslib().md_table(rows, header)


def table_check(name: str) -> dict:
    """校验表名存在于数据字典；不存在时 exit 2 并给出检索建议。"""
    try:
        return meslib().get(name)
    except SystemExit:
        hits = [meslib().short(t["table"]) for t in meslib().tables()
                if name.lower() in meslib().short(t["table"]).lower()][:8]
        fail(f"字典中不存在表 {name}" + (f"；相近：{', '.join(hits)}" if hits else ""))


# ---------------------------------------------------------------- 概览

#: 所有技能都有的 ``triage`` 子命令，``overview()`` 会自动把它补进子命令表。
TRIAGE_SUBCOMMAND: tuple[str, str, str] = (
    "triage [--issue 关键词]", "异常处置流程（判定 / 级别 / 责任人 / 时限）", "离线",
)


def overview(name: str, purpose: str,
             subcommands: Sequence[tuple[str, str, str]] = (),
             tables: Sequence[str] = (),
             notes: Sequence[str] = ()) -> None:
    """输出技能能力总览（无参数时的默认行为）。

    ``subcommands``：``(子命令, 说明, 是否离线)``；离线列写 ``"离线"``/``"需取数"``。
    """
    print(f"# {name} · 可执行脚本")
    print()
    print("## 能力")
    print(purpose.strip())
    print()
    if subcommands:
        print("## 子命令")
        print()
        print("| 子命令 | 说明 | 数据来源 |")
        print("|---|---|---|")
        rows = list(subcommands)
        if not any("triage" in str(cmd) for cmd, _d, _k in rows):
            rows.append(TRIAGE_SUBCOMMAND)
        for cmd, desc, kind in rows:
            print(f"| `{cmd}` | {desc} | {kind} |")
        print()
    if tables:
        print("## 依赖表")
        print()
        print("、".join(f"`{t}`" for t in tables))
        print()
    print("## 用法提示")
    print()
    print("- 不带参数显示本页；`<子命令> --help` 查看该子命令参数。")
    print("- 离线子命令吃 `--csv`（由 SSMS 导出的查询结果），无需连库。")
    print("- 需要取数时用 `sql` 子命令，输出可直接粘贴执行的只读 SQL。")
    for note in notes:
        print(f"- {note}")


def add_sql(parser: argparse.ArgumentParser, help_: str = "打印可直接执行的只读 SQL") -> None:
    """给子命令解析器添加 ``--pack``/``--from``/``--to`` 通用参数。"""
    parser.add_argument("--pack", default="all", help="SQL 用途（all 表示全部）")
    parser.add_argument("--from", dest="date_from", default=None, help="起始时间，如 2026-10-01")
    parser.add_argument("--to", dest="date_to", default=None, help="结束时间，如 2026-12-01")


def sql_block(title: str, sql: str, notes: Sequence[str] = ()) -> None:
    """打印一段带口径注释的可执行 SQL。"""
    print(f"## {title}")
    print()
    print("```sql")
    print(sql.strip())
    print("```")
    for note in notes:
        print(f"> {note}")
    if notes:
        print()


def date_filter(col: str, date_from: str | None, date_to: str | None) -> str:
    """生成 ``AND col >= '...' AND col < '...'`` 片段（缺省为空）。"""
    parts = []
    if date_from:
        parts.append(f"AND {col} >= '{date_from}'")
    if date_to:
        parts.append(f"AND {col} < '{date_to}'")
    return ("\n  " + "\n  ".join(parts)) if parts else ""


# ---------------------------------------------------------------- CSV 读取

def read_rows(path: str) -> list[dict[str, Any]]:
    """读 CSV（utf-8-sig），失败给中文提示。"""
    if not os.path.isfile(path):
        fail(f"CSV 不存在：{path}")
    try:
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    except UnicodeDecodeError:
        fail(f"CSV 编码无法识别（请另存为 UTF-8）：{path}")
    except csv.Error as exc:
        fail(f"CSV 解析失败（{exc}）：{path}")
    return []


def column(rows: Sequence[dict[str, Any]], *names: str) -> str:
    """按优先级找列名（大小写不敏感），找不到时列出实际列名。"""
    if not rows:
        fail("CSV 没有数据行，无法推断列名")
    actual = list(rows[0].keys())
    lowered = {str(key).strip().lower(): key for key in actual}
    for name in names:
        hit = lowered.get(name.strip().lower())
        if hit is not None:
            return hit
    fail(f"CSV 中没有列 {'/'.join(names)}；实际列：{', '.join(map(str, actual))}")


def field(row: dict[str, Any], *names: str, default: Any = None) -> Any:
    """大小写不敏感取单行某列的值。"""
    lowered = {str(key).strip().lower(): value for key, value in row.items()}
    for name in names:
        if name.strip().lower() in lowered:
            value = lowered[name.strip().lower()]
            if value is not None and str(value).strip() != "":
                return value
    return default


def as_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text == "" or text.lower() in {"null", "nan", "none", "-"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def as_int(value: Any) -> int | None:
    number = as_float(value)
    return None if number is None else int(number)


def nums(rows: Sequence[dict[str, Any]], *names: str) -> list[float]:
    """取某列的全部数值（跳过空/非数值）。"""
    values = []
    for row in rows:
        number = as_float(field(row, *names))
        if number is not None:
            values.append(number)
    return values


def group_by(rows: Sequence[dict[str, Any]], *names: str) -> dict[str, list[dict[str, Any]]]:
    """按某列分组（空值归到 ``(空)``）。"""
    key_name = column(rows, *names)
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = str(row.get(key_name) or "").strip() or "(空)"
        groups.setdefault(key, []).append(row)
    return groups


def parse_dt(value: Any) -> Any:
    """尽力把常见时间字符串转成 ``datetime``（失败返回 ``None``）。"""
    from datetime import datetime
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("T", " ").replace("Z", "")
    if not text:
        return None
    if "." in text:
        text = text.split(".")[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None



# ---------------------------------------------------------------- 数值格式

def fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def pct(part: float, total: float, digits: int = 2) -> str:
    if not total:
        return "-"
    return f"{part / total * 100:.{digits}f}%"


def grade_cpk(value: float | None) -> tuple[str, str]:
    """Cpk 分档（与 fmg-mes-spc-cpk/SKILL.md 的判定表一致）。"""
    if value is None:
        return "-", "-"
    if value >= 1.67:
        return "优秀", "可考虑放宽检验频次"
    if value >= 1.33:
        return "合格", "维持，关注趋势"
    if value >= 1.00:
        return "临界", "查偏移来源（夹具/来料/温漂），加严监控"
    return "不足", "停线评估或 100% 全检，限值与工艺必须改一项"


def rate_table(counter: dict[str, "Counter"], total: int,
               headers: Sequence[str] = (), top: int | None = None) -> list[list[str]]:
    """把 ``{key: (ok, all)}`` 之类的计数转成排行表行。"""
    items = sorted(counter.items(), key=lambda kv: kv[1][0] - kv[1][1])
    if top:
        items = items[:top]
    rows = []
    for key, (ok, all_) in items:
        rows.append([key, str(all_), str(ok), str(all_ - ok), pct(ok, all_)])
    return rows


# ---------------------------------------------------------------- 参数辅助

def add_csv(parser: argparse.ArgumentParser, *, required: bool = False,
            dest: str = "csv", help_: str = "导出的 CSV 文件") -> None:
    parser.add_argument(f"--{dest.replace('_', '-')}", dest=dest,
                        required=required, help=help_)


def load_or_hint(path: str | None, sql_hint: str) -> list[dict[str, Any]]:
    """有 CSV 就用，没有就把取数 SQL 打出来并结束（不连库）。"""
    if path:
        return read_rows(path)
    print("未提供 `--csv`，下面是对应的取数 SQL（在 SSMS 执行后另存 CSV 再重跑本命令）：")
    print()
    print("```sql")
    print(sql_hint.strip())
    print("```")
    raise SystemExit(0)


# ---------------------------------------------------------------- 异常处置（triage）

#: 异常三级分级：``(级别, 含义, 时限, 上报对象)``。所有技能共用同一套口径。
SEVERITY_LEVELS: tuple[tuple[str, str, str, str], ...] = (
    ("阻断", "停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失",
     "立即（30 分钟内到场）", "质量 + 工艺 + IT"),
    ("重要", "结论可能被推翻，或 24 小时内会影响交付",
     "24 小时内闭环", "工艺工程师（主责）+ 数据管理员"),
    ("提示", "单点 / 少量 / 可观察，不影响交付",
     "记入周报，持续观察", "数据管理员"),
)

#: 技术性失败（脚本本身跑不动）的统一处置表：``(现象, 退出码, 判定, 处置)``。
FAILURE_GUIDE: tuple[tuple[str, str, str, str], ...] = (
    ("`无法连接数据库：pyodbc/pymssql 均不可用`", "—",
     "环境缺驱动（**不是数据问题**）",
     "`pip install -r requirements.txt`；再用 `curl '/health?deep=1'` 确认 "
     "`db.probe.ok=true` 后重跑，缺驱动时不要下任何数据结论"),
    ("结果里出现 `MOCK-CODE-*` / 数值整齐等差", "0",
     "连到了 mock 库（`tools/sqlserver_mirror.py` 合成的假数据）",
     "只能验证链路与口径，**禁止**当过程能力/结论汇报；换真实 MES 数据源或导出真 CSV 重跑"),
    ("`错误：…未找到列` / 提示实际列名", "2", "CSV 列名与预期不符",
     "按提示里的真实列名重传 `--col` / `--by`；或改用 `sql` 子命令导出标准列"),
    ("`错误：文件不存在 / 无法读取 / 编码错误`", "2", "路径写错，或 CSV 是 GBK 编码",
     "路径加引号重试；Excel 另存为「CSV UTF-8」后重跑"),
    ("`错误：字典中不存在表 X`", "2", "表名写错，或用了已弃用表",
     "`python skills/fmg-mes-dict/scripts/mes.py search 关键词` 查正确表名"),
    ("输出 `（无数据）` / 0 行", "0", "时间窗内无数据，或筛选条件过严",
     "先放宽时间窗跑通链路，确认有数据后再逐步收窄条件"),
    ("输出全 0 / 全 `-`", "0", "该列数据源根本没采集（不是真的 0）",
     "按「数据缺失」条目处置：查采集点、联系设备/IT，禁止直接当 0 值出结论"),
    ("`技能执行超时`", "timeout", "样本量过大",
     "先用 `sql` 子命令加 `TOP 1000` 抽样定位问题，再按天/按班次分批跑"),
    ("`技能以 1 退出` 且带 Traceback", "1", "脚本 bug 或非预期数据格式",
     "保留 stderr 原文，改用 `sql` 子命令拿 SQL 手工执行取结论，并上报 IT"),
)

TRIAGE_HEAD: tuple[str, ...] = ("异常", "判定依据", "严重度", "处置", "责任角色", "时限")


def _incident_row(item: Any) -> list[str]:
    """把一条异常统一成 6 列表格行；支持 dict（中文键/英文键）与 6 元组。"""
    if isinstance(item, dict):
        keys = ("异常", "判定依据", "严重度", "处置", "责任角色", "时限")
        return [str(item.get(k, item.get(_EN_KEY[k], ""))) for k in keys]
    row = list(item)
    if len(row) != 6:
        fail(f"异常条目必须是 6 元组或 dict，收到 {len(row)} 项：{row!r}")
    return [str(v) for v in row]


_EN_KEY = {
    "异常": "issue", "判定依据": "check", "严重度": "severity",
    "处置": "action", "责任角色": "owner", "时限": "sla",
}


def triage(incidents: Iterable[Any], *, skill: str = "",
           issue: str | None = None) -> None:
    """打印「数据异常怎么处置」三段式：三级判定 → 本技能异常清单 → 脚本失败怎么办。

    ``incidents`` 每条是 6 元组 ``(异常, 判定依据, 严重度, 处置, 责任角色, 时限)``
    或等价的 dict。``issue`` 为关键词时只展示命中的条目（大小写不敏感）。
    """
    rows = [_incident_row(i) for i in incidents]
    if not rows:
        fail("该技能尚未登记异常条目（INCIDENTS 为空）")

    title = f"# {skill} · 异常处置" if skill else "# 异常处置"
    print(title)
    print()

    print("## 三级判定")
    print()
    print(md([[lv, meaning, sla, to] for lv, meaning, sla, to in SEVERITY_LEVELS],
             ["级别", "含义", "时限", "上报对象"]))
    print()

    print("## 本技能异常清单")
    print()
    if issue:
        kw = issue.strip().lower()
        hit = [r for r in rows if kw in (r[0] + r[1] + r[2] + r[3]).lower()]
        if hit:
            rows = hit
        else:
            print(f"> 未匹配到「{issue}」，下面列出全部 {len(rows)} 条；"
                  f"可用关键词：{'、'.join(r[0] for r in rows[:8])} …")
            print()
    print(md(rows, list(TRIAGE_HEAD)))
    print()

    print("### 处置原则")
    print()
    print("1) **先定性**：对照上表确认级别，定不了级的按高一级处理（宁可多停一次）。")
    print("2) **再止损**：阻断级先停线/停发货并留证（截图 + 导出 CSV + 记住时间窗），"
          "再查原因；重要级先隔离问题批次，不影响其他工单。")
    print("3) **后固化**：24 小时内补齐「时间窗 / 涉及编码 / 判定依据 / 处置结论 / 责任人」"
          "五要素，回填到异常台账，并把触发条件补进本技能的检查项，防止复发。")
    print()

    print("## 脚本失败怎么办")
    print()
    print("> 本表所有技能通用：脚本跑不动属于**工具问题**，不要当成数据问题下结论。")
    print()
    print(md([list(r) for r in FAILURE_GUIDE],
             ["现象", "退出码", "判定", "处置"]))
    print()
    print("> 拿不准就先空参数跑一次本脚本，看「## 子命令」里有哪些能力。")
    print("> 涉及猜测的地方显式标注「推断」，不要把推断写成事实。")


def add_triage(sub: Any, incidents: Iterable[Any], *, skill: str = "",
               name: str = "triage", help_: str = "数据异常怎么处置") -> Any:
    """给子命令解析器注册 ``triage [--issue 关键词]``，并绑定打印逻辑。"""
    items = list(incidents)

    def _run(args: argparse.Namespace) -> int:
        triage(items, skill=skill, issue=getattr(args, "issue", None))
        return 0

    p = sub.add_parser(name, help=help_)
    p.add_argument("--issue", default=None, help="只看某条异常（支持关键词匹配）")
    p.set_defaults(func=_run)
    return p


__all__ = [
    "fail", "meslib", "md", "table_check", "overview", "add_sql", "sql_block",
    "date_filter", "read_rows", "column", "field", "as_float", "as_int", "nums",
    "group_by", "fmt", "pct", "grade_cpk", "rate_table", "add_csv", "load_or_hint",
    "parse_dt", "SEVERITY_LEVELS", "FAILURE_GUIDE", "triage", "add_triage",
]
