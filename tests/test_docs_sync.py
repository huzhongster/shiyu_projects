#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档分发层验收：真源唯一、镜像可校验、清单与磁盘一致、索引齐全。

    python3 tests/test_docs_sync.py [-v]

只用标准库。断言分四组：

A. 分发配置       conf/cc_doc_distribution.json 结构合法、目标技能都存在、排除项生效
B. 镜像完整性     每个目标的 references/sources/ 与源文件逐字节一致（sha256）
C. 清单自洽       sources.manifest.json 的 count/bytes/lines 与磁盘一致，且每条记录都在
D. 索引与闸门     每个目标都有 references/_index.md；`cc_docsync.py --check --all` 退出 0

为什么要有这个文件：
    镜像目录是**只读副本**，靠人工纪律保证不了。一旦有人（或某次重构）就地改了一份
    副本，技能看到的口径就和真源分叉了，而所有上层结论都会跟着错——而且不会有任何
    报错。这个脚本把"真源 == 镜像"变成可执行断言。
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
DIST = ROOT / "conf" / "cc_doc_distribution.json"
DOCSYNC = SKILLS / "_shared" / "cc_docsync.py"

VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv
_RESULT = {"n": 0, "ok": 0, "fail": []}

# 当前镜像基线：13 个受益技能 + cc-process-spec 全量 39 份 = 89 个文件。
# 这个数字故意写死在断言里——它变了就说明分发面变了，需要人确认，而不是悄悄漂移。
EXPECTED_MIRRORED_FILES = 89


def check(cond, label, extra=""):
    _RESULT["n"] += 1
    if cond:
        _RESULT["ok"] += 1
        if VERBOSE:
            print("  ok   %s" % label)
        return True
    _RESULT["fail"].append(label)
    print("  FAIL %s%s" % (label, ("  <- " + str(extra)) if extra else ""))
    return False


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(args):
    return subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True)


def targets():
    return json.loads(DIST.read_text(encoding="utf-8"))["targets"]


def resolve(target_dir, spec_files, source_root):
    """把分发配置里的 files 展开成源文件路径列表（与 cc_docsync 同一套规则）。"""
    out = []
    for spec in spec_files:
        if spec == "*":
            out.extend(sorted(p for p in source_root.rglob("*.md")))
        elif spec.endswith("/"):
            d = source_root / spec.rstrip("/")
            out.extend(sorted(d.rglob("*.md")) if d.is_dir() else [])
        else:
            out.append(source_root / spec)
    return out


# --------------------------------------------------------------------------- A
def test_distribution():
    if not check(DIST.exists(), "分发配置存在 conf/cc_doc_distribution.json"):
        return
    dist = json.loads(DIST.read_text(encoding="utf-8"))
    check(set(dist) >= {"_meta", "targets"}, "分发配置有 _meta / targets")
    meta = dist["_meta"]
    check(meta.get("sourceRoot") == "md_docs/md", "真源目录为 md_docs/md", meta.get("sourceRoot"))
    check("assets" in (meta.get("exclude") or []), "assets（图片）被排除，不进镜像")

    tgt = dist["targets"]
    check(len(tgt) == 13, "分发目标是 13 个技能", str(len(tgt)))
    check(all((SKILLS / name / "SKILL.md").exists() for name in tgt),
          "每个目标技能都存在且有 SKILL.md",
          [n for n in tgt if not (SKILLS / n / "SKILL.md").exists()])
    check("cc-influxdb-skill" not in tgt,
          "cc-influxdb-skill 不在分发目标内（它用自带的 SKILL.md 工作，不需要文档镜像）")

    source_root = ROOT / meta["sourceRoot"]
    missing = []
    for name, cfg in tgt.items():
        check(isinstance(cfg.get("why"), str) and cfg["why"].strip(),
              "%s 写明了为什么需要这批文档" % name)
        for spec in cfg.get("files") or []:
            if spec == "*":
                continue
            p = source_root / (spec.rstrip("/") if spec.endswith("/") else spec)
            if not p.exists():
                missing.append("%s :: %s" % (name, spec))
    check(not missing, "分发配置引用的源文件/目录都存在", missing[:5])


