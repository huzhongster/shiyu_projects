#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
git 提交记录导出工具（专利证据用）

从指定的 git 仓库原始导出提交记录、变更统计、作者统计与整库 bundle，
并生成 sha256 校验值。所有输出均为文本/二进制原始导出，非截图、非手工编写。

用法:
    python3 scripts/patent_evidence/export_git.py \
        --repo /root/projects/git_shiyu_project/shiyu_project

输出目录: scripts/patent_evidence/out/git/
"""

import argparse
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "out", "git")


def git(repo, *args, check=False):
    p = subprocess.run(["git", "-c", "core.quotepath=false", *args],
                       cwd=repo, capture_output=True, text=True,
                       errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败: {p.stderr}")
    return p


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="git 仓库根目录")
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    out = a.out
    os.makedirs(out, exist_ok=True)

    if git(repo, "rev-parse", "--is-inside-work-tree").stdout.strip() != "true":
        print(f"[错误] 不是 git 仓库: {repo}")
        return 1

    # 仓库基本信息
    info_lines = []
    for label, args in [
        ("仓库路径", ["rev-parse", "--show-toplevel"]),
        ("远程地址", ["remote", "-v"]),
        ("当前分支", ["rev-parse", "--abbrev-ref", "HEAD"]),
        ("HEAD 提交", ["rev-parse", "HEAD"]),
        ("提交总数 (HEAD)", ["rev-list", "--count", "HEAD"]),
        ("提交总数 (全部引用)", ["rev-list", "--count", "--all"]),
        ("分支列表", ["branch", "-a", "-v"]),
        ("标签列表", ["tag", "-l", "-n99"]),
        ("工作区状态", ["status", "--short"]),
    ]:
        r = git(repo, *args)
        info_lines.append(f"### {label}\n{r.stdout.strip() or '(无)'}\n")
    with open(os.path.join(out, "git_repo_info.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(info_lines))

    # ① 完整提交记录
    fmt = ("commit %H%n"
           "Author: %an <%ae>%n"
           "Date:   %ad%n"
           "Tree:   %T%n"
           "Subject: %s%n%n%b%n----------------------------------------")
    r = git(repo, "--no-pager", "log", "--all", f"--pretty=format:{fmt}", "--date=iso")
    with open(os.path.join(out, "git_log.txt"), "w", encoding="utf-8") as f:
        f.write(r.stdout + "\n")

    # ② 提交记录 + 文件级变更统计
    r = git(repo, "--no-pager", "log", "--all", "--stat", "--date=iso",
            "--pretty=format:%n=== %H | %ad | %an <%ae> | %s",
            "--find-renames")
    with open(os.path.join(out, "git_log_stat.txt"), "w", encoding="utf-8") as f:
        f.write(r.stdout + "\n")

    # ③ 作者统计
    r = git(repo, "--no-pager", "shortlog", "-sne", "--all")
    with open(os.path.join(out, "git_shortlog.txt"), "w", encoding="utf-8") as f:
        f.write(r.stdout)

    # ④ 简化提交清单
    r = git(repo, "--no-pager", "log", "--all", "--date=iso",
            "--pretty=format:%H|%ad|%an|%ae|%s")
    with open(os.path.join(out, "git_commits_simple.txt"), "w", encoding="utf-8") as f:
        f.write(r.stdout + "\n")

    # ⑤ 每次提交的文件清单（可追溯"某文件何时进入版本库"）
    with open(os.path.join(out, "git_commit_files.txt"), "w", encoding="utf-8") as f:
        commits = git(repo, "rev-list", "--all").stdout.split()
        for c in commits:
            meta = git(repo, "log", "-1", "--date=iso",
                       "--pretty=format:%H | %ad | %an | %s", c).stdout
            files = git(repo, "show", "--numstat", "--format=", c).stdout
            f.write(f"\n=== {meta}\n{files}")

    # ⑥ 整库 bundle（最强证明力：可离线校验、含全部对象与历史）
    bundle = os.path.join(out, "shiyu_project_full.bundle")
    r = git(repo, "bundle", "create", bundle, "--all")
    if r.returncode != 0:
        print(f"[警告] bundle 创建失败: {r.stderr.strip()}")

    # ⑦ HEAD 树对象完整清单（可证明代码快照与提交的对应关系）
    r = git(repo, "ls-tree", "-r", "-l", "--full-tree", "HEAD")
    with open(os.path.join(out, "git_ls_tree_HEAD.txt"), "w", encoding="utf-8") as f:
        f.write(r.stdout)

    # 校验值
    lines = []
    for fn in sorted(os.listdir(out)):
        if fn == "SHA256SUMS.txt":
            continue
        p = os.path.join(out, fn)
        if os.path.isfile(p):
            lines.append(f"{sha256_file(p)}  {fn}")
    with open(os.path.join(out, "SHA256SUMS.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(f"[ok] 已导出至: {out}")
    for ln in lines:
        print("     " + ln)
    return 0


if __name__ == "__main__":
    sys.exit(main())
