#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把工艺文档的规范值导出成结构化快照，并生成**候选**规范限（从不改线上文件）。

产出两样东西：

1. ``conf/cc_process_specs.json`` —— 39 份文档的结构化快照
   （文档清单 + 特性/参数 + 解析后的区间），给其它工具和子代理直接读，不用再解 Markdown；
2. ``conf/cc_spec_limits_candidates.json`` —— **候选**规范限，只列
   ``conf/cc_doc_map.json`` 里标了 ``reviewed: true`` 的参数。

为什么要单独有「候选」这个环节？因为**文档工艺规范 ≠ TSDB 的 lsl/usl**：

* 03 控制计划 / 10 品质检查标准 的生效日期都晚于数据快照 2026-08-01，
  拿它去判定当天点位「超规」是把未来规范套到过去的数据上；
* 库里 78 个点位的 lsl/usl 现在是 null（``limitSource=pending``），
  填进去就等于宣称「这个点位的规范限已经被复核过」，这是一句要负责的话。

所以本脚本**永不写 `conf/cc_spec_limits.json`**。人工复核一条、在
`conf/cc_doc_map.json` 里把它的 ``reviewed`` 改成 ``true``、并写明复核人和依据，
再手工合进线上文件。第一轮预期是 0 条候选——这不是失败，是正确的起点。

典型用法::

    python3 scripts/spec_import.py                    # 只统计，不落盘
    python3 scripts/spec_import.py --write            # 写快照 + 候选
    python3 scripts/spec_import.py --check            # 快照是否与原文一致（CI 用）

退出码：0 正常 / 1 `--check` 发现快照过期 / 2 参数错 / 3 前置条件不满足。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _docs as D  # noqa: E402
from cc_cli import add_format_args, emit, note, warn  # noqa: E402

SKILL_DIR = Path(__file__).resolve().parent.parent
ROOT = SKILL_DIR.parents[1]
SRC_DIR = SKILL_DIR / "references" / "sources"

#: 快照文件
SPECS_PATH = ROOT / "conf" / "cc_process_specs.json"
#: 候选规范限（人工复核后才允许合入 cc_spec_limits.json）
CANDIDATES_PATH = ROOT / "conf" / "cc_spec_limits_candidates.json"
#: 人工复核台账
DOC_MAP_PATH = ROOT / "conf" / "cc_doc_map.json"

SCHEMA_VERSION = "1.0.0"


def _rel(p: Path) -> str:
    try:
        return p.relative_to(SRC_DIR).as_posix()
    except ValueError:                      # pragma: no cover
        return p.as_posix()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def doc_paths() -> List[Path]:
    if not SRC_DIR.is_dir():
        return []
    return sorted(SRC_DIR.rglob("*.md"))


# ---------------------------------------------------------------------------
# 构建快照
# ---------------------------------------------------------------------------
def build() -> Dict[str, Any]:
    docs: List[Dict[str, Any]] = []
    chars: List[Dict[str, Any]] = []
    params: List[Dict[str, Any]] = []
    limits: List[Dict[str, Any]] = []

    for p in doc_paths():
        rel = _rel(p)
        meta = D.doc_meta(p)
        records = D.iter_records(p)
        items = sum(1 for r in records if r["kind"] == "控制计划")
        rows = sum(1 for r in records if r["kind"] == "工艺卡")
        docs.append({
            "doc": rel,
            "docNo": meta["docNo"],
            "version": meta["version"],
            "title": meta["title"],
            "product": meta["product"],
            "updated": meta["updated"],
            "category": meta["category"],
            "controlItems": items,
            "paramRows": rows,
        })
        for r in records:
            common = {"doc": rel, "line": r["line"], "kind": r["kind"],
                      "process": r["process"], "special": r["special"]}
            if r["kind"] == "控制计划":
                chars.append({**common, "name": r["name"], "raw": r["raw"],
                              "method": r["method"],
                              "sample": r["sample"], "freq": r["freq"]})
            else:
                params.append({**common, "name": r["name"], "raw": r["raw"],
                               "section": r["processName"]})
            if r["limit"]["kind"] != "text":
                limits.append({**common, "name": r["name"], "raw": r["raw"],
                               **r["limit"]})

    manifest = _manifest_digest()
    return {
        "_meta": {
            "schemaVersion": SCHEMA_VERSION,
            "generator": "skills/cc-process-spec/scripts/spec_import.py",
            "sourceRoot": "skills/cc-process-spec/references/sources",
            "digest": manifest,
            "documents": len(docs),
            "characteristics": len(chars),
            "paramRows": len(params),
            "numericLimits": len(limits),
            "note": ("本文档是原文的结构化快照，仅供查询与对齐；"
                     "引用数值以 references/sources 的原文为准。"
                     "这些是**工艺规范**，不是 TSDB 的 lsl/usl。"),
        },
        "documents": docs,
        "characteristics": chars,
        "paramRows": params,
        "limits": limits,
    }


