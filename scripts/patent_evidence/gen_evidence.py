#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
专利证据材料生成工具 —— 源程序目录结构 + 每个文件夹哈希值 + 文件清单 + git 日志导出

用法:
    python3 scripts/patent_evidence/gen_evidence.py            # 生成全部证据到 out 目录
    python3 scripts/patent_evidence/gen_evidence.py --out DIR   # 指定输出目录

输出 (默认 scripts/patent_evidence/out/):
    tree.txt                 目录结构树
    folder_hashes.md         每个文件夹哈希值(markdown 表格)
    folder_hashes.csv        同上 csv
    file_manifest.csv        逐文件 SHA-256 清单
    evidence_summary.json    运行摘要(算法/数量/根哈希)
    git_log.txt              git 提交记录(若为 git 仓库)
    git_log_stat.txt          git 提交记录 + 每次提交的文件变更统计

哈希算法说明:
    file_hash   = SHA-256(文件字节流)
    folder_hash = SHA-256( 对文件夹内(含子目录)所有文件按相对路径升序排列后,
                          依次拼接 "相对路径\\0文件SHA-256\\n" 的文本 )
    该算法具有确定性: 与遍历顺序、机器、时区无关; 任一文件内容变化即导致
    该文件夹及其所有上级文件夹哈希值变化。
"""

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

# ---------------------------------------------------------------- 配置

# 不参与证据计算的目录(运行时数据、第三方模型、构建产物、虚拟环境、离线镜像包)
EXCLUDE_DIRS = {
    ".git", ".idea", ".vscode", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", "dist", "build", ".cache",
    "log",            # 运行时日志
    "data",           # 运行时数据
    "temp1_dir",      # 临时目录
    "temp2_dir",      # 临时目录
    "large_tool_results",
    "deepagent-plc-offline",  # 离线部署 docker 镜像 tar 包
    "static",         # 第三方模型/向量库(体积大, 非自研源码)
}

# 不参与证据计算的文件后缀(二进制依赖、压缩包、办公文档、模型/词表)
EXCLUDE_EXTS = {
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".whl", ".egg-info",
    ".tar", ".gz", ".zip", ".7z", ".rar", ".tgz",
    ".xlsx", ".xls", ".pdf", ".doc", ".docx", ".pptx",
    ".db", ".sqlite", ".sqlite3", ".bin", ".onnx", ".pt", ".pth", ".h5",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".mp4", ".woff", ".woff2", ".ttf",
}

MEANINGFUL = {".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".java", ".go", ".rs",
              ".c", ".h", ".cpp", ".hpp", ".cs", ".sql", ".sh", ".bat", ".ps1",
              ".html", ".css", ".scss", ".json", ".yaml", ".yml", ".toml", ".ini",
              ".cfg", ".conf", ".md", ".txt", ".xml", ".proto", ".prompt", ".j2"}

# 证据产出自引用排除: 证据输出目录与汇编文档本身不属于"源程序"，
# 若不排除, 每次生成文档都会改变根哈希, 导致无法复算。
EXCLUDE_RELPATHS = {"scripts/patent_evidence/out"}
EXCLUDE_NAME_PATTERNS = [r"^专利证据材料_.*\.md$"]

_PATTERNS = [re.compile(p) for p in EXCLUDE_NAME_PATTERNS]


def _is_evidence_artifact(rel_path):
    if rel_path in EXCLUDE_RELPATHS:
        return True
    if any(rel_path.startswith(p + "/") for p in EXCLUDE_RELPATHS):
        return True
    return any(p.search(rel_path.rsplit("/", 1)[-1]) for p in _PATTERNS)



def sha256_file(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def is_excluded_file(name):
    ext = os.path.splitext(name)[1].lower()
    return ext in EXCLUDE_EXTS


def walk(root):
    """返回 [(相对路径, 绝对路径, 字节数)]，已按排除规则过滤，按相对路径升序。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for fn in sorted(filenames):
            if is_excluded_file(fn):
                continue
            ap = os.path.join(dirpath, fn)
            if os.path.islink(ap):
                continue
            rp = os.path.relpath(ap, root).replace(os.sep, "/")
            if _is_evidence_artifact(rp):
                continue
            try:
                size = os.path.getsize(ap)
            except OSError:
                continue
            out.append((rp, ap, size))
    out.sort(key=lambda x: x[0])
    return out


