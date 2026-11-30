#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ``md_docs/md`` 的原始工艺文档分发到各技能的 ``references/sources/``。

为什么需要这个模块
------------------
新增的 38 份工艺文档（控制计划 / PFMEA / 工艺卡 / 维修工单 / 供应商报告）是
**证据层**：技能回答"这个公差是多少""停了多久"时要能回到原文。但同一条纪律还有
另一半——**真源只能有一份**。如果每个技能各存一份独立拷来的文档，半年后没人说得清
哪份是最新的；如果有人顺手改了某个技能里的副本，报告就会引用一个不存在的版本。

因此：

* 真源固定为 ``md_docs/md/``（只读，任何工具都不写它）；
* 技能下的 ``references/sources/`` 是**镜像**，随 ``--sync`` 覆盖；
* 每个技能带一份 ``references/sources.manifest.json``（sha256 + 字节数 + 行数）；
* ``--check`` 能同时发现三种漂移：源文件变了（STALE）、副本被手改（LOCAL_EDIT）、
  副本多出来了（UNTRACKED）。

``--sync`` 还会生成 ``references/_index.md``——带章节行号的目录。原因是原文最长
7,048 行（设备维修记录），整篇读进上下文既贵又无必要；索引让模型先定位再读区间。

用法::

    python3 skills/_shared/cc_docsync.py --check --all
    python3 skills/_shared/cc_docsync.py --sync --skill cc-spc
    python3 skills/_shared/cc_docsync.py --sync --all
    python3 skills/_shared/cc_docsync.py --list --fmt table

退出码：0 正常 / 1 ``--check`` 发现漂移 / 2 配置或用法错误。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from cc_cli import add_format_args, emit, note, warn
from cc_paths import paths

#: 分发配置文件名（位于 ``conf/``）
DIST_FILENAME = "cc_doc_distribution.json"

#: 副本目录（位于技能目录下）
SOURCES_DIRNAME = "sources"

#: 清单文件名（位于 ``references/``）
MANIFEST_NAME = "sources.manifest.json"

#: 自动生成的索引文件名（位于 ``references/``）
INDEX_NAME = "_index.md"

#: 索引里每份文档最多列几个章节标题
MAX_HEADINGS = 14

