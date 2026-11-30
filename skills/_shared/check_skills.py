#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸技能集 —— 自检工具（模拟 deepagents SkillsMiddleware 的解析行为）。

deepagent 的 ``SkillsMiddleware`` 用下面这段正则 + ``yaml.safe_load`` 读
frontmatter，本脚本 **1:1 复刻**，目的不是"看起来对"，而是"能被真的加载"：

    _FM_RE = re.compile(r"^---\\s*\\n(.*?)\\n---\\s*\\n", re.S)

它只认这几个键：``name`` / ``description`` / ``license`` / ``compatibility`` /
``metadata`` / ``allowed-tools``（**连字符**）。
``allowed_tools``（下划线）会被静默忽略 —— deepagent 仓库里有 12 个技能
踩了这个坑，工具提示全部失效而没有任何报错。本脚本把它标成 **ERROR**。

检查项
------
1. 目录结构：``skills/<dir>/SKILL.md``，只允许一层（嵌套的技能不会被发现）
2. frontmatter 可解析、``name`` 与目录名一致、``description`` ≤1024 字符
3. ``allowed-tools`` 用连字符、内容非空
4. 忽略键告警（version / author / tags / argument-hint / ...）
5. 正文有一级标题，且 ``scripts/xxx.py`` 引用在磁盘上真实存在
6. **凭据泄漏扫描**：64 位以上十六进制串、``token = "..."`` 明文赋值
7. ``python -m py_compile`` 语法检查（``--compile``，默认开）
8. ``--check-references``：``references/sources/`` 副本与本技能
   ``sources.manifest.json`` 的 sha256/字节数是否一致（副本被人就地改过就报 E
RROR；
   与 ``cc_docsync.py --check`` 分工：那个比的是「manifest vs 真源」）

用法::

    python3 skills/_shared/check_skills.py               # 全量检查
    python3 skills/_shared/check_skills.py --verbose     # 打印每个技能的键
    python3 skills/_shared/check_skills.py --no-compile  # 只查结构
    python3 skills/_shared/check_skills.py cc-rca        # 只查指定技能
    python3 skills/_shared/check_skills.py --check-references   # 加查文档副本

退出码：0 全绿；1 有 ERROR。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import py_compile
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover
    print("需要 PyYAML：pip install pyyaml", file=sys.stderr)
    raise SystemExit(2)

SKILLS_DIR = Path(__file__).resolve().parents[1]

#: 与 deepagents.middleware.skills 完全一致
FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)

#: loader 真正消费的键
CONSUMED_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
#: 在生态里流传但 loader 完全忽略的键
IGNORED_KEYS = {
    "version", "author", "tags", "argument-hint", "argument_hint",
    "user-invocable", "disable-model-invocation", "allowed_tools", "tools",
}
#: 这些目录不是技能（无 SKILL.md 或明确排除）
NON_SKILL_DIRS = {"_shared", "__pycache__", "log", "logs", "node_modules", ".git"}

DESC_MAX = 1024
COMPAT_MAX = 500

_HEX64 = re.compile(r"\b[0-9a-fA-F]{64,}\b")
_TOKEN_ASSIGN = re.compile(
    r"""(?ix)
    (?:^|[\s,{(])
    (?:token|password|passwd|secret|api[_-]?key)
    \s*(?::\s*str\s*)?[=:]\s*
    ["']([^"'\s]{16,})["']
    """
)
_OK_TOKEN_VALUES = {"<你的 token>", "changeme", "xxx", ""}


class Finding:
    __slots__ = ("level", "skill", "message")

    def __init__(self, level: str, skill: str, message: str) -> None:
        self.level = level      # ERROR / WARN / INFO
        self.skill = skill
        self.message = message

    def __str__(self) -> str:
        icon = {"ERROR": "✗", "WARN": "!", "INFO": "·"}.get(self.level, "·")
        return f"  {icon} [{self.level:5}] {self.skill}: {self.message}"


