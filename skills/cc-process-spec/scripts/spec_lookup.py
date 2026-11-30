#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按参数名 / 工序号 / 关键词查工艺文档里的规范值，并跨文档对照。

典型用法::

    # 一个参数到底怎么规定的（控制计划 + 工艺卡都列出来）
    python3 scripts/spec_lookup.py --param 压射位置1 --fmt table

    # 查不到全名就模糊查
    python3 scripts/spec_lookup.py --keyword 冷却水 --keyword 流量

    # 只列某一工序
    python3 scripts/spec_lookup.py --process 220

    # 只列特殊特性 [I]/[R]
    python3 scripts/spec_lookup.py --special

    # 同一参数在不同文档里是否一致（冲突会被标出来）
    python3 scripts/spec_lookup.py --compare 压射位置4

    # 这个技能手上有哪些文档
    python3 scripts/spec_lookup.py --list-docs

**它只回答「文档怎么写的」**，不回答「当天实测多少」「合不合格」——那分别是
`cc-anomaly-detection` / `cc-spc` 的事；也不回答「能不能当规范限」，那是
`spec_import.py --write-spec-limits --only-reviewed` 的事。

退出码：0 有结果 / 1 `--strict` 且存在文档间冲突 / 2 参数错 / 3 无结果。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _docs as D  # noqa: E402
from cc_cli import add_format_args, emit, note, warn  # noqa: E402

#: 本技能目录（``skills/cc-process-spec``）
SKILL_DIR = Path(__file__).resolve().parent.parent

#: 原文镜像目录
SRC_DIR = SKILL_DIR / "references" / "sources"


# ---------------------------------------------------------------------------
# 采集
# ---------------------------------------------------------------------------
def doc_paths() -> List[Path]:
    if not SRC_DIR.is_dir():
        return []
    return sorted(SRC_DIR.rglob("*.md"))


def _norm(text: str) -> str:
    """归一化参数名：去空白、全角括号转半角，便于 --param 精确比对。"""
    t = (text or "").replace(" ", "").replace("　", "")
    return t.replace("（", "(").replace("）", ")")


def collect() -> List[Dict[str, Any]]:
    """把所有文档的控制计划条目与工艺卡参数行摊平成统一记录。"""
    recs: List[Dict[str, Any]] = []
    for p in doc_paths():
        rel = p.relative_to(SRC_DIR).as_posix()
        for r in D.iter_records(p):
            r = dict(r)
            r["doc"] = rel
            recs.append(r)
    return recs


# ---------------------------------------------------------------------------
# 过滤
# ---------------------------------------------------------------------------
def filter_recs(recs: Iterable[Dict[str, Any]], args: argparse.Namespace) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for r in recs:
        if args.param and _norm(r["name"]) != _norm(args.param[0] if len(args.param) == 1 else args.param):
            continue
        if args.keyword:
            hay = _norm(r["name"]) + _norm(r["raw"]) + _norm(r["processName"])
            if not all(_norm(k) in hay for k in args.keyword):
                continue
        if args.process and _norm(r["process"]) != _norm(args.process):
            continue
        if args.doc and _norm(args.doc) not in _norm(r["doc"]):
            continue
        if args.kind:
            want = "控制计划" if args.kind == "plan" else "工艺卡"
            if r["kind"] != want:
                continue
        if args.special and not r["special"]:
            continue
        if args.parsed_only and r["limit"]["kind"] == "text":
            continue
        if args.unparsed and r["limit"]["kind"] != "text":
            continue
        out.append(r)
    return out


def _fmt_limit(lim: Dict[str, Any]) -> str:
    """把解析结果压成一个短标记，便于扫表。"""
    k = lim["kind"]
    if k == "nominal":
        return f"{lim['value']:g}±{lim['tol']:g}{lim['unit']}"
    if k == "range":
        return f"{lim['low']:g}~{lim['high']:g}{lim['unit']}"
    if k == "upper":
        return f"≤{lim['value']:g}{lim['unit']}"
    if k == "lower":
        return f"≥{lim['value']:g}{lim['unit']}"
    if k == "exact":
        return f"={lim['value']:g}{lim['unit']}"
    return "—"


def _rows(recs: List[Dict[str, Any]]) -> List[List[Any]]:
    rows = []
    for r in recs:
        rows.append([
            r["doc"], r["kind"], r["process"], r["processName"] or "",
            r["name"] or "(无特性名)", r["raw"] or "",
            _fmt_limit(r["limit"]), r["special"] or "", r["line"],
        ])
    return rows


HEADERS = ["文档", "类型", "工序/序号", "工序名/分栏", "参数/特性", "规范原文",
           "解析", "特殊特性", "行号"]


