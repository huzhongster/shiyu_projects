# -*- coding: utf-8 -*-
"""把页面文档里遗留的 420px 弹窗宽度统一为 480px。

只改「弹窗/确认宽度」，不动以下这些非弹窗语义的 420：
  - 高 420px        （内容区高度）
  - 约 420px        （区块估算高度）
  - 1,420px / 1420px（表格总宽）
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = os.path.join(ROOT, "pages")

# 需要保护的片段：替换成占位符后跑完还原
PROTECT = [
    ("1,420px", "\u0001TBL_COMMA\u0001"),
    ("1420px", "\u0001TBL\u0001"),
    ("高 420px", "\u0001H420\u0001"),
    ("约 420px", "\u0001A420\u0001"),
    ("内容区 420px", "\u0001C420\u0001"),
    ("（高 420px)", "\u0001H420P\u0001"),
]


def fix_text(t):
    for src, ph in PROTECT:
        t = t.replace(src, ph)
    replacements = [
        ("420px", "480px"),
        ("--r-2", "--r-sm"),
        ("5 行骨架", "8 行骨架"),
        ("骨架 5 行", "骨架 8 行"),
        ("首屏骨架 5 行", "首屏骨架 8 行"),
        ("5 行 × 52px 骨架", "8 行 × 52px 骨架"),
        ("5 行 × 64px 骨架", "8 行 × 64px 骨架"),
        ("5 行 × 44px 骨架", "8 行 × 44px 骨架"),
        ("预览区 5 行、结果表 3 行", "预览区 8 行、结果表 3 行"),
    ]
    hits = 0
    for src, dst in replacements:
        hits += t.count(src)
        t = t.replace(src, dst)
    for src, ph in PROTECT:
        t = t.replace(ph, src)
    return t, hits


def main():
    total_files = 0
    total_hits = 0
    for dirpath, _dirnames, filenames in os.walk(PAGES):
        for fn in sorted(filenames):
            if not fn.endswith(".md"):
                continue
            p = os.path.join(dirpath, fn)
            with io.open(p, "r", encoding="utf-8", errors="ignore") as f:
                old = f.read()
            new, hits = fix_text(old)
            if hits and new != old:
                with io.open(p, "w", encoding="utf-8", newline="\n") as f:
                    f.write(new)
                rel = os.path.relpath(p, ROOT).replace("\\", "/")
                print("%-56s %d" % (rel, hits))
                total_files += 1
                total_hits += hits
    print("\n共修正 %d 个文件，%d 处遗留口径" % (total_files, total_hits))


if __name__ == "__main__":
    main()
