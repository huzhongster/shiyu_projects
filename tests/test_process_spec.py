#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""工艺规范 / 文档证据层（``cc-process-spec``）验收脚本。

设计原则
--------
1. **锁口径，不锁"某一天的数字"。**
   唯一刻意写死的数字是文档缺陷基线与抽取条数——它们不是"实测值"，而是
   **这批文档自身的事实**；文档不变，它们就不该变。文档更新后这里失败是
   提示"去核对 ``doc_lint.py --list-rules`` 并更新基线"，不是误报。
2. **不许碰线上规范限。**
   ``spec_import`` 的写入路径要验：能生成快照与候选，但**永不**产生
   ``conf/cc_spec_limits.json``；候选数在台账全为 ``reviewed:false`` 时必须为 0。
3. **纯标准库 + 离线**，可直接 ``python tests/test_process_spec.py`` 运行。

用法::

    python tests/test_process_spec.py        # 全量
    python tests/test_process_spec.py -v     # 打印每条断言明细
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "cc-process-spec" / "scripts"
for _p in (ROOT / "skills" / "_shared", SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _docs as D          # noqa: E402
import doc_lint as DL      # noqa: E402
import spec_import as SI   # noqa: E402

SOURCES = ROOT / "skills" / "cc-process-spec" / "references" / "sources"

#: 文档缺陷基线（文档不改，这些数字就不该变）
LINT_BASELINE = {
    "D01": 13, "D02": 6, "D04": 2, "D07": 9, "D08": 1,
    "D09": 1, "D10": 2, "D12": 6, "D13": 2,
}

RESULTS: List[Tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    RESULTS.append((bool(ok), name, detail))


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    """跑技能 CLI（子进程），返回 CompletedProcess；输出丢弃以免污染测试输出。"""
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
    )


# ---------------------------------------------------------------- 解析内核
def test_parse_limit() -> None:
    cases = [
        # (原文, kind, low, high, value, unit)
        ("110±30mm", "nominal", 80.0, 140.0, 110.0, "mm"),
        ("180-250bar", "range", 180.0, 250.0, 215.0, "bar"),
        ("K≤0.5", "upper", None, 0.5, 0.5, ""),
        ("密度≥2.63g/cm³", "lower", 2.63, None, 2.63, "g/cm³"),
        ("999", "exact", 999.0, 999.0, 999.0, ""),
        ("7±3S", "nominal", 4.0, 10.0, 7.0, "S"),
        # 多条款 / 无数字：必须落 text，绝不猜
        ("密度≥2.63g/cm³，密度当量≤1.5%", "text", None, None, None, ""),
        ("1/80~160浓度1.1~1.6", "text", None, None, None, ""),
        ("目视无浮渣", "text", None, None, None, ""),
        ("", "text", None, None, None, ""),
    ]
    for raw, kind, low, high, value, unit in cases:
        got = D.parse_limit(raw)
        ok = (got["kind"] == kind and got["low"] == low and got["high"] == high
              and got["value"] == value and got["unit"] == unit)
        check(ok, f"parse_limit({raw!r}) → {kind}",
              f"got={ {k: got[k] for k in ('kind', 'low', 'high', 'value', 'unit')} }")


def test_interval_equivalence() -> None:
    """区间归一是 D12 不误报的前提：`650-750bar` 与 `700±50bar` 必须等价。"""
    a = D.parse_limit("650-750bar")
    b = D.parse_limit("700±50bar")
    iv_a = DL._iv(a)
    iv_b = DL._iv(b)
    check(iv_a == iv_b == (650.0, 750.0), "区间归一：650-750bar ≡ 700±50bar",
          f"{iv_a} vs {iv_b}")
    check(DL._iv(D.parse_limit("目视")) is None, "_iv(text) 返回 None（不参与对照）")


def test_control_item_fingerprint() -> None:
    """PFMEA 条目不能混进控制计划：指纹是 spec 或（过程/产品特性 + 特性编号）。"""
    plan_item = {"过程名称": "压铸", "产品特性": "铝液密度",
                 "产品／过程规范／公差": "密度≥2.63g/cm³"}
    pfmea_item = {"潜在失效模式": "气孔", "潜在失效后果": "强度不足",
                  "严重度": "7", "建议措施": "调整压射速度"}
    feature_item = {"过程特性": "模温", "特性编号": "CC-01"}
    check(D.is_control_item(plan_item), "控制计划条目被识别")
    check(not D.is_control_item(pfmea_item), "PFMEA 条目被排除")
    check(D.is_control_item(feature_item), "带特性编号的特性条目被识别")


# ---------------------------------------------------------------- 抽取数量
def test_extraction_counts() -> None:
    plan = SOURCES / "DE09工艺文件" / "03-控制计划-DE09左右前减振塔.md"
    card = SOURCES / "DE09工艺文件" / "04-1-压铸工艺卡-DE09减振塔-10.16.md"
    items = list(D.iter_control_items(plan))
    check(len(items) == 146, "03-控制计划抽取 146 条", f"got={len(items)}")
    rows = list(D.iter_param_rows(card))
    check(len(rows) == 83, "04-1 压铸工艺卡抽取 83 行参数", f"got={len(rows)}")

    docs = DL.doc_paths()
    check(len(docs) == 39, "镜像文档 39 份", f"got={len(docs)}")
    recs = [r for p in docs for r in D.iter_records(p)]
    kinds = {r["kind"] for r in recs}
    check(kinds == {"控制计划", "工艺卡"}, "记录只分控制计划/工艺卡两类", str(kinds))
    check(len(recs) == 672, "记录总数 672（362 特性 + 310 参数行）", f"got={len(recs)}")


# ---------------------------------------------------------------- 缺陷基线
def test_lint_baseline() -> None:
    findings = DL.lint(DL.doc_paths())
    counts: Dict[str, int] = {}
    for f in findings:
        counts[f["code"]] = counts.get(f["code"], 0) + 1
    check(counts == LINT_BASELINE, "D 规则基线未漂移",
          f"got={counts} want={LINT_BASELINE}")

    codes = {c: [f for f in findings if f["code"] == c] for c in LINT_BASELINE}
    check(any("08-3" in f["doc"] for f in codes["D08"]), "D08 命中 08-3 包装总重矛盾")
    check(any("04-4" in f["doc"] for f in codes["D09"]), "D09 命中 04-4 左右件矛盾")
    check(any("CM61A" in f["detail"] for f in codes["D10"]), "D10 命中模板污染 CM61A")
    check(any("V>P" in f["detail"] for f in codes["D12"]), "D12 命中 V>P 转换条件三值不一致")
    check(all(f["severity"] in {"高", "中", "低"} for f in findings),
          "每条缺陷都有等级")


# ---------------------------------------------------------------- CL1 契约
def test_cli_contract() -> None:
    r = run("spec_lookup.py", "--param", "压射位置4", "--fmt", "json")
    ok = r.returncode == 0
    try:
        payload = json.loads(r.stdout)
        ok = ok and payload["count"] >= 1
        rows = payload["rows"]
        ok = ok and any("600±30mm" in v for row in rows for v in row.values())
    except Exception as exc:  # noqa: BLE001
        ok = False
        payload = {"error": str(exc), "stdout": r.stdout[:200]}
    check(ok, "spec_lookup --param 压射位置4 返回 600±30mm（JSON 可机读）", str(payload)[:160])

    r = run("spec_lookup.py", "--compare", "压射位置4")
    check(r.returncode == 0, "--compare 一致时 exit 0", f"rc={r.returncode}")

    r = run("spec_lookup.py", "--param", "这个参数不存在ZZZ")
    check(r.returncode == 3, "--param 无结果时 exit 3", f"rc={r.returncode}")

    r = run("spec_lookup.py")
    check(r.returncode == 2, "不给任何选择器时 exit 2", f"rc={r.returncode}")

    r = run("doc_lint.py", "--strict")
    check(r.returncode == 1, "doc_lint --strict 有缺陷时 exit 1", f"rc={r.returncode}")

    r = run("doc_lint.py", "--code", "D08")
    check(r.returncode == 0, "doc_lint 不带 --strict 时 exit 0", f"rc={r.returncode}")


# ---------------------------------------------------------------- 导入闸门
def test_import_gate() -> None:
    specs = SI.build()
    meta = specs["_meta"]
    check(len(specs["documents"]) == 39, "build(): 39 份文档", str(len(specs["documents"])))
    check(len(specs["characteristics"]) == 362, "build(): 362 条特性",
          str(len(specs["characteristics"])))
    check(len(specs["paramRows"]) == 310, "build(): 310 行参数", str(len(specs["paramRows"])))
    check(len(specs["limits"]) == 308, "build(): 308 条数值限", str(len(specs["limits"])))
    check(meta["schemaVersion"] == SI.SCHEMA_VERSION, "快照带 schemaVersion")
    check(len(meta["digest"]) == 16, "原文指纹 16 位十六进制", meta["digest"])

    doc_map = json.loads(SI.DOC_MAP_PATH.read_text(encoding="utf-8"))
    cands = SI.build_candidates(specs, doc_map)
    check(cands["_meta"]["candidates"] == 0, "台账全 reviewed:false ⇒ 候选 0 条",
          str(cands["_meta"]["candidates"]))
    check(all(e.get("reviewed") is False for e in doc_map["entries"]),
          "台账当前没有任何条目被标 reviewed:true")

    # 人为标一条 reviewed:true → 必须真的产生候选（证明解锁路径通）
    probe = json.loads(json.dumps(doc_map, ensure_ascii=False))
    target = next(e for e in probe["entries"] if e["param"] == "压射位置4")
    target.update(point="PW_P_POS4_DEMO", target=600.0, reviewed=True,
                  reviewedBy="test", reviewedAt="2026-11-16", basis="单元测试")
    cands2 = SI.build_candidates(specs, probe)
    got = cands2["_meta"]["candidates"]
    # 04-1 与 04-2 都写了该参数，所以按「文档×参数」出两条
    check(got == 2, "标 reviewed:true 后产生 2 条候选（04-1/04-2 各一）", str(got))
    ok = all(c["param"] == "压射位置4" and c["lsl"] == 570.0 and c["usl"] == 630.0
             and c["limitSource"] == "document" and c["status"] == "candidate"
             and c["point"] == "PW_P_POS4_DEMO" and c["evidence"]["doc"]
             and c["evidence"]["line"] for c in cands2["candidates"])
    check(ok, "候选带 lsl/usl/point/limitSource=document/evidence",
          json.dumps(cands2["candidates"][:1], ensure_ascii=False)[:200])

    # 写入路径不得指向线上规范限
    names = {SI.SPECS_PATH.name, SI.CANDIDATES_PATH.name}
    check("cc_spec_limits.json" not in names, "导入器不写 conf/cc_spec_limits.json", str(names))


def test_snapshot_fresh() -> None:
    r = run("spec_import.py", "--check")
    check(r.returncode == 0, "spec_import --check 快照与原文一致",
          (r.stdout + r.stderr)[-200:])
    snapshot = json.loads(SI.SPECS_PATH.read_text(encoding="utf-8"))
    live = SI.build()["_meta"]["digest"]
    check(snapshot["_meta"]["digest"] == live, "快照指纹 == 现场指纹",
          f"{snapshot['_meta']['digest']} vs {live}")

    # 不改文件：--write 只落在 conf/，sources 必须逐字节不变
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in SI.doc_paths()}
    check(len(before) == 39, "指纹采样 39 份")
    r = run("spec_import.py", "--limit", "0")
    after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in SI.doc_paths()}
    check(before == after, "导入器读取后原文逐字节不变", "有文件被改写")

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "cands.json"
        out.write_text(json.dumps(SI.build_candidates(
            SI.build(), json.loads(SI.DOC_MAP_PATH.read_text(encoding="utf-8"))),
            ensure_ascii=False), encoding="utf-8")
        check(out.exists() and json.loads(out.read_text(encoding="utf-8"))["_meta"]["candidates"] == 0,
              "候选可落到任意临时路径且为 0 条")


