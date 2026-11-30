#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工艺文档自检：D01–D12 缺陷登记（只读镜像，**绝不改写原文**）。

为什么需要它：这批文档是手写 Excel 导出的 Markdown，字段缺行、表体空白、
正文与表格数字打架都是**客观事实**。分析结果里如果引用了这些数字而不声明
缺陷，交付就会带着错。所以先把缺陷登记成一张可复现的清单。

典型用法::

    python3 scripts/doc_lint.py --fmt table            # 全部规则
    python3 scripts/doc_lint.py --code D08             # 只看某条规则
    python3 scripts/doc_lint.py --list-rules           # 规则表
    python3 scripts/doc_lint.py --strict               # 有缺陷 ⇒ 退出码 1

**它不会修文档**。`sources/` 是只读镜像，手改会被 `cc_docsync.py --check`
判 `LOCAL_EDIT`；要改就改 `md_docs/md/` 的原件再重跑同步。

退出码：0 无缺陷 / 1 `--strict` 且有缺陷 / 2 参数错 / 3 前置条件不满足。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _docs as D  # noqa: E402
from cc_cli import add_format_args, emit, note, warn  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = SKILL_DIR / "references" / "sources"

#: 规则表：编号 → (名称, 默认等级, 判读要点)
RULE_NAMES: Dict[str, Tuple[str, str, str]] = {
    "D01": ("控制计划条目缺「产品／过程规范／公差」", "高",
            "条目存在但规范值栏为空，不能当作「无要求」"),
    "D02": ("控制计划条目缺特性名称", "高",
            "产品特性与过程特性都没有，条目无从对齐到点位"),
    "D03": ("控制计划条目缺「过程名称／操作描述」", "中",
            "只剩 `#### 工序号 / 标题` 里的标题可用"),
    "D04": ("工艺卡参数表未结构化（抽不出参数行）", "中",
            "表头不匹配已知形状，需人工 grep 原文，不能假定「没有参数」"),
    "D05": ("数值区间反向（下限 ≥ 上限）", "高",
            "区间解析出来 low >= high，说明原文写反或单位不同"),
    "D06": ("表格存在整行空数据", "中",
            "只有抬头没有数据，可能原文本身是空的"),
    "D07": ("表格存在整列为空", "中",
            "该列在本文档里没有任何取值，不能当「已确认」"),
    "D08": ("正文与表格的总重／层数不一致", "高",
            "同一条目在两处给了不同数字，必须人工裁定"),
    "D09": ("文件名与抬头左右件矛盾", "高",
            "左件文件里出现右件产品名，取错文档会串产品"),
    "D10": ("模板污染：残留非本产品代号", "中",
            "疑似从别的产品文档复制残留，需人工确认是否适用"),
    "D11": ("文档头缺文件编号与版本", "低",
            "无法回溯受控版本，引用时只能说「无编号文档」"),
    "D12": ("同一参数取值不一致（文档间或文档内）", "高",
            "同名参数出现两套区间，多半是 Excel 合并单元格导致，必须人工裁定"),
    "D13": ("关键列存在个别空单元格", "中",
            "同一列大部分行有值、少数几行是空，不能当作「该项不适用」"),
}

#: 空格 / 破折号 / em dash 都视为空
_BLANKISH = {"", "-", "—", "——", "/", "／"}

#: 整列为空时不值得报的列（本来就允许留空）
_IGNORE_EMPTY_COLS = ("备注", "说明", "签署", "日期", "批准", "简图", "附图", "签字",
                      "符号")

#: 这些列必须真有值（空了就是缺陷，不能当「不适用」）
_VALUE_COLUMNS = ("单只用量", "入厂检验", "标准值", "设定值", "开度范围",
                  "產品／过程规范／公差", "参数名称", "合格判定")

#: 非本产品代号（DE09 用 AlSi10MnMg，出现这些基本是模板残留）
_FOREIGN_TOKENS = ("CM61A", "CM52B", "ADC12", "ADC10", "A380")


def _blank(cell: str) -> bool:
    return cell.strip() in _BLANKISH


def _is_group_row(row: List[str]) -> bool:
    """表内的分栏小标题行（如 `| | **压射参数** | | |`），不是缺值。"""
    filled = [c.strip() for c in row if not _blank(c)]
    return len(filled) == 1 and filled[0].startswith("**")


def _rel(p: Path) -> str:
    try:
        return p.relative_to(SRC_DIR).as_posix()
    except ValueError:                      # pragma: no cover
        return p.as_posix()


def doc_paths() -> List[Path]:
    if not SRC_DIR.is_dir():
        return []
    return sorted(SRC_DIR.rglob("*.md"))


