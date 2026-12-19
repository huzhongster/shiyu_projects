#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
将 gen_evidence.py / export_git.py / render_tree_png.py 的产出注入证据汇编模板，
输出签章版 Markdown。

用法（依次执行）:
    python3 scripts/patent_evidence/gen_evidence.py
    python3 scripts/patent_evidence/export_git.py --repo <git仓库>
    python3 scripts/patent_evidence/render_tree_png.py
    python3 scripts/patent_evidence/build_evidence_md.py

输出:
    仓库根目录 / 专利证据材料_源程序与研发过程_<YYYYMMDD>.md
"""

import csv
import glob
import json
import os
import re
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
GITOUT = os.path.join(OUT, "git")
IMG = os.path.join(OUT, "img")
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# 文档中的图片使用相对仓库根目录的路径
IMG_REL = "scripts/patent_evidence/out/img"

GIT_REPO_CANDIDATES = ["/root/projects/git_shiyu_project/shiyu_project"]


def human_bytes(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024.0


def md_escape(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def read_text(p, default=""):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return default


def find_git_repo():
    for cand in GIT_REPO_CANDIDATES:
        if os.path.isdir(os.path.join(cand, ".git")):
            return cand
    return ""


# ---------------------------------------------------------------- 图片
def collect_images():
    def paged(pattern):
        fs = glob.glob(os.path.join(IMG, pattern))
        def key(p):
            m = re.search(r"第(\d+)页", p)
            return int(m.group(1)) if m else 0
        return sorted(fs, key=key)

    ov = os.path.join(IMG, "01_目录结构_总览.png")
    return {
        "overview": [ov] if os.path.exists(ov) else [],
        "d2": paged("02_目录结构_二级*.png"),
        "full": paged("03_目录结构_完整*.png"),
    }


def img_block(paths, caption_prefix):
    if not paths:
        return "*(截图未生成，请先运行 render_tree_png.py)*"
    out = []
    for i, p in enumerate(paths, 1):
        rel = f"{IMG_REL}/{os.path.basename(p)}"
        out.append(f"![{caption_prefix}{i}]({rel})\n\n*{caption_prefix} {i}／{len(paths)}*")
    return "\n\n".join(out)


# ---------------------------------------------------------------- git
def load_git_info():
    info = {"repo": "", "remote": "", "branch": "", "commits": 0,
            "tracked": 0, "bundle_sha": "", "hash_list": "",
            "first": "", "last": "", "author": ""}
    txt = read_text(os.path.join(GITOUT, "git_repo_info.txt"))
    m = re.search(r"### 仓库路径\n(.+?)\n", txt)
    if m:
        info["repo"] = m.group(1).strip()
    m = re.search(r"### 远程地址\n(.+?)\n\n", txt, re.S)
    if m:
        u = re.search(r"https?://\S+", m.group(1))
        if u:
            info["remote"] = u.group(0)
    m = re.search(r"### 当前分支\n(.+?)\n", txt)
    if m:
        info["branch"] = m.group(1).strip()
    m = re.search(r"### 提交总数 \(全部引用\)\n(\d+)", txt)
    if m:
        info["commits"] = int(m.group(1))

    simple = [l for l in read_text(os.path.join(GITOUT, "git_commits_simple.txt")).splitlines() if l.strip()]
    if simple:
        f0 = simple[-1].split("|")
        l0 = simple[0].split("|")
        info["first"] = f"{f0[1]}　作者 {f0[2]}　`{f0[0]}`　{f0[4]}"
        info["last"] = f"{l0[1]}　作者 {l0[2]}　`{l0[0]}`　{l0[4]}"
        info["author"] = f0[2]
        info["hash_list"] = "、".join(f"`{l.split('|')[0]}`" for l in simple)

    lstree = [l for l in read_text(os.path.join(GITOUT, "git_ls_tree_HEAD.txt")).splitlines() if l.strip()]
    info["tracked"] = len(lstree)

    for line in read_text(os.path.join(GITOUT, "SHA256SUMS.txt")).splitlines():
        if line.strip().endswith("shiyu_project_full.bundle"):
            info["bundle_sha"] = line.split()[0]
    return info


def git_info_table(info):
    rows = [
        ("版本库位置", f"`{info['repo']}`"),
        ("远程仓库", f"`{info['remote']}`"),
        ("当前分支", f"`{info['branch']}`（与 origin 同步）"),
        ("提交总数（全部引用）", f"**{info['commits']}** 次"),
        ("提交作者", info["author"]),
        ("首次提交", info["first"]),
        ("最近提交", info["last"]),
        ("受控文件数（HEAD 树）", f"{info['tracked']} 个"),
        ("标签（tag）", "无"),
        ("整库归档 bundle 的 SHA-256", f"`{info['bundle_sha']}`"),
        ("导出工具", "`scripts/patent_evidence/export_git.py`（原始 git 命令导出，无人工编辑）"),
    ]
    out = ["| 项目 | 内容 |", "|---|---|"]
    out += [f"| {k} | {md_escape(v)} |" for k, v in rows]
    return "\n".join(out)


def git_commit_table(repo):
    lines = [l for l in read_text(os.path.join(GITOUT, "git_commits_simple.txt")).splitlines() if l.strip()]
    if not lines:
        return "*(未找到 git 导出，请先运行 export_git.py)*"
    out = ["| # | 提交哈希（完整） | 提交时间 | 作者 | 提交说明 | 变更文件数 | 树对象 SHA-1 |",
           "|---|---|---|---|---|---|---|"]
    for i, ln in enumerate(lines, 1):
        h, d, an, _ae, subj = (ln.split("|") + [""] * 5)[:5]
        n, tree = "-", "-"
        if repo and os.path.isdir(os.path.join(repo, ".git")):
            p = subprocess.run(["git", "-c", "core.quotepath=false", "show",
                                "--numstat", "--format=%T", h],
                               cwd=repo, capture_output=True, text=True, errors="replace")
            body = p.stdout.splitlines()
            if body:
                tree = body[0].strip()
                n = str(len([x for x in body[1:] if x.strip()]))
        out.append(f"| {i} | `{h}` | {d} | {an} | {md_escape(subj)} | {n} | `{tree}` |")
    return "\n".join(out)


def git_file_table():
    desc = {
        "git_log.txt": "完整提交记录（提交哈希、作者、时间、树对象、说明、正文）",
        "git_log_stat.txt": "提交记录 + 每次提交的文件级变更统计",
        "git_shortlog.txt": "按作者统计提交次数",
        "git_commits_simple.txt": "提交清单（哈希｜时间｜作者｜邮箱｜说明）",
        "git_commit_files.txt": "每次提交涉及的文件清单（可追溯某文件何时入库）",
        "git_ls_tree_HEAD.txt": "HEAD 树对象完整清单（逐文件对象 SHA-1、字节数）",
        "git_repo_info.txt": "仓库路径、远程地址、分支、标签、工作区状态",
        "shiyu_project_full.bundle": "**整库归档**（含全部提交对象与历史，可离线还原验证）",
        "SHA256SUMS.txt": "上述文件的 SHA-256 校验清单",
    }
    out = ["| 导出文件 | 内容 | SHA-256 |", "|---|---|---|"]
    for line in read_text(os.path.join(GITOUT, "SHA256SUMS.txt")).splitlines():
        if not line.strip():
            continue
        parts = line.split()
        sha, fn = parts[0], parts[-1]
        out.append(f"| `{fn}` | {desc.get(fn, '')} | `{sha}` |")
    return "\n".join(out)


# ---------------------------------------------------------------- 比对
def compare_git_work(repo):
    res = {"same": 0, "git_only": 0, "work_only": 0, "pct": "0.0"}
    manifest = os.path.join(OUT, "file_manifest.csv")
    if not manifest or not os.path.exists(manifest):
        return res
    rows = list(csv.DictReader(open(manifest, encoding="utf-8-sig")))
    work = set(r["relative_path"] for r in rows)
    res["work_only"] = len(work)
    if not repo or not os.path.isdir(os.path.join(repo, ".git")):
        return res
    p = subprocess.run(["git", "-c", "core.quotepath=false", "ls-files", "deepagent_plc"],
                       cwd=repo, capture_output=True, text=True, errors="replace")
    git_files = set(x[len("deepagent_plc/"):] for x in p.stdout.splitlines()
                    if x.startswith("deepagent_plc/"))
    same = 0
    for rp in sorted(git_files & work):
        wp = os.path.join(repo, "deepagent_plc", rp)
        if not os.path.exists(wp):
            continue
        cur = open(wp, "rb").read()
        head = subprocess.run(["git", "show", f"HEAD:deepagent_plc/{rp}"],
                              cwd=repo, capture_output=True).stdout
        if cur == head:
            same += 1
    res["same"] = same
    res["git_only"] = len(git_files - work)
    res["work_only"] = len(work - git_files)
    res["pct"] = f"{100.0 * res['work_only'] / max(len(work), 1):.1f}"
    return res


def main():
    summary = json.load(open(os.path.join(OUT, "evidence_summary.json"), encoding="utf-8"))
    tree = read_text(os.path.join(OUT, "tree_depth2.txt")).rstrip()
    rows = list(csv.DictReader(open(os.path.join(OUT, "folder_hashes.csv"), encoding="utf-8-sig")))
    tpl = read_text(os.path.join(HERE, "template_evidence.md"))

    repo = find_git_repo()
    info = load_git_info()
    cmp = compare_git_work(repo)
    imgs = collect_images()

    table_lines = ["| # | 文件夹 | 层级 | 直属文件 | 含子目录文件 | 含子目录体积 | 文件夹哈希（SHA-256） |",
                   "|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        table_lines.append(
            f"| {i} | `{md_escape(r['path'])}` | {r['level']} | {r['files_direct']} | "
            f"{r['files_total']} | {human_bytes(r['bytes_total'])} | `{r['folder_hash']}` |")
    table = "\n".join(table_lines)

    gen_at = summary["generated_at_utc"].replace("T", " ")[:19]
    n_total_imgs = len(imgs["overview"]) + len(imgs["d2"]) + len(imgs["full"])

    repl = {
        "{{GEN_TIME}}": gen_at,
        "{{FILE_COUNT}}": str(summary["file_count"]),
        "{{TOTAL_BYTES}}": str(summary["total_bytes"]),
        "{{ROOT_HASH}}": summary["root_hash"],
        "{{FOLDER_COUNT}}": str(summary["folder_count"]),
        "{{ROOT_PATH}}": summary["root"],
        "{{TREE_D2}}": tree,
        "{{FOLDER_TABLE}}": table,
        # 图片
        "{{IMG_OVERVIEW}}": (f"{IMG_REL}/{os.path.basename(imgs['overview'][0])}"
                             if imgs["overview"] else ""),
        "{{IMG_D2_BLOCK}}": img_block(imgs["d2"], "图 2-"),
        "{{IMG_FULL_BLOCK}}": img_block(imgs["full"], "图 3-"),
        "{{IMG_D2_PAGES}}": str(len(imgs["d2"])),
        "{{IMG_FULL_PAGES}}": str(len(imgs["full"])),
        "{{IMG_TOTAL}}": str(n_total_imgs),
        # git
        "{{GIT_REPO}}": info['repo'] or repo,
        "{{GIT_COMMITS}}": str(info["commits"]),
        "{{GIT_TRACKED}}": str(info["tracked"]),
        "{{GIT_HASH_LIST}}": info["hash_list"],
        "{{GIT_INFO_TABLE}}": git_info_table(info),
        "{{GIT_COMMIT_TABLE}}": git_commit_table(repo),
        "{{GIT_FILE_TABLE}}": git_file_table(),
        "{{GIT_LOG_EXCERPT}}": read_text(os.path.join(GITOUT, "git_log.txt")).rstrip()[:3000],
        # 比对
        "{{CMP_SAME}}": str(cmp["same"]),
        "{{CMP_GIT_ONLY}}": str(cmp["git_only"]),
        "{{CMP_WORK_ONLY}}": str(cmp["work_only"]),
        "{{CMP_WORK_ONLY_PCT}}": cmp["pct"],
    }
    doc = tpl
    for k, v in repl.items():
        doc = doc.replace(k, v)

    left = re.findall(r"\{\{[A-Z0-9_]+\}\}", doc)
    if left:
        print(f"[warn] 仍存在未替换占位符: {sorted(set(left))}")

    date_tag = summary["generated_at_utc"][:10].replace("-", "")
    out_path = os.path.join(ROOT, f"专利证据材料_源程序与研发过程_{date_tag}.md")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"[ok] 已输出: {out_path}")
    print(f"     根哈希   : {summary['root_hash']}")
    print(f"     文件/目录: {summary['file_count']} / {summary['folder_count']}")
    print(f"     截图     : {n_total_imgs} 张（总览 {len(imgs['overview'])}，二级 {len(imgs['d2'])}，完整 {len(imgs['full'])}）")
    if info["commits"]:
        print(f"     git      : {info['commits']} 次提交 / {info['tracked']} 个受控文件 / bundle {info['bundle_sha'][:16]}…")
    else:
        print("[注意] 未找到 git 导出，第 3 节为空模板。请先运行 export_git.py")
    print(f"     比对     : 一致 {cmp['same']}，仅库有 {cmp['git_only']}，仅快照有 {cmp['work_only']}（{cmp['pct']}%）")


if __name__ == "__main__":
    main()