#: 章节标题截断长度
HEADING_WIDTH = 46


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def load_distribution(root: Optional[Any] = None) -> Dict[str, Any]:
    """读取 ``conf/cc_doc_distribution.json``。"""
    p = paths(root).doc_distribution
    if not p.exists():
        raise FileNotFoundError(f"缺少分发配置：{p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data.get("targets"), dict):
        raise ValueError(f"{p} 缺少 targets 段")
    return data


def source_root(dist: Dict[str, Any], root: Optional[Any] = None) -> Path:
    rel = str(dist.get("_meta", {}).get("sourceRoot") or "md_docs/md")
    return paths(root).root / rel


def _excluded(dist: Dict[str, Any]) -> Tuple[str, ...]:
    return tuple(dist.get("_meta", {}).get("exclude") or ())


def target_names(dist: Dict[str, Any]) -> List[str]:
    return sorted(dist["targets"].keys())


def target_files(dist: Dict[str, Any], skill: str) -> List[str]:
    """展开某个技能应得的文件清单（相对 ``sourceRoot`` 的 posix 路径）。"""
    if skill not in dist["targets"]:
        raise KeyError(f"分发配置中没有技能 {skill}")
    src_root = source_root(dist)
    excluded = _excluded(dist)
    out: List[str] = []
    seen: set = set()

    def _add(rel: str) -> None:
        if rel not in seen:
            seen.add(rel)
            out.append(rel)

    for spec in dist["targets"][skill].get("files") or []:
        spec = str(spec).strip()
        if not spec:
            continue
        if spec == "*":
            picked = sorted(src_root.rglob("*.md"),
                            key=lambda p: (len(p.relative_to(src_root).parts),
                                           p.relative_to(src_root).as_posix()))
            for p in picked:
                rel_parts = p.relative_to(src_root).parts
                if any(part in excluded for part in rel_parts):
                    continue
                _add(p.relative_to(src_root).as_posix())
        elif spec.endswith("/"):
            base = src_root / spec
            if not base.is_dir():
                raise FileNotFoundError(f"{skill}: 目录不存在 {base}")
            for p in sorted(base.rglob("*.md")):
                rel_parts = p.relative_to(src_root).parts
                if any(part in excluded for part in rel_parts):
                    continue
                _add(p.relative_to(src_root).as_posix())
        else:
            if not (src_root / spec).is_file():
                raise FileNotFoundError(f"{skill}: 文件不存在 {src_root / spec}")
            _add(spec)
    return out


def skill_dir(skill: str, root: Optional[Any] = None) -> Path:
    return paths(root).skills / skill


def manifest_path(skill: str, root: Optional[Any] = None) -> Path:
    return skill_dir(skill, root) / "references" / MANIFEST_NAME


def index_path(skill: str, root: Optional[Any] = None) -> Path:
    return skill_dir(skill, root) / "references" / INDEX_NAME


# ---------------------------------------------------------------------------
# 文件指纹
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def count_lines(path: Path) -> int:
    """按 ``\\n`` 计数（与 ``wc -l`` 同口径，末行无换行也算一行）。"""
    total = 0
    last = b""
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            total += chunk.count(b"\n")
            last = chunk
    if last and not last.endswith(b"\n"):
        total += 1
    return total


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# 章节扫描（给 _index.md 用）
# ---------------------------------------------------------------------------
def scan_headings(path: Path, *, max_items: int = MAX_HEADINGS) -> List[Tuple[int, int, str]]:
    """返回 ``[(行号, 级别, 标题)]``，只取 2~3 级标题。

    不取 1 级（就是文档标题）和 4 级以下：DE09 控制计划有 146 个 ``####`` 块，
    全列出来索引就失去"快速定位"的意义了。
    """
    out: List[Tuple[int, int, str]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for no, line in enumerate(fh, 1):
                if not line.startswith("#"):
                    continue
                stripped = line.lstrip("#")
                level = len(line) - len(stripped)
                if level not in (2, 3):
                    continue
                title = stripped.strip()
                if not title:
                    continue
                out.append((no, level, title))
                if len(out) >= max_items:
                    break
    except OSError:
        return []
    return out


def _trim(text: str, width: int = HEADING_WIDTH) -> str:
    text = text.replace("|", "/").strip()
    return text if len(text) <= width else text[: width - 1] + "…"


def count_record_blocks(path: Path) -> int:
    """数 ``####`` 块。

    维修记录 / 控制计划把每一条记录写成一个 ``####``，动辄 130+ 个。全列进索引
    没有意义，但知道“有 131 条”很有用——模型据此改用
    ``grep -n '^#### ' <文件>`` 一次性拿到全部记录的行号表。
    """
    n = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("#### "):
                    n += 1
    except OSError:
        return 0
    return n


# ---------------------------------------------------------------------------
# 索引生成
# ---------------------------------------------------------------------------
def build_index(skill: str, files: List[Dict[str, Any]], *,
                src_root: Path, root: Optional[Any] = None) -> str:
    """生成 ``references/_index.md``。"""
    dist_rel = "conf/cc_doc_distribution.json"
    src_rel = f"{src_root.parent.name}/{src_root.name}"
    lines: List[str] = [
        f"# 参考原文索引 · {skill}",
        "",
        "> **本文件由 `skills/_shared/cc_docsync.py --sync` 自动生成，请勿手工修改。**",
        f"> 真源：`{src_rel}/`（分发规则见 `{dist_rel}`）。",
        "> 本目录 `sources/` 下全部为**只读镜像**，sha256 见 `sources.manifest.json`。",
        "",
        "## 怎么用（重要）",
        "",
        "原文最长 7,048 行。**不要整篇 `read_file`**，按下面三步来：",
        "",
        "1. 在下表找到文件与大致章节；",
        "2. 用 `grep -n \"关键词\" references/sources/<文件>` 定位到行；",
        "3. 用 `read_file` 只读命中的区间（前后各带 20 行上下文）。",
        "",
        "## 文件清单",
        "",
        "| # | 文件 | 行数 | 字节 | 章节（行号） |",
        "|---|---|---|---|---|",
    ]
    for i, f in enumerate(files, 1):
        heads = f.get("headings") or []
        brief = "；".join(f"{_trim(t)}@{no}" for no, _lv, t in heads[:4]) or "—"
        lines.append(
            f"| {i} | `{f['dst']}` | {f['lines']:,} | {f['bytes']:,} | {_trim(brief, 90)} |"
        )

    lines += ["", "## 章节明细", ""]
    for f in files:
        lines += [f"### `{f['dst']}`", ""]
        lines.append(f"- 行数：{f['lines']:,}；字节：{f['bytes']:,}")
        lines.append(f"- 真源：`{src_rel}/{f['dst']}`")
        heads = f.get("headings") or []
        if heads:
            lines.append("")
            lines.append("| 行号 | 级别 | 标题 |")
            lines.append("|---|---|---|")
            for no, level, title in heads:
                lines.append(f"| {no} | H{level} | {_trim(title, 64)} |")
        else:
            lines.append("- 未扫描到 2~3 级标题，用 `grep -n` 定位。")
        records = int(f.get("records") or 0)
        if records > 20:
            lines.append(
                f"- 含 {records:,} 个 `####` 记录块；列全部记录行号："
                f"`grep -n '^#### ' references/sources/{f['dst']}`"
            )
        lines.append("")

    lines += [
        "## 变更",
        "",
        f"- 生成时间：{_now()}",
        "- 源文件更新后重跑：`python3 skills/_shared/cc_docsync.py --sync --all`",
        "- 只校验不写入：`python3 skills/_shared/cc_docsync.py --check --all`",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 同步
# ---------------------------------------------------------------------------
def sync_skill(skill: str, dist: Dict[str, Any], *, root: Optional[Any] = None,
               force: bool = False, dry_run: bool = False,
               write_index: bool = True) -> Dict[str, Any]:
    """把某个技能需要的原文复制到 ``references/sources/`` 并写清单。"""
    src_root = source_root(dist, root)
    rels = target_files(dist, skill)
    sdir = skill_dir(skill, root)
    dst_root = sdir / "references" / SOURCES_DIRNAME
    mpath = manifest_path(skill, root)

    old = _load_manifest(mpath)
    old_by_dst: Dict[str, Dict[str, Any]] = {
        str(e.get("dst")): e for e in (old.get("files") or [])
    }

    entries: List[Dict[str, Any]] = []
    stats = {"copied": 0, "unchanged": 0, "local_edit": 0, "source_missing": 0}
    problems: List[str] = []

    for rel in rels:
        src = src_root / rel
        if not src.is_file():
            stats["source_missing"] += 1
            problems.append(f"源文件不存在：{rel}")
            continue
        src_sha = sha256_file(src)
        dst = dst_root / rel
        prev = old_by_dst.get(rel)

        need_copy = True
        if dst.is_file():
            dst_sha = sha256_file(dst)
            local_edit = bool(prev) and dst_sha != prev.get("sha256")
            if local_edit and not force:
                stats["local_edit"] += 1
                problems.append(f"副本被手改，拒绝覆盖（加 --force 覆盖）：{rel}")
                entries.append({**prev, "note": "local_edit_kept"})
                continue
            if dst_sha == src_sha and not force:
                need_copy = False

        if need_copy and not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            stats["copied"] += 1
        elif need_copy:
            stats["copied"] += 1
        else:
            stats["unchanged"] += 1
        entries.append({
            "src": f"{dist['_meta'].get('sourceRoot', 'md_docs/md')}/{rel}",
            "dst": rel,
            "sha256": src_sha,
            "bytes": src.stat().st_size,
            "lines": count_lines(src),
            "syncedAt": _now(),
        })

    # 索引用的章节信息
    if write_index:
        for e in entries:
            e["headings"] = scan_headings(dst_root / e["dst"])
            e["records"] = count_record_blocks(dst_root / e["dst"])

    manifest = {
        "_meta": {
            "skill": skill,
            "sourceRoot": dist["_meta"].get("sourceRoot", "md_docs/md"),
            "distribution": "conf/cc_doc_distribution.json",
            "generator": "skills/_shared/cc_docsync.py",
            "syncedAt": _now(),
            "count": len(entries),
            "totalBytes": sum(int(e.get("bytes") or 0) for e in entries),
            "totalLines": sum(int(e.get("lines") or 0) for e in entries),
            "why": dist["targets"][skill].get("why", ""),
        },
        "files": [
            {k: v for k, v in e.items() if k not in ("headings", "records")}
            for e in entries
        ],
    }

    if not dry_run:
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if write_index:
            index_path(skill, root).write_text(
                build_index(skill, entries, src_root=src_root, root=root),
                encoding="utf-8",
            )
        note(f"{skill}: {mpath}")

    return {"skill": skill, "stats": stats, "problems": problems,
            "files": len(entries), "manifest": manifest}


def _load_manifest(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def check_skill(skill: str, dist: Dict[str, Any], *,
                root: Optional[Any] = None) -> List[Dict[str, Any]]:
    """校验某个技能的副本与真源、清单三者是否一致。

    返回问题列表，单项结构 ``{code, skill, file, detail}``；空列表表示通过。
    """
    src_root = source_root(dist, root)
    rels = target_files(dist, skill)
    dst_root = skill_dir(skill, root) / "references" / SOURCES_DIRNAME
    mpath = manifest_path(skill, root)
    issues: List[Dict[str, Any]] = []

    def add(code: str, rel: str, detail: str) -> None:
        issues.append({"code": code, "skill": skill, "file": rel, "detail": detail})

    manifest = _load_manifest(mpath)
    if not manifest:
        add("MANIFEST_MISSING", MANIFEST_NAME,
            f"缺少或无法解析 {mpath}（先跑 --sync）")
        return issues

    by_dst: Dict[str, Dict[str, Any]] = {
        str(e.get("dst")): e for e in (manifest.get("files") or [])
    }
    expected = set(rels)

    for rel in rels:
        src = src_root / rel
        dst = dst_root / rel
        entry = by_dst.get(rel)
        if not src.is_file():
            add("SOURCE_MISSING", rel, f"真源缺失：{src}")
            continue
        if entry is None:
            add("NOT_IN_MANIFEST", rel, "文件已分发但清单里没有记录")
        if not dst.is_file():
            add("MISSING", rel, f"副本缺失：{dst}")
            continue
        dst_sha = sha256_file(dst)
        if entry and dst_sha != entry.get("sha256"):
            add("LOCAL_EDIT", rel,
                f"副本 sha256={dst_sha[:12]}… ≠ 清单 {str(entry.get('sha256'))[:12]}…")
        src_sha = sha256_file(src)
        if entry and src_sha != entry.get("sha256"):
            add("STALE", rel, f"源文件已变更，需重跑 --sync（现 {src_sha[:12]}…）")

    for rel in sorted(set(by_dst) - expected):
        add("UNTRACKED", rel, "清单里登记了，但分发配置已不再包含它（可删除）")

    if dst_root.is_dir():
        for p in sorted(dst_root.rglob("*.md")):
            rel = p.relative_to(dst_root).as_posix()
            if rel not in expected:
                add("EXTRA_FILE", rel, "副本目录里有未分发的文件")

    return issues


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _resolve_skills(args: argparse.Namespace, dist: Dict[str, Any]) -> List[str]:
    if args.skill:
        out: List[str] = []
        for name in args.skill:
            if name not in dist["targets"]:
                raise KeyError(f"未知技能：{name}（可选：{', '.join(target_names(dist))}）")
            out.append(name)
        return out
    if args.all:
        return target_names(dist)
    raise ValueError("请指定 --skill <名称>（可重复）或 --all")


def _print_list(dist: Dict[str, Any], fmt: str, out: Optional[str]) -> None:
    rows = []
    for name in target_names(dist):
        files = target_files(dist, name)
        total_lines = 0
        total_bytes = 0
        for rel in files:
            p = source_root(dist) / rel
            if p.is_file():
                total_lines += count_lines(p)
                total_bytes += p.stat().st_size
        rows.append([name, len(files), f"{total_lines:,}",
                     f"{total_bytes / 1024:.0f} KB",
                     dist["targets"][name].get("why", "")])
    emit(rows, ["技能", "文件数", "总行数", "总大小", "为什么需要"], fmt=fmt, out=out,
         title="文档分发矩阵",
         notes=[f"真源：{source_root(dist)}（只读）",
                f"副本：skills/<技能>/references/{SOURCES_DIRNAME}/（只读镜像）"])


def main(argv: Optional[Iterable[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="把 md_docs 的原始工艺文档同步到技能 references/sources/ 并校验")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--sync", action="store_true", help="复制/更新副本并写清单与索引")
    g.add_argument("--check", action="store_true", help="只校验，发现漂移退出码 1")
    g.add_argument("--list", action="store_true", help="打印分发矩阵")

    ap.add_argument("--skill", action="append", metavar="NAME",
                    help="技能名，可重复；或与 --all 二选一")
    ap.add_argument("--all", action="store_true", help="全部目标技能")
    ap.add_argument("--force", action="store_true",
                    help="即使副本被手改也覆盖（默认拒绝并报错）")
    ap.add_argument("--dry-run", action="store_true", help="只报计划，不写文件")
    ap.add_argument("--no-index", action="store_true", help="不生成 references/_index.md")
    ap.add_argument("--strict", action="store_true",
                    help="把 EXTRA_FILE / UNTRACKED 也当作失败")
    add_format_args(ap)
    args = ap.parse_args(list(argv) if argv is not None else None)

    try:
        dist = load_distribution()
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        warn(str(exc))
        return 2

    if args.list:
        _print_list(dist, args.fmt, args.out)
        return 0

    try:
        skills = _resolve_skills(args, dist)
    except (KeyError, ValueError, FileNotFoundError) as exc:
        warn(str(exc))
        return 2

    if args.sync:
        rows = []
        failed = 0
        for name in skills:
            try:
                res = sync_skill(name, dist, force=args.force,
                                 dry_run=args.dry_run,
                                 write_index=not args.no_index)
            except (OSError, KeyError, FileNotFoundError) as exc:
                warn(f"{name}: {exc}")
                failed += 1
                continue
            s = res["stats"]
            failed += len(res["problems"])
            rows.append([name, res["files"], s["copied"], s["unchanged"],
                         s["local_edit"], s["source_missing"]])
            for p in res["problems"]:
                warn(f"{name}: {p}")
        emit(rows, ["技能", "文件", "已复制", "未变", "本地改动", "源缺失"],
             fmt=args.fmt, out=args.out,
             title="文档同步" + ("（dry-run）" if args.dry_run else ""))
        return 1 if failed else 0

    # --check
    rows = []
    hard_codes = {"MANIFEST_MISSING", "MISSING", "STALE", "LOCAL_EDIT",
                  "SOURCE_MISSING", "NOT_IN_MANIFEST"}
    soft_codes = {"UNTRACKED", "EXTRA_FILE"}
    hard = 0
    soft = 0
    for name in skills:
        try:
            issues = check_skill(name, dist)
        except (OSError, KeyError, FileNotFoundError) as exc:
            warn(f"{name}: {exc}")
            hard += 1
            continue
        h = [i for i in issues if i["code"] in hard_codes]
        s = [i for i in issues if i["code"] in soft_codes]
        hard += len(h)
        soft += len(s)
        verdict = "OK" if not issues else ("FAIL" if h else "WARN")
        rows.append([name, len(h), len(s), verdict])
        for i in issues:
            warn(f"[{i['code']}] {i['skill']}/{i['file']}: {i['detail']}")

    emit(rows, ["技能", "错误", "提示", "判定"], fmt=args.fmt, out=args.out,
         title="文档副本一致性校验",
         notes=[f"源文件指纹基线：{PATH_IN_MANIFEST}",
                "STALE=源文件变了；LOCAL_EDIT=副本被手改；EXTRA_FILE=多出未分发文件"])
    if args.strict:
        return 1 if (hard or soft) else 0
    return 1 if hard else 0


#: 仅用于输出提示（避免在 notes 里重复长路径计算）
PATH_IN_MANIFEST = "skills/<技能>/references/sources.manifest.json"


if __name__ == "__main__":
    sys.exit(main())