def parse_frontmatter(text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    m = FM_RE.match(text)
    if not m:
        return None, text
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        return {"__error__": str(exc)}, text[m.end():]
    if not isinstance(data, dict):
        return {"__error__": "frontmatter 不是映射（顶层必须是 key: value）"}, text[m.end():]
    return data, text[m.end():]


def scan_secrets(body: str, skill: str, out: List[Finding]) -> None:
    for m in _HEX64.finditer(body):
        out.append(Finding("ERROR", skill,
                           f"疑似明文凭据（64+ 位十六进制）：{m.group(0)[:16]}…"))
    for m in _TOKEN_ASSIGN.finditer(body):
        val = m.group(1)
        if val.strip() in _OK_TOKEN_VALUES or val.startswith("$") or val.startswith("{"):
            continue
        if "os.environ" in body[max(0, m.start() - 120):m.start()]:
            continue
        out.append(Finding("ERROR", skill,
                           f"疑似硬编码凭据赋值：{m.group(0).strip()[:40]}… "))


def check_skill(skill_dir: Path, *, do_compile: bool, verbose: bool,
                out: List[Finding]) -> Optional[Dict[str, Any]]:
    name = skill_dir.name
    md = skill_dir / "SKILL.md"
    if not md.exists():
        out.append(Finding("INFO", name, "无 SKILL.md → 不视为技能（符合预期时忽略）"))
        return None

    text = md.read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    info: Dict[str, Any] = {"dir": skill_dir, "path": md, "keys": [], "scripts": []}

    if fm is None:
        out.append(Finding("ERROR", name, "缺少 frontmatter（文件必须以 `---` 开头）"))
        return info
    if "__error__" in fm:
        out.append(Finding("ERROR", name, f"frontmatter 解析失败：{fm['__error__']}"))
        return info

    info["keys"] = sorted(fm)
    info["fm"] = fm

    # --- name / description ---
    sname = fm.get("name")
    if not sname:
        out.append(Finding("ERROR", name, "缺少必填键 `name`"))
    elif str(sname) != name:
        out.append(Finding("WARN", name,
                           f"`name`={sname!r} 与目录名 {name!r} 不一致（loader 只告警，但索引会对不上）"))

    desc = fm.get("description")
    if not desc:
        out.append(Finding("ERROR", name, "缺少必填键 `description`（LLM 只靠这句话决定是否调用）"))
    else:
        d = str(desc)
        if len(d) > DESC_MAX:
            out.append(Finding("WARN", name,
                               f"description {len(d)} 字符 > {DESC_MAX}，会被截断"))
        if len(d) < 30:
            out.append(Finding("WARN", name,
                               f"description 只有 {len(d)} 字符，太短会导致路由不准"))

    # --- allowed-tools（连字符！）---
    at = fm.get("allowed-tools")
    if at is None:
        if "allowed_tools" in fm:
            out.append(Finding("ERROR", name,
                               "用了 `allowed_tools`（下划线）—— loader 完全不认，改成 `allowed-tools`"))
        else:
            out.append(Finding("WARN", name,
                               "没有 `allowed-tools`，LLM 看不到该技能需要哪些工具"))
    else:
        tools = at if isinstance(at, list) else str(at).split()
        if not tools:
            out.append(Finding("WARN", name, "`allowed-tools` 为空"))
        info["allowed_tools"] = tools

    if "allowed_tools" in fm and at is not None:
        out.append(Finding("WARN", name, "同时存在 `allowed-tools` 与 `allowed_tools`，删掉后者"))

    # --- compatibility ---
    compat = fm.get("compatibility")
    if compat is not None and len(str(compat)) > COMPAT_MAX:
        out.append(Finding("WARN", name, f"`compatibility` 超过 {COMPAT_MAX} 字符"))

    # --- metadata 必须是 dict[str,str] ---
    meta = fm.get("metadata")
    if meta is not None:
        if not isinstance(meta, dict):
            out.append(Finding("ERROR", name, "`metadata` 必须是映射"))
        else:
            bad = [k for k, v in meta.items() if not isinstance(v, str)]
            if bad:
                out.append(Finding("WARN", name, f"`metadata` 值非字符串会被强转：{bad}"))

    # --- 忽略键 ---
    for k in sorted(set(fm) - CONSUMED_KEYS - {"__error__"}):
        out.append(Finding("WARN", name,
                           f"键 `{k}` 不被 loader 消费（写了也不生效，可删）"))

    # --- 正文结构 ---
    if not body.lstrip().startswith("#"):
        out.append(Finding("WARN", name, "正文没有一级标题（建议 `# 技能名` 开头）"))

    # --- scripts 引用是否存在 ---
    # 带路径的引用（如 ../cc-point-catalog/scripts/point_lookup.py）按「相对本技能
    # 目录能否解析」判定，允许跨技能引用；也接受「相对仓库根」的写法（如
    # skills/_shared/cc_docsync.py）；不带路径的引用必须在自己的 scripts/ 下。
    existing = {p.name for p in (skill_dir / "scripts").glob("*.py")} if (skill_dir / "scripts").exists() else set()
    reported = set()
    for m in re.finditer(r"([A-Za-z0-9_\-./]+?\.py)\b", body):
        ref = m.group(1).lstrip("./") if m.group(1).startswith("./") else m.group(1)
        if ref in {"setup.py"} or ref in reported:
            continue
        if "/" in ref:
            if not (skill_dir / ref).resolve().exists() and not (SKILLS_DIR.parent / ref).resolve().exists():
                reported.add(ref)
                out.append(Finding("WARN", name, f"正文引用了 `{ref}`，但该路径不存在"))
            continue
        if ref in existing:
            continue
        reported.add(ref)
        out.append(Finding("WARN", name, f"正文引用了 `{ref}`，但 scripts/ 下不存在"))
    info["scripts"] = sorted(existing)

    # --- 凭据扫描 ---
    scan_secrets(body, name, out)
    for py in sorted((skill_dir / "scripts").glob("*.py")) if (skill_dir / "scripts").exists() else []:
        try:
            scan_secrets(py.read_text(encoding="utf-8", errors="ignore"), name, out)
        except OSError:
            continue

    # --- 语法检查 ---
    if do_compile:
        for py in sorted((skill_dir / "scripts").glob("*.py")) if (skill_dir / "scripts").exists() else []:
            try:
                py_compile.compile(str(py), doraise=True, cfile=str(py) + ".pyc-check")
            except py_compile.PyCompileError as exc:
                out.append(Finding("ERROR", name, f"{py.name} 语法错误：{exc.msg.splitlines()[0]}"))
            finally:
                Path(str(py) + ".pyc-check").unlink(missing_ok=True)

    if verbose:
        out.append(Finding("INFO", name,
                           f"keys={info['keys']} tools={info.get('allowed_tools')} "
                           f"scripts={info['scripts']}"))
    return info


def check_nesting(skills_dir: Path, out: List[Finding]) -> None:
    for md in skills_dir.rglob("SKILL.md"):
        rel = md.relative_to(skills_dir)
        if len(rel.parts) != 2:
            out.append(Finding("ERROR", rel.parts[0],
                               f"嵌套技能不会被加载：{rel}（SKILL.md 必须在 skills/<dir>/ 下）"))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_references(skill_dir: Path, out: List[Finding]) -> Optional[Dict[str, int]]:
    """校验 ``references/sources/`` 副本与本技能自己的 manifest 是否一致。

    与 ``cc_docsync.py --check`` 的分工：那个比的是「manifest vs 真源」，
    这里比的是「副本 vs manifest」。两边都过，才能确定副本 == 真源。
    只检查本地既有文件，不依赖 ``conf/cc_doc_distribution.json``。
    """
    name = skill_dir.name
    sources = skill_dir / "references" / "sources"
    manifest = skill_dir / "references" / "sources.manifest.json"
    if not sources.is_dir() and not manifest.exists():
        return None
    if not manifest.exists():
        out.append(Finding("ERROR", name,
                           "有 references/sources/ 但没有 sources.manifest.json"
                           "（无法校验副本来源，请跑 cc_docsync.py --sync）"))
        return {"files": 0, "bad": 0}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        out.append(Finding("ERROR", name, f"sources.manifest.json 无法解析：{exc}"))
        return {"files": 0, "bad": 0}

    files = data.get("files") or []
    meta = data.get("_meta") or {}
    bad = 0
    if meta.get("count") != len(files):
        out.append(Finding("WARN", name,
                           f"manifest _meta.count={meta.get('count')} 与记录数 "
                           f"{len(files)} 不一致"))
    if meta.get("skill") != name:
        out.append(Finding("WARN", name, f"manifest _meta.skill={meta.get('skill')}"))
    for entry in files:
        dst = sources / str(entry.get("dst", ""))
        if not dst.exists():
            out.append(Finding("ERROR", name, f"manifest 记录了但副本缺失：{entry.get('dst')}"))
            bad += 1
            continue
        if dst.stat().st_size != entry.get("bytes"):
            out.append(Finding("ERROR", name,
                               f"副本字节数与 manifest 不符（疑似手工改过）：{entry.get('dst')}"))
            bad += 1
        elif entry.get("sha256") and _sha256(dst) != entry["sha256"]:
            out.append(Finding("ERROR", name,
                               f"副本 sha256 与 manifest 不符（疑似手工改过）：{entry.get('dst')}"))
            bad += 1
    if files and not (skill_dir / "references" / "_index.md").exists():
        out.append(Finding("WARN", name, "有 sources/ 但缺 references/_index.md 索引"))
    return {"files": len(files), "bad": bad}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="校验技能 frontmatter 是否符合 deepagents SkillsMiddleware 的契约",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("names", nargs="*", help="只检查这些技能目录名（默认全部）")
    ap.add_argument("--skills-dir", default=None, help=f"技能根目录（默认 {SKILLS_DIR}）")
    ap.add_argument("--no-compile", action="store_true", help="跳过 py_compile 语法检查")
    ap.add_argument("--verbose", "-v", action="store_true", help="打印每个技能的解析结果")
    ap.add_argument("--check-references", action="store_true",
                    help="额外校验 references/sources/ 副本与其 manifest 是否一致")
    ap.add_argument("--strict", action="store_true", help="WARN 也视为失败")
    args = ap.parse_args(argv)

    root = Path(args.skills_dir).resolve() if args.skills_dir else SKILLS_DIR
    if not root.exists():
        print(f"技能根目录不存在：{root}", file=sys.stderr)
        return 2

    targets = args.names or sorted(
        p.name for p in root.iterdir()
        if p.is_dir() and p.name not in NON_SKILL_DIRS and not p.name.startswith(".")
    )

    findings: List[Finding] = []
    loaded: List[Dict[str, Any]] = []
    ref_stats: List[Tuple[str, Dict[str, int]]] = []

    print(f"技能根目录：{root}")
    print(f"待检查    ：{len(targets)} 项\n")

    check_nesting(root, findings)

    for n in targets:
        d = root / n
        if not d.is_dir():
            findings.append(Finding("ERROR", n, "目录不存在"))
            continue
        info = check_skill(d, do_compile=not args.no_compile,
                           verbose=args.verbose, out=findings)
        if info and "fm" in info:
            loaded.append(info)
        if args.check_references:
            stats = check_references(d, findings)
            if stats is not None:
                ref_stats.append((n, stats))

    # ---- 报告 ----
    print("已识别的技能：")
    for info in loaded:
        fm = info["fm"]
        print(f"  ✓ {fm.get('name', '?'):26} {str(fm.get('description', ''))[:56]}")
    if not loaded:
        print("  （无）")

    errors = [f for f in findings if f.level == "ERROR"]
    warns = [f for f in findings if f.level == "WARN"]
    infos = [f for f in findings if f.level == "INFO"]

    if warns:
        print("\nWARN：")
        for f in warns:
            print(f)
    if errors:
        print("\nERROR：")
        for f in errors:
            print(f)
    if infos and args.verbose:
        print("\nINFO：")
        for f in infos:
            print(f)

    if args.check_references:
        print("\n副本与 manifest：")
        for n, st in ref_stats:
            flag = "✓" if st["bad"] == 0 else "✗"
            print(f"  {flag} {n:26} {st['files']:3d} 份副本 | 不一致 {st['bad']}")
        total = sum(st["files"] for _, st in ref_stats)
        print(f"  合计 {len(ref_stats)} 个技能 / {total} 份副本")

    print()
    print(f"合计：技能 {len(loaded)} 个 | ERROR {len(errors)} | WARN {len(warns)}")
    if errors:
        print("总判定：未通过 ✗")
        return 1
    if warns and args.strict:
        print("总判定：未通过（--strict，WARN 计为失败）✗")
        return 1
    print("总判定：通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