def folder_aggregate(files, folder_rel):
    """计算某个文件夹(含子目录)的聚合哈希。"""
    prefix = "" if folder_rel in (".", "") else folder_rel.rstrip("/") + "/"
    h = hashlib.sha256()
    n = 0
    total = 0
    for rp, fh, size in files:
        if prefix and not rp.startswith(prefix):
            continue
        # 目录哈希中保留仓库相对路径，保证不同目录不会因相对路径重命名而哈希不变
        h.update(rp.encode("utf-8"))
        h.update(b"\0")
        h.update(fh.encode("ascii"))
        h.update(b"\n")
        n += 1
        total += size
    return (h.hexdigest() if n else ""), n, total


def build_tree(root, files, max_depth=None):
    """基于文件清单重建目录树 (标准 tree 风格)。"""
    children = {}
    for rp, _, _ in files:
        parts = rp.split("/")
        parent = ""
        for i, part in enumerate(parts[:-1]):
            cur = "/".join(parts[: i + 1])
            children.setdefault(parent, set()).add(cur)
            parent = cur
        children.setdefault(parent, set())
    file_names = {}
    for rp, _, size in files:
        d, name = (rp.rsplit("/", 1) if "/" in rp else ("", rp))
        file_names.setdefault(d, []).append((name, size))

    lines = ["."]

    def render(d, prefix, depth):
        subdirs = sorted(children.get(d, ()))
        entries = [("dir", s, s.rsplit("/", 1)[-1]) for s in subdirs]
        entries += [("file", None, n, sz) for n, sz in sorted(file_names.get(d, []))]
        for i, e in enumerate(entries):
            last = i == len(entries) - 1
            branch = "└── " if last else "├── "
            if e[0] == "dir":
                s = e[1]
                if max_depth is not None and depth >= max_depth:
                    lines.append(f"{prefix}{branch}{e[2]}/")
                    continue
                lines.append(f"{prefix}{branch}{e[2]}/")
                render(s, prefix + ("    " if last else "│   "), depth + 1)
            else:
                lines.append(f"{prefix}{branch}{e[2]}  ({e[3]} B)")

    render("", "", 1)
    return "\n".join(lines)