# ---------------------------------------------------------------- 镜像层
def test_mirror() -> None:
    manifest_path = SOURCES.parent / "sources.manifest.json"
    check(manifest_path.exists(), "sources.manifest.json 存在")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files") or manifest.get("entries") or []
    check(len(files) == 39, "清单登记 39 个文件", f"got={len(files)}")
    index = SOURCES.parent / "_index.md"
    check(index.exists() and index.stat().st_size > 2000, "references/_index.md 已生成",
          str(index.stat().st_size if index.exists() else 0))

    r = subprocess.run([sys.executable, str(ROOT / "skills" / "_shared" / "cc_docsync.py"),
                        "--check", "--skill", "cc-process-spec"],
                       cwd=str(ROOT), capture_output=True, text=True, timeout=180)
    check(r.returncode == 0, "cc_docsync --check 无漂移", (r.stdout + r.stderr)[-200:])


def main(argv: List[str]) -> int:
    verbose = "-v" in argv or "--verbose" in argv
    tests = [
        test_parse_limit, test_interval_equivalence, test_control_item_fingerprint,
        test_extraction_counts, test_lint_baseline, test_cli_contract,
        test_import_gate, test_snapshot_fresh, test_mirror,
    ]
    for fn in tests:
        before = len(RESULTS)
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(False, f"{fn.__name__} 未抛异常", f"{type(exc).__name__}: {exc}")
        for ok, name, detail in RESULTS[before:]:
            if ok and not verbose:
                continue
            mark = "✓" if ok else "✗"
            print(f"  {mark} {name}" + (f"  [{detail}]" if detail and not ok else ""))

    failed = [r for r in RESULTS if not r[0]]
    print(f"\n断言 {len(RESULTS)} 条 | 通过 {len(RESULTS) - len(failed)} | 失败 {len(failed)}")
    if failed:
        print("\n失败明细：")
        for _, name, detail in failed:
            print(f"  ✗ {name}  [{detail}]")
        return 1
    print("总判定：通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