def _manifest_digest() -> str:
    """原文镜像的内容指纹：任何文件变动都会让它变，用于 ``--check``。"""
    h = hashlib.sha256()
    for p in doc_paths():
        h.update(_rel(p).encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------------
# 候选规范限
# ---------------------------------------------------------------------------
def _load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:      # pragma: no cover
        warn(f"{path} 不是合法 JSON：{exc}")
        return {}


def _reviewed_keys(doc_map: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """从复核台账里取「已复核」的条目：key = 参数名（归一化后）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for entry in doc_map.get("entries", []):
        if entry.get("reviewed") is True:
            out[entry.get("param", "").replace(" ", "")] = entry
    return out


def build_candidates(specs: Dict[str, Any], doc_map: Dict[str, Any]) -> Dict[str, Any]:
    reviewed = _reviewed_keys(doc_map)
    cands: List[Dict[str, Any]] = []
    for lim in specs["limits"]:
        key = (lim["name"] or "").replace(" ", "")
        entry = reviewed.get(key)
        if not entry:
            continue
        lo, hi = lim.get("low"), lim.get("high")
        if lim["kind"] == "nominal":
            lo, hi = round(lim["value"] - lim["tol"], 6), round(lim["value"] + lim["tol"], 6)
        elif lim["kind"] == "exact":
            lo = hi = lim["value"]
        cands.append({
            "param": entry.get("param", lim["name"]),
            "point": entry.get("point", ""),
            "lsl": lo, "usl": hi,
            "target": entry.get("target"),
            "unit": lim.get("unit", ""),
            "limitSource": "document",
            "status": "candidate",
            "reviewedBy": entry.get("reviewedBy", ""),
            "reviewedAt": entry.get("reviewedAt", ""),
            "evidence": {"doc": lim["doc"], "line": lim["line"], "raw": lim["raw"]},
        })
    return {
        "_meta": {
            "schemaVersion": SCHEMA_VERSION,
            "generator": "skills/cc-process-spec/scripts/spec_import.py",
            "digest": specs["_meta"]["digest"],
            "candidates": len(cands),
            "note": ("**候选**规范限，尚未进入 conf/cc_spec_limits.json。"
                     "人工确认无误后按 param/point 手工合入，再改 limitSource。"),
        },
        "candidates": cands,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="工艺文档 → 结构化快照 / 候选规范限（不改线上文件）")
    ap.add_argument("--write", action="store_true",
                    help="落盘 conf/cc_process_specs.json 与候选文件（默认只统计）")
    ap.add_argument("--check", action="store_true",
                    help="检查现有快照是否与原文一致，不一致 exit 1")
    ap.add_argument("--specs", metavar="PATH", default=str(SPECS_PATH),
                    help="快照输出路径")
    ap.add_argument("--doc-map", metavar="PATH", default=str(DOC_MAP_PATH),
                    help="人工复核台账路径")
    ap.add_argument("--limit", type=int, default=20, help="预览行数（0=不预览）")
    ap.add_argument("--strict", action="store_true", help="有未解析条目时 exit 1")
    add_format_args(ap)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    if not SRC_DIR.is_dir():
        warn(f"找不到原文镜像目录：{SRC_DIR}（先跑 skills/_shared/cc_docsync.py --sync）")
        return 3

    specs = build()
    meta = specs["_meta"]
    specs_path = Path(args.specs)
    cands = build_candidates(specs, _load_json(Path(args.doc_map)))

    if args.check:
        old = _load_json(specs_path)
        old_digest = (old.get("_meta") or {}).get("digest", "")
        same = old_digest == meta["digest"]
        emit([["原文指纹", meta["digest"], old_digest or "(无快照)", "一致" if same else "过期"]],
             ["项目", "当前", "快照", "判定"], fmt=args.fmt, out=args.out,
             title="工艺文档快照一致性")
        if not same:
            warn("快照已过期，跑 `spec_import.py --write` 重新生成")
            return 1
        return 0

    rows = [
        ["文档", meta["documents"], ""],
        ["控制计划特性条目", meta["characteristics"], ""],
        ["工艺卡参数行", meta["paramRows"], ""],
        ["可解析为数值限", meta["numericLimits"], "其余为多条款/纯文字"],
        ["已复核的候选规范限", len(cands["candidates"]),
         "在 conf/cc_doc_map.json 里标 reviewed:true 才会出现"],
    ]
    unparsed = meta["characteristics"] + meta["paramRows"] - meta["numericLimits"]

    if args.write:
        _write_json(specs_path, specs)
        _write_json(CANDIDATES_PATH, cands)
        note(f"已写入 {specs_path.relative_to(ROOT)} 与 {CANDIDATES_PATH.relative_to(ROOT)}")

    emit(rows, ["项目", "数量", "说明"], fmt=args.fmt, out=args.out,
         title=("工艺文档结构化快照" if args.write else "工艺文档结构化快照（未落盘，加 --write）"),
         notes=[f"原文指纹 {meta['digest']}",
                f"{unparsed} 条无法解析为数值限（多条款/纯文字），属正常",
                "**不会写 conf/cc_spec_limits.json**：文档工艺规范 ≠ TSDB 的 lsl/usl",
                "候选数 0 是正常的起点——每条都要人工复核并写明依据"])

    if args.strict and unparsed:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