# ---------------------------------------------------------------------------
# D01–D03：控制计划条目字段
# ---------------------------------------------------------------------------
def _candidate_fields(f: Dict[str, str]) -> bool:
    """「像控制计划条目」的指纹（PFMEA 块全部没有这些字段）。"""
    keys = ("零件／过程编号", "产品特性", "过程特性", "产品／过程规范／公差",
            "特性编号", "特殊特性分类")
    return any(k in f for k in keys)


def check_control_plan(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for it in D.iter_control_items(path, only_control=False):
        f = it["fields"]
        if not _candidate_fields(f):
            continue                        # PFMEA 块
        if not f.get("产品／过程规范／公差"):
            out.append({"code": "D01", "doc": _rel(path), "line": it["line"],
                        "detail": f"条目「{it['heading']}」无规范值"})
        if not (f.get("产品特性") or f.get("过程特性")):
            out.append({"code": "D02", "doc": _rel(path), "line": it["line"],
                        "detail": f"条目「{it['heading']}」无特性名称"})
        if not D.field(f, "processName"):
            out.append({"code": "D03", "doc": _rel(path), "line": it["line"],
                        "detail": f"条目「{it['heading']}」无过程名称字段"})
    return out


# ---------------------------------------------------------------------------
# D04：工艺卡参数抽不出来
# ---------------------------------------------------------------------------
def check_cards(path: Path) -> List[Dict[str, Any]]:
    if "工艺卡" not in path.name:
        return []
    if D.iter_param_rows(path):
        return []
    tables = D.iter_tables(D.load(path)["lines"])
    if not tables:
        return []
    heads = " / ".join(" ".join(t["header"]).strip() for t in tables[:3])
    return [{"code": "D04", "doc": _rel(path), "line": tables[0]["start"],
             "detail": f"「{path.name}」抽不出参数行，表头如：{heads[:60]}"}]


# ---------------------------------------------------------------------------
# D05：区间反向
# ---------------------------------------------------------------------------
def check_limits(path: Path) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in D.iter_records(path):
        lim = r["limit"]
        if lim["kind"] == "range" and lim["low"] is not None and lim["high"] is not None \
                and lim["low"] >= lim["high"]:
            out.append({"code": "D05", "doc": _rel(path), "line": r["line"],
                        "detail": f"「{r['name']}」= {r['raw']}（{lim['low']:g} ≥ {lim['high']:g}）"})
    return out


# ---------------------------------------------------------------------------
# D06 / D07：表格空行、空列
# ---------------------------------------------------------------------------
def check_tables(path: Path) -> List[Dict[str, Any]]:
    lines = D.load(path)["lines"]
    out: List[Dict[str, Any]] = []
    for t in D.iter_tables(lines):
        header = t["header"]
        rows = t["rows"]
        if not rows:
            continue
        for r_i, row in enumerate(rows):
            if all(_blank(c) for c in row):
                out.append({"code": "D06", "doc": _rel(path),
                            "line": t["start"] + 2 + r_i,
                            "detail": f"表头「{' | '.join(header)[:40]}」下有整行为空"})
                break                        # 一张表只报一次，避免刷屏
        for c, h in enumerate(header):
            if _blank(h) or any(x in h for x in _IGNORE_EMPTY_COLS):
                continue
            cells = [row[c] if c < len(row) else "" for row in rows]
            if not cells:
                continue
            filled = [x for x in cells if not _blank(x)]
            if not filled:
                out.append({"code": "D07", "doc": _rel(path), "line": t["start"],
                            "detail": f"列「{h}」在 {len(rows)} 行数据里全空"})
                continue
            if header.count(h) > 1:
                continue                 # 透视表循环列（点位一/二/三），末行留空是正常的
            if not any(x in h for x in _VALUE_COLUMNS):
                continue                 # 只管“必须有值”的列
            if len(rows) < 5 or len(filled) / len(rows) < 0.7:
                continue
            for r_i, x in enumerate(cells):
                row = rows[r_i]
                if not x.strip() and not _is_group_row(row) and not all(not c.strip() for c in row):
                    out.append({"code": "D13", "doc": _rel(path),
                                "line": t["start"] + 2 + r_i,
                                "detail": f"列「{h}」空着（其余 {len(filled)} 行有值）"})
    return out


# ---------------------------------------------------------------------------
# D08：正文 vs 表格 数字打架
# ---------------------------------------------------------------------------
_TOTAL_RE = re.compile(r"(总重|总重量|码放限层)\D{0,10}?(\d+(?:\.\d+)?)")


def _is_structured_line(line: str) -> bool:
    """看起来像表格行的行（含半角 `|` 或全角 `｜` 分隔）。"""
    s = line.lstrip().lstrip(">").lstrip()
    return s.startswith("|") or "｜" in s


def check_totals(path: Path) -> List[Dict[str, Any]]:
    """正文那句话与结构化行里的「总重 / 码放限层」数字串是否一致。

    08-1/08-2 两处都是 27/90/3 层 ⇒ 通过；08-3 正文 27/90/3 层、
    下一行 36/112/2 层 ⇒ 报 D08。
    """
    lines = D.load(path)["lines"]
    prose: List[Tuple[int, List[float]]] = []
    table: List[Tuple[int, List[float]]] = []
    for i, line in enumerate(lines, 1):
        nums = [float(m.group(2)) for m in _TOTAL_RE.finditer(line)]
        if not nums:
            continue
        (table if _is_structured_line(line) else prose).append((i, nums))
    if not prose or not table:
        return []
    p_nums = [n for _, ns in prose for n in ns]
    t_nums = [n for _, ns in table for n in ns]
    if p_nums == t_nums:
        return []
    return [{"code": "D08", "doc": _rel(path), "line": prose[0][0],
             "detail": (f"总重/层数：正文 {p_nums}（第 {prose[0][0]} 行）"
                        f" vs 结构化行 {t_nums}（第 {table[0][0]} 行）")}]


# ---------------------------------------------------------------------------
# D09：左右件
# ---------------------------------------------------------------------------
_PRODUCT_LINE_RE = re.compile(r"产品名称|product|产品：")


def check_sides(path: Path) -> List[Dict[str, Any]]:
    stem = path.stem
    has_l, has_r = "左" in stem, "右" in stem
    if has_l == has_r:                      # 左右都有 / 都没有 ⇒ 不判
        return []
    wrong = "右" if has_l else "左"
    right = "左" if has_l else "右"
    out: List[Dict[str, Any]] = []
    for i, line in enumerate(D.load(path)["lines"], 1):
        if not _PRODUCT_LINE_RE.search(line):
            continue
        if wrong in line and right not in line and "|" in line:
            out.append({"code": "D09", "doc": _rel(path), "line": i,
                        "detail": f"文件名是{right}件，此处写「{line.strip()[:50]}」"})
    return out


# ---------------------------------------------------------------------------
# D10：模板污染
# ---------------------------------------------------------------------------
def check_foreign_tokens(path: Path) -> List[Dict[str, Any]]:
    lines = D.load(path)["lines"]
    out: List[Dict[str, Any]] = []
    for i, line in enumerate(lines, 1):
        hit = [t for t in _FOREIGN_TOKENS if t in line]
        if hit:
            out.append({"code": "D10", "doc": _rel(path), "line": i,
                        "detail": f"出现 {','.join(hit)}：{line.strip()[:50]}"})
    return out


# ---------------------------------------------------------------------------
# D11：文档头
# ---------------------------------------------------------------------------
def check_header(path: Path) -> List[Dict[str, Any]]:
    if "DE09工艺文件" not in _rel(path):
        return []
    meta = D.doc_meta(path)
    if meta["docNo"] and meta["version"]:
        return []
    missing = [k for k in ("docNo", "version") if not meta[k]]
    return [{"code": "D11", "doc": _rel(path), "line": 1,
             "detail": f"缺 {'/'.join(missing)}"}]


# ---------------------------------------------------------------------------
# D12：跨文档同参数不一致（限同一产品）
# ---------------------------------------------------------------------------
def _n(text: str) -> str:
    """参数名归一化（去空白、全角括号转半角）。"""
    return (text or "").replace(" ", "").replace("　", "") \
        .replace("（", "(").replace("）", ")")


def _iv(lim: Dict[str, Any]) -> Optional[Tuple[Optional[float], Optional[float]]]:
    """把解析结果归一成区间 ``(lo, hi)``；文本型返回 None。

    这样 `650-750bar` 与 `700±50bar` 会被当成**同一个区间**，不会误报冲突。
    """
    k, v = lim["kind"], lim["value"]
    if k == "nominal":
        return (round(v - lim["tol"], 6), round(v + lim["tol"], 6))
    if k == "range":
        return (lim["low"], lim["high"])
    if k == "upper":
        return (None, v)
    if k == "lower":
        return (v, None)
    if k == "exact":
        return (v, v)
    return None


def _scope(path: Path) -> str:
    """从文件名尾部取「适用对象」标记（如 `3050T`），用于跳过不同机台的对比。

    04-1（220T）与 04-2（3050T）公差本来就不同，不是文档缺陷。
    """
    tail = path.stem.rsplit("-", 1)[-1]
    return tail if re.fullmatch(r"[0-9]*[A-Za-z]{1,4}", tail) else ""


def check_cross_doc(paths: Iterable[Path]) -> List[Dict[str, Any]]:
    by_key: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for p in paths:
        meta = D.doc_meta(p)
        product = meta["product"] or meta["docNo"] or p.name
        scope = _scope(p)
        for r in D.iter_records(p):
            if not r["name"]:
                continue
            iv = _iv(r["limit"])
            if iv is None:
                continue
            key = (product, _n(r["name"]), scope)
            by_key.setdefault(key, []).append(
                {"iv": iv, "unit": r["limit"]["unit"], "doc": _rel(p),
                 "line": r["line"], "raw": r["raw"]})
    out: List[Dict[str, Any]] = []
    for (product, name, _scope_tok), group in by_key.items():
        sigs = {(g["iv"], g["unit"]) for g in group}
        if len(sigs) < 2:
            continue
        first = group[0]
        detail = "；".join(f"{g['raw']}（第 {g['line']} 行）" for g in group[:4])
        out.append({"code": "D12", "doc": first["doc"], "line": first["line"],
                    "detail": f"[{product.split('（')[0]}] 「{name}」= {detail}"})
    return out


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
_SEVERITY = {code: spec[1] for code, spec in RULE_NAMES.items()}


def lint(paths: List[Path], codes: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    wanted = set(codes) if codes else None
    findings: List[Dict[str, Any]] = []
    for p in paths:
        findings += check_control_plan(p)
        findings += check_cards(p)
        findings += check_limits(p)
        findings += check_tables(p)
        findings += check_totals(p)
        findings += check_sides(p)
        findings += check_foreign_tokens(p)
        findings += check_header(p)
    findings += check_cross_doc(paths)
    if wanted:
        findings = [f for f in findings if f["code"] in wanted]
    order = {c: i for i, c in enumerate(RULE_NAMES)}
    findings.sort(key=lambda f: (order.get(f["code"], 99), f["doc"], f["line"]))
    for f in findings:
        f["severity"] = _SEVERITY.get(f["code"], "")
    return findings


def _rows(findings: List[Dict[str, Any]], limit: int) -> List[List[Any]]:
    rows = []
    for f in findings[:limit] if limit else findings:
        rows.append([f["code"], f["severity"], f["doc"], f["line"], f["detail"]])
    return rows


HEADERS = ["编号", "等级", "文档", "行号", "说明"]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="工艺文档缺陷自检 D01–D12（只读）")
    ap.add_argument("--code", action="append", metavar="D01",
                    help="只看指定规则，可重复")
    ap.add_argument("--doc", metavar="SUB", help="只看文件名含该子串的文档")
    ap.add_argument("--list-rules", action="store_true", help="列出规则表")
    ap.add_argument("--limit", type=int, default=80, help="最多输出多少行（0=不限）")
    ap.add_argument("--strict", action="store_true", help="存在缺陷时退出码 1")
    add_format_args(ap)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    if args.list_rules:
        rows = [[c, n, s, d] for c, (n, s, d) in RULE_NAMES.items()]
        emit(rows, ["编号", "名称", "等级", "判读要点"], fmt=args.fmt, out=args.out,
             title="文档自检规则 D01–D12")
        return 0

    paths = doc_paths()
    if not paths:
        warn(f"找不到原文镜像目录：{SRC_DIR}")
        return 3
    if args.doc:
        paths = [p for p in paths if args.doc in _rel(p)]
        if not paths:
            warn(f"没有文件名含「{args.doc}」的文档")
            return 3

    findings = lint(paths, args.code)
    if not findings:
        emit([], HEADERS, fmt=args.fmt, out=args.out, title="文档自检：未发现缺陷",
             notes=["注意：0 缺陷只代表这 12 条规则没命中，不代表文档全对"])
        return 0

    counts: Dict[str, int] = {}
    for f in findings:
        counts[f["code"]] = counts.get(f["code"], 0) + 1
    summary = "，".join(f"{c} {n}" for c, n in sorted(counts.items()))
    emit(_rows(findings, args.limit), HEADERS, fmt=args.fmt, out=args.out,
         title=f"文档自检：{len(findings)} 条缺陷",
         notes=[f"按规则分布：{summary}",
                "**这些是原文缺陷，工具不会修**；要修就改 md_docs/md 原件再重跑同步",
                "引用这些数字时必须同时声明缺陷，否则交付会带着错"])
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