# --------------------------------------------------------------------------- B
def test_mirror_bytes():
    dist = json.loads(DIST.read_text(encoding="utf-8"))
    source_root = ROOT / dist["_meta"]["sourceRoot"]
    total = 0
    bad, absent = [], []
    for name, cfg in dist["targets"].items():
        srcs = resolve(name, cfg.get("files") or [], source_root)
        total += len(srcs)
        for src in srcs:
            if not src.exists():
                absent.append(str(src.relative_to(ROOT)))
                continue
            rel = src.relative_to(source_root)
            # 空间差异（dst 里的可读化目录名）由 manifest 记录，这里按 manifest 找
            manifest_path = SKILLS / name / "references" / "sources.manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            src_rel = src.relative_to(ROOT).as_posix()
            entry = next((f for f in manifest["files"]
                          if f["src"] == src_rel), None)
            if entry is None:
                bad.append("%s 未登记在 manifest: %s" % (name, rel))
                continue
            dst = SKILLS / name / "references" / "sources" / entry["dst"]
            if not dst.exists():
                absent.append(str(dst.relative_to(ROOT)))
            elif sha256(dst) != sha256(src):
                bad.append("%s 副本与真源不一致: %s" % (name, rel))
    check(total == EXPECTED_MIRRORED_FILES,
          "分发面共 %d 个文件" % EXPECTED_MIRRORED_FILES, str(total))
    check(not absent, "所有应镜像的文件都已落地", absent[:5])
    check(not bad, "所有副本与真源逐字节一致（无人手工改过副本）", bad[:5])


# --------------------------------------------------------------------------- C
def test_manifest_consistency():
    manifests = sorted(SKILLS.glob("*/references/sources.manifest.json"))
    check(len(manifests) == 13, "13 个技能各有一份 sources.manifest.json", str(len(manifests)))
    total = 0
    problems = []
    for mpath in manifests:
        skill_dir = mpath.parents[1]
        name = skill_dir.name
        m = json.loads(mpath.read_text(encoding="utf-8"))
        meta, files = m.get("_meta", {}), m.get("files") or []
        total += len(files)
        if meta.get("skill") != name:
            problems.append("%s meta.skill=%s" % (name, meta.get("skill")))
        if meta.get("count") != len(files):
            problems.append("%s meta.count=%s != len(files)=%s"
                            % (name, meta.get("count"), len(files)))
        if meta.get("totalBytes") != sum(f["bytes"] for f in files):
            problems.append("%s totalBytes 与逐条字节数不符" % name)
        if meta.get("totalLines") != sum(f["lines"] for f in files):
            problems.append("%s totalLines 与逐条行数不符" % name)
        for f in files:
            dst = mpath.parent / "sources" / f["dst"]
            if not dst.exists():
                problems.append("%s 缺文件 %s" % (name, f["dst"]))
            elif dst.stat().st_size != f["bytes"]:
                problems.append("%s 字节数变了 %s" % (name, f["dst"]))
        on_disk = [p for p in (mpath.parent / "sources").rglob("*") if p.is_file()]
        if len(on_disk) != len(files):
            problems.append("%s 磁盘 %d 个文件 vs manifest %d 条"
                            % (name, len(on_disk), len(files)))
    check(total == EXPECTED_MIRRORED_FILES,
          "manifest 合计 %d 条记录" % EXPECTED_MIRRORED_FILES, str(total))
    check(not problems, "manifest 的 count/bytes/lines 与磁盘完全自洽", problems[:6])


# --------------------------------------------------------------------------- D
def test_index_and_gate():
    dist = json.loads(DIST.read_text(encoding="utf-8"))
    no_index = [n for n in dist["targets"]
                if not (SKILLS / n / "references" / "_index.md").exists()]
    check(not no_index, "每个目标技能都有 references/_index.md", no_index)

    if not DOCSYNC.exists():
        check(False, "cc_docsync.py 存在")
        return
    r = run([sys.executable, str(DOCSYNC), "--check", "--all"])
    check(r.returncode == 0, "cc_docsync.py --check --all 退出 0",
          (r.stdout or r.stderr).strip().splitlines()[-3:])


def main():
    print("== A 分发配置 ==")
    test_distribution()
    print("== B 镜像完整性 ==")
    test_mirror_bytes()
    print("== C 清单自洽 ==")
    test_manifest_consistency()
    print("== D 索引与闸门 ==")
    test_index_and_gate()

    print("\n断言 %d 条 | 通过 %d | 失败 %d"
          % (_RESULT["n"], _RESULT["ok"], len(_RESULT["fail"])))
    if _RESULT["fail"]:
        print("总判定：失败 ✗")
        return 1
    print("总判定：通过 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
