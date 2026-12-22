# -*- coding: utf-8 -*-
"""打包：按类别逐个打 zip，再打一个总包，并生成索引清单。"""

import hashlib
import json
import os
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = r"D:\workbuddy_workplace\agent市场创建任务"
SKILLS = os.path.join(ROOT, "skills")
PKG = os.path.join(ROOT, "packages")
ALLZIP = os.path.join(ROOT, "草莓AI-汽车制造全场景Agent技能包_全集.zip")

# 打包时排除的运行时产物
EXCLUDE_DIRS = {"__pycache__", "out"}
EXCLUDE_EXT = {".pyc", ".pyo"}


def zip_dir(src, out, arc_root):
    """把 src 目录打进 out，压缩包内顶层目录名为 arc_root。"""
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for base, dirs, files in os.walk(src):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for fn in sorted(files):
                if os.path.splitext(fn)[1] in EXCLUDE_EXT:
                    continue
                full = os.path.join(base, fn)
                rel = os.path.relpath(full, src)
                z.write(full, os.path.join(arc_root, rel))
                n += 1
    return n


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def build():
    if os.path.exists(PKG):
        shutil.rmtree(PKG)
    os.makedirs(PKG, exist_ok=True)

    cats = sorted(d for d in os.listdir(SKILLS) if os.path.isdir(os.path.join(SKILLS, d)))
    index = []

    # --- 1) 按类别逐个打包 ---
    for cat in cats:
        cdir = os.path.join(SKILLS, cat)
        agents = sorted(d for d in os.listdir(cdir)
                        if os.path.isdir(os.path.join(cdir, d)))
        out = os.path.join(PKG, "%s.zip" % cat)
        n = zip_dir(cdir, out, cat)
        index.append({
            "kind": "category", "name": cat, "zip": os.path.basename(out),
            "agents": agents, "agent_count": len(agents),
            "files": n, "size_kb": round(os.path.getsize(out) / 1024, 1),
            "sha256_16": sha256(out),
        })
        print("  [类别] %-14s %2d 个 skill, %3d 文件, %7.1f KB"
              % (cat, len(agents), n, os.path.getsize(out) / 1024))

    # --- 2) 全集总包（含各类别目录 + 索引）---
    tmp = os.path.join(ROOT, "_pkg_stage")
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    shutil.copytree(SKILLS, tmp)
    for base, dirs, files in os.walk(tmp):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
    with zipfile.ZipFile(ALLZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for base, dirs, files in os.walk(tmp):
            dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
            for fn in sorted(files):
                if os.path.splitext(fn)[1] in EXCLUDE_EXT:
                    continue
                full = os.path.join(base, fn)
                rel = os.path.relpath(full, tmp)
                z.write(full, os.path.join("草莓AI汽车制造Agent技能包", rel))
    shutil.rmtree(tmp)

    # 类别包也复制进 packages/ 之外的索引，便于查看

    # --- 3) 索引清单 ---
    idx = {
        "title": "草莓AI · 汽车制造全场景 Agent 技能包",
        "generated_at": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_agents": sum(x["agent_count"] for x in index),
        "total_categories": len(index),
        "data_sources": ["TDengine（时序库，REST SQL）", "MySQL（关系库）", "CSV（离线文件）"],
        "runtime_deps": "纯标准库；MySQL 通道可选装 PyMySQL（未装则降级 CSV）",
        "categories": index,
        "all_in_one": {
            "zip": os.path.basename(ALLZIP),
            "size_kb": round(os.path.getsize(ALLZIP) / 1024, 1),
            "sha256_16": sha256(ALLZIP),
        },
    }
    ip = os.path.join(PKG, "索引清单.json")
    with open(ip, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)

    # 人类可读索引
    md = ["# 草莓AI · 汽车制造全场景 Agent 技能包", "",
          "- 生成时间：%s" % idx["generated_at"],
          "- Agent 总数：**%d**" % idx["total_agents"],
          "- 类别数：**%d**" % idx["total_categories"],
          "- 数据源：TDengine 时序库 / MySQL 关系库 / CSV 文件",
          "- 运行依赖：纯标准库（MySQL 通道可选装 PyMySQL）", "",
          "## 分类打包清单", "",
          "| 类别 | Agent 数 | 文件数 | 包大小 | 压缩包 |",
          "|---|---|---|---|---|"]
    for x in index:
        md.append("| %s | %d | %d | %.1f KB | `%s` |"
                  % (x["name"], x["agent_count"], x["files"], x["size_kb"], x["zip"]))
    md += ["", "## 各包含哪些 Agent", ""]
    for x in index:
        md.append("### %s（%d 个）" % (x["name"], x["agent_count"]))
        md.append("")
        for a in x["agents"]:
            md.append("- `%s`" % a)
        md.append("")
    md += ["## 全集包", "",
           "`%s`（%.1f KB，SHA256 前 16 位 `%s`）"
           % (idx["all_in_one"]["zip"], idx["all_in_one"]["size_kb"],
              idx["all_in_one"]["sha256_16"]), "",
           "## 使用方法", "",
           "```bash",
           "# 解压某个类别的包",
           "unzip 01-基础平台.zip",
           "# 进入任一 skill 跑通（无需联网、无需第三方依赖）",
           "cd 01-基础平台/line-analysis",
           "python scripts/gen_sample.py",
           "python scripts/run.py --out out/",
           "#",
           "# 接真实数据源（二选一，无需改代码）",
           "#   TDengine：export AGENT_DATASOURCE=tdengine TDENGINE_URL=http://host:6041",
           "#   MySQL   ：export AGENT_DATASOURCE=mysql MYSQL_HOST=host MYSQL_DB=mes",
           "python scripts/run.py --table <表名> --time-col ts --out out/",
           "```"]
    with open(os.path.join(PKG, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")

    print()
    print("总包：%s（%.1f KB）" % (ALLZIP, idx["all_in_one"]["size_kb"]))
    print("索引：%s" % ip)
    return idx


if __name__ == "__main__":
    print("开始打包……")
    build()