def export_git(root, outdir):
    def run(args):
        return subprocess.run(args, cwd=root, capture_output=True, text=True)

    p = run(["git", "rev-parse", "--is-inside-work-tree"])
    if p.returncode != 0:
        return None

    fmt = ("commit %H%nAuthor: %an <%ae>%nDate:   %ad%n"
           "Subject: %s%n%n%b%n----------------------------------------")
    log = run(["git", "--no-pager", "log", f"--pretty=format:{fmt}", "--date=iso"]).stdout
    with open(os.path.join(outdir, "git_log.txt"), "w", encoding="utf-8") as f:
        f.write(log)

    fstat = run(["git", "--no-pager", "log", "--stat", "--date=iso",
                 "--pretty=format:%n=== %H | %ad | %an | %s"]).stdout
    with open(os.path.join(outdir, "git_log_stat.txt"), "w", encoding="utf-8") as f:
        f.write(fstat)

    head = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    count = run(["git", "rev-list", "--count", "HEAD"]).stdout.strip()
    first = run(["git", "log", "--reverse", "--format=%ad %an %s", "--date=iso"]).stdout.strip().splitlines()
    last = run(["git", "log", "-1", "--format=%ad %an %s", "--date=iso"]).stdout.strip()
    return {"head": head, "commits": int(count or 0),
            "first_commit": first[0] if first else "", "last_commit": last}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    root = a.root
    outdir = a.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
    os.makedirs(outdir, exist_ok=True)

    print(f"[1/5] 扫描源码: {root}")
    raw = walk(root)
    print(f"      命中 {len(raw)} 个文件, 计算 SHA-256 ...")

    files = []
    for i, (rp, ap, size) in enumerate(raw, 1):
        files.append((rp, sha256_file(ap), size))
        if i % 200 == 0:
            print(f"      {i}/{len(raw)}")

    # 根哈希
    root_hash, n, total = folder_aggregate(files, ".")

    # 逐文件夹哈希 (文件夹自身 + 递归)
    print("[2/5] 计算每个文件夹哈希 ...")
    dirs = {""}
    for rp, _, _ in files:
        parts = rp.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    dirs = sorted(dirs, key=lambda d: (d.count("/") if d else -1, d))

    rows = []
    for d in dirs:
        h_tree, n_tree, b_tree = folder_aggregate(files, d or ".")
        own = [(rp, fh, sz) for rp, fh, sz in files
               if (rp.rsplit("/", 1)[0] if "/" in rp else "") == d]
        h_own = hashlib.sha256()
        for rp, fh, _ in own:
            h_own.update(rp.encode()); h_own.update(b"\0")
            h_own.update(fh.encode()); h_own.update(b"\n")
        rows.append({
            "path": (d or ".") + "/" if d else "./",
            "level": (d.count("/") + 1) if d else 0,
            "files_direct": len(own),
            "files_total": n_tree,
            "bytes_total": b_tree,
            "folder_hash": h_tree,
            "direct_hash": h_own.hexdigest() if own else "",
        })

    # 输出
    with open(os.path.join(outdir, "tree.txt"), "w", encoding="utf-8") as f:
        f.write(build_tree(root, files))
    with open(os.path.join(outdir, "tree_depth2.txt"), "w", encoding="utf-8") as f:
        f.write(build_tree(root, files, max_depth=2))

    with open(os.path.join(outdir, "folder_hashes.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["path", "level", "files_direct", "files_total",
                                          "bytes_total", "folder_hash", "direct_hash"])
        w.writeheader(); w.writerows(rows)

    with open(os.path.join(outdir, "folder_hashes.md"), "w", encoding="utf-8") as f:
        f.write("| # | 文件夹 | 层级 | 直属文件 | 含子目录文件 | 含子目录字节数 | 文件夹哈希 (SHA-256) |\n")
        f.write("|---|---|---|---|---|---|---|\n")
        for i, r in enumerate(rows, 1):
            f.write(f"| {i} | `{r['path']}` | {r['level']} | {r['files_direct']} | "
                    f"{r['files_total']} | {r['bytes_total']} | `{r['folder_hash']}` |\n")

    with open(os.path.join(outdir, "file_manifest.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["#", "relative_path", "bytes", "sha256"])
        for i, (rp, fh, size) in enumerate(files, 1):
            w.writerow([i, rp, size, fh])

    print("[3/5] 导出 git 记录 ...")
    git_info = export_git(root, outdir)

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "root": root,
        "hash_algorithm": "SHA-256",
        "folder_hash_rule": "SHA256( concat( rel_path + '\\0' + file_sha256 + '\\n' for files sorted by rel_path ) )",
        "excluded_dirs": sorted(EXCLUDE_DIRS),
        "excluded_exts": sorted(EXCLUDE_EXTS),
        "excluded_relpaths": sorted(EXCLUDE_RELPATHS),
        "excluded_name_patterns": EXCLUDE_NAME_PATTERNS,
        "file_count": len(files),
        "total_bytes": total,
        "root_hash": root_hash,
        "folder_count": len(rows),
        "git": git_info,
    }
    with open(os.path.join(outdir, "evidence_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("[4/5] 完成")
    print(f"      文件数 = {len(files)}")
    print(f"      根哈希 = {root_hash}")
    print(f"      输出目录 = {outdir}")
    if not git_info:
        print("[5/5] 未检测到 git 仓库: 请先初始化/关联仓库后再导出提交记录")
        print("      提示: git init && git add -A && git commit -m 'initial'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
