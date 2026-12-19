#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
项目目录结构截图生成器（专利证据用）

把目录树文本渲染为 PNG 图片（带标题、指纹、页码），便于在 Word/PDF 版证据材料中
作为"目录结构截图"附入。

用法:
    python3 scripts/patent_evidence/render_tree_png.py

输入: scripts/patent_evidence/out/tree.txt, tree_depth2.txt, evidence_summary.json
输出: scripts/patent_evidence/out/img/
        01_目录结构_总览.png        一级目录 + 文件数
        02_目录结构_二级.png        至二级目录
        03_目录结构_完整_第N页.png  完整文件级目录树(自动分页)

依赖: Pillow (pip install pillow)
字体: Noto Sans Mono CJK SC（等宽且含中日韩字形，保证树形连线对齐）
"""

import json
import os
import sys

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("[错误] 需要 Pillow: pip install pillow")
    sys.exit(1)

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
IMG = os.path.join(OUT, "img")

# 字体候选（等宽 + CJK）
FONT_CANDIDATES = [
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 7),   # Noto Sans Mono CJK SC
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 2),   # Noto Sans CJK SC
    ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0),
    ("/System/Library/Fonts/Menlo.ttc", 0),
    ("C:/Windows/Fonts/consola.ttf", 0),
]

BG = (255, 255, 255)
FG = (28, 32, 38)
FG_DIM = (110, 120, 130)
ACCENT = (23, 92, 180)
RULE = (210, 216, 224)
HEAD_BG = (245, 247, 250)


def load_font(size):
    for path, idx in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size, index=idx), os.path.basename(path)
            except Exception:
                continue
    print("[错误] 未找到可用等宽字体")
    sys.exit(1)


def measure(draw, ch, font):
    return draw.textlength(ch, font=font)


def render_pages(title, subtitle, lines, out_prefix, font_size=15,
                 page_max_lines=None, max_width=None):
    font, font_file = load_font(font_size)
    title_font, _ = load_font(int(font_size * 1.55))
    sub_font, _ = load_font(int(font_size * 1.05))
    foot_font, _ = load_font(int(font_size * 0.88))

    # 量测
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    line_h = int(font_size * 1.55)
    max_line_w = max((probe.textlength(l, font=font) for l in lines), default=400)
    header_h = int(font_size * 1.55) * 2 + int(font_size * 2.4)
    footer_h = int(font_size * 2.2)
    pad = 34

    width = int(max(max_line_w, probe.textlength(title, font=title_font)) + pad * 2)
    width = max(width, 900)
    if max_width:
        width = min(width, max_width)

    if page_max_lines is None:
        page_max_lines = max(20, (2600 - header_h - footer_h) // line_h)

    chunks = [lines[i:i + page_max_lines] for i in range(0, len(lines), page_max_lines)] or [[]]
    paths = []
    for page_no, chunk in enumerate(chunks, 1):
        height = header_h + footer_h + line_h * max(len(chunk), 1) + pad
        img = Image.new("RGB", (width, height), BG)
        d = ImageDraw.Draw(img)

        # 页眉
        d.rectangle([0, 0, width, header_h], fill=HEAD_BG)
        d.text((pad, int(font_size * 0.9)), title, font=title_font, fill=FG)
        d.text((pad, int(font_size * 1.55) + int(font_size * 1.5)), subtitle,
               font=sub_font, fill=FG_DIM)
        d.line([0, header_h, width, header_h], fill=RULE, width=2)

        # 树体
        y = header_h + int(font_size * 0.7)
        for ln in chunk:
            color = FG
            if ln.rstrip().endswith("/") or "  [" in ln:
                color = ACCENT
            d.text((pad, y), ln, font=font, fill=color)
            y += line_h

        # 页脚
        fy = height - footer_h
        d.line([0, fy, width, fy], fill=RULE, width=1)
        total = len(chunks)
        note = f"第 {page_no} / {total} 页   |   共 {len(lines)} 行   |   字体 {font_file}"
        d.text((pad, fy + int(font_size * 0.6)), note, font=foot_font, fill=FG_DIM)
        stamp = f"生成时间 {_gen_time()}   根哈希 {_root_hash()[:32]}…"
        tw = d.textlength(stamp, font=foot_font)
        d.text((width - pad - tw, fy + int(font_size * 0.6)), stamp,
               font=foot_font, fill=FG_DIM)

        suffix = "" if total == 1 else f"_第{page_no}页"
        path = os.path.join(IMG, f"{out_prefix}{suffix}.png")
        img.save(path, "PNG", optimize=True)
        paths.append(path)
        print(f"[ok] {path}  ({width}x{height})")
    return paths


_CACHE = {}


def _load_summary():
    if "s" not in _CACHE:
        with open(os.path.join(OUT, "evidence_summary.json"), encoding="utf-8") as f:
            _CACHE["s"] = json.load(f)
    return _CACHE["s"]


def _gen_time():
    return _load_summary()["generated_at_utc"].replace("T", " ")[:19]


def _root_hash():
    return _load_summary()["root_hash"]


def build_overview_lines():
    """一级目录 + 直属/递归文件数（截图用，精简可读）。"""
    import csv
    rows = list(csv.DictReader(open(os.path.join(OUT, "folder_hashes.csv"), encoding="utf-8-sig")))
    s = _load_summary()
    lines = ["."]
    lvl1 = [r for r in rows if r["level"] == "1"]
    lvl1.sort(key=lambda r: r["path"])
    for i, r in enumerate(lvl1):
        last = i == len(lvl1) - 1
        branch = "└── " if last else "├── "
        name = r["path"].rstrip("/")
        cnt = r["files_total"]
        lines.append(f"{branch}{name}/".ljust(38) + f"  {cnt:>5} 个文件")
    lines.append("")
    lines.append(f"合计: {s['folder_count']} 个文件夹, {s['file_count']} 个源程序/文档文件")
    return lines


def main():
    os.makedirs(IMG, exist_ok=True)
    s = _load_summary()
    sub = (f"项目: DeepAgent 工业数据底座 — 企业全维度智能分析系统    "
           f"文件数: {s['file_count']}  文件夹数: {s['folder_count']}")

    # 01 总览
    render_pages("一、项目源程序目录结构（一级目录总览）", sub,
                 build_overview_lines(), "01_目录结构_总览", font_size=17)

    # 02 二级
    with open(os.path.join(OUT, "tree_depth2.txt"), encoding="utf-8") as f:
        d2 = f.read().rstrip().splitlines()
    render_pages("二、项目源程序目录结构（至二级目录）", sub, d2,
                 "02_目录结构_二级", font_size=14, page_max_lines=120)

    # 03 完整
    with open(os.path.join(OUT, "tree.txt"), encoding="utf-8") as f:
        full = f.read().rstrip().splitlines()
    render_pages("三、项目源程序目录结构（完整，含全部文件）", sub, full,
                 "03_目录结构_完整", font_size=12, page_max_lines=130)


if __name__ == "__main__":
    main()