# ---------------------------------------------------------------------------
# 对照
# ---------------------------------------------------------------------------
def compare(recs: List[Dict[str, Any]], name: str) -> Dict[str, Any]:
    """同一参数在各文档里的规范值是否一致。"""
    target = _norm(name)
    hits = [r for r in recs if _norm(r["name"]) == target]
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in hits:
        key = _fmt_limit(r["limit"]) if r["limit"]["kind"] != "text" else (r["raw"] or "—")
        groups.setdefault(key, []).append(r)
    verdict = "not-found" if not hits else ("consistent" if len(groups) <= 1 else "conflict")
    return {"name": name, "hits": hits, "groups": groups, "verdict": verdict}


# ---------------------------------------------------------------------------
# 文档清单
# ---------------------------------------------------------------------------
def list_docs() -> List[List[Any]]:
    rows = []
    for p in doc_paths():
        rel = p.relative_to(SRC_DIR).as_posix()
        meta = D.doc_meta(p)
        items = D.iter_control_items(p)
        params = D.iter_param_rows(p)
        rows.append([rel, meta["docNo"] or "—", meta["version"] or "—",
                     len(items), len(params), D.count_lines(p) if hasattr(D, "count_lines") else
                     p.read_text(encoding="utf-8", errors="replace").count("\n") + 1])
    return rows


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="查工艺文档里的规范值（只读原文，不连数据库）")
    ap.add_argument("--param", nargs="+", metavar="NAME",
                    help="参数名精确匹配（可给多个词，合并成一个名字）")
    ap.add_argument("--keyword", action="append", metavar="KW",
                    help="模糊关键词，可重复；必须全部命中（AND）")
    ap.add_argument("--process", metavar="NO", help="工序号（控制计划）或参数序号（工艺卡）")
    ap.add_argument("--doc", metavar="SUB", help="只查文件名含该子串的文档")
    ap.add_argument("--kind", choices=("plan", "card"),
                    help="plan=控制计划 / card=工艺卡")
    ap.add_argument("--special", action="store_true", help="只列带特殊特性标记的条目")
    ap.add_argument("--parsed-only", action="store_true", help="只列已解析成数值限的条目")
    ap.add_argument("--unparsed", action="store_true", help="只列解析不了的条目（人工看）")
    ap.add_argument("--compare", metavar="NAME", help="跨文档对照某参数，冲突时退出码 1")
    ap.add_argument("--list-docs", action="store_true", help="列出可用文档")
    ap.add_argument("--limit", type=int, default=40, help="最多输出多少行（默认 40，0=不限）")
    ap.add_argument("--strict", action="store_true", help="有文档间冲突时退出码 1")
    add_format_args(ap)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    if not SRC_DIR.is_dir():
        warn(f"找不到原文镜像目录：{SRC_DIR}（先跑 skills/_shared/cc_docsync.py --sync）")
        return 3

    if args.list_docs:
        rows = list_docs()
        emit(rows, ["文档", "文件编号", "版本", "控制计划条目", "工艺卡参数", "行数"],
             fmt=args.fmt, out=args.out, title="工艺文档清单",
             notes=[f"共 {len(rows)} 份，镜像目录：references/sources/"])
        return 0

    recs = collect()

    if args.compare:
        res = compare(recs, args.compare)
        if res["verdict"] == "not-found":
            warn(f"没有名为「{args.compare}」的参数；试试 --keyword")
            return 3
        rows = []
        for value, group in res["groups"].items():
            for r in group:
                rows.append([r["doc"], r["kind"], r["process"], r["name"],
                             value, r["raw"], r["line"]])
        title = ("跨文档对照：" + args.compare +
                 ("" if res["verdict"] == "consistent" else "（**文档间不一致**）"))
        emit(rows, ["文档", "类型", "工序", "参数", "解析值", "原文", "行号"],
             fmt=args.fmt, out=args.out, title=title,
             notes=[f"{len(res['hits'])} 条命中，{len(res['groups'])} 种不同取值"])
        if res["verdict"] == "conflict":
            return 1
        return 0

    if not (args.param or args.keyword or args.process or args.special or args.doc
            or args.parsed_only or args.unparsed):
        ap.error("请至少给出 --param / --keyword / --process / --doc / --special / "
                 "--parsed-only / --unparsed / --compare / --list-docs 之一")

    hits = filter_recs(recs, args)
    if not hits:
        warn("没有命中。换关键词，或先用 --list-docs 看有哪些文档 / "
             "用 --unparsed 看是否被解析过滤掉了。")
        return 3

    total = len(hits)
    if args.limit and total > args.limit:
        note(f"命中 {total} 条，只显示前 {args.limit} 条（--limit 0 看全部）")
        hits = hits[: args.limit]

    unparsed = sum(1 for r in hits if r["limit"]["kind"] == "text")
    emit(_rows(hits), HEADERS, fmt=args.fmt, out=args.out,
         title="工艺规范查询",
         notes=[f"来源：references/sources/（只读镜像），命中 {total} 条",
                "「解析」列是机器解析值，仅用于对齐，**以「规范原文」列为准**",
                f"其中 {unparsed} 条无法解析为数值限（多条款/纯文字），属正常",
                "这些是**工艺规范**，不是 TSDB 的 lsl/usl，不能直接当能力指数的规范限"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
