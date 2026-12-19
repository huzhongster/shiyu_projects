#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 build_evidence_md.py 生成的 Markdown 汇编文档渲染为签章用 PDF。

依赖:
    - python3 -m pip install markdown            (Markdown -> HTML)
    - weasyprint 命令（HTML -> PDF，基于 Pango，支持中文与分页）

用法:
    python3 scripts/patent_evidence/build_evidence_pdf.py
    python3 scripts/patent_evidence/build_evidence_pdf.py --keep-html

输出:
    仓库根目录 / 专利证据材料_源程序与研发过程_<YYYYMMDD>.pdf
    同目录 / .html（加 --keep-html 时保留，便于肉眼核对版面）
"""

import argparse
import glob
import os
import subprocess
import sys

import markdown

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

FONT_SANS = '"Noto Sans CJK SC", "Noto Sans CJK TC", "Source Han Sans SC", sans-serif'
FONT_SERIF = '"Noto Serif CJK SC", "Noto Serif CJK TC", "Source Han Serif SC", serif'
FONT_MONO = '"Noto Sans Mono CJK SC", "DejaVu Sans Mono", monospace'

CSS = f"""
@page {{
  size: A4;
  margin: 20mm 16mm 18mm 16mm;
  @top-center {{
    content: "专利申请证据材料汇编 · 源程序、研发过程与评审测试记录";
    font-family: {FONT_SANS};
    font-size: 8pt;
    color: #888;
  }}
  @bottom-center {{
    content: "第 " counter(page) " 页 / 共 " counter(pages) " 页";
    font-family: {FONT_SANS};
    font-size: 8.5pt;
    color: #555;
  }}
}}

@page :first {{
  @top-center {{ content: ""; }}
}}

html {{
  font-family: {FONT_SERIF};
  font-size: 10.5pt;
  line-height: 1.62;
  color: #1a1a1a;
}}

body {{ margin: 0; }}

h1, h2, h3, h4 {{
  font-family: {FONT_SANS};
  color: #14304f;
  line-height: 1.35;
  page-break-after: avoid;
}}

h1 {{
  font-size: 17pt;
  border-bottom: 2.4pt solid #14304f;
  padding-bottom: 5pt;
  margin: 0 0 14pt;
  page-break-before: always;
}}

/* 第一个 h1 不另起一页，让封面表格居首 */
h1:first-of-type {{ page-break-before: avoid; }}

h2 {{
  font-size: 13.5pt;
  margin: 20pt 0 9pt;
  padding-left: 7pt;
  border-left: 4pt solid #2f6fa8;
}}

h3 {{
  font-size: 11.5pt;
  margin: 14pt 0 7pt;
  color: #1d4b73;
}}

h4 {{ font-size: 10.5pt; margin: 10pt 0 5pt; color: #444; }}

p {{ margin: 0 0 7pt; text-align: justify; }}

ul, ol {{ margin: 0 0 8pt; padding-left: 20pt; }}
li {{ margin-bottom: 3pt; }}

a {{ color: #1d4b73; text-decoration: none; }}

/* ---------- 表格 ---------- */
table {{
  width: 100%;
  border-collapse: collapse;
  margin: 8pt 0 12pt;
  font-family: {FONT_SANS};
  font-size: 8.4pt;
  line-height: 1.45;
  page-break-inside: auto;
}}

thead {{ display: table-header-group; }}   /* 跨页重复表头 */
tr {{ page-break-inside: avoid; }}

th, td {{
  border: 0.5pt solid #b9c6d3;
  padding: 3.2pt 4.5pt;
  vertical-align: top;
  word-break: break-word;
  overflow-wrap: anywhere;
}}

th {{ background: #e8eff6; color: #14304f; font-weight: 700; }}
tbody tr:nth-child(even) {{ background: #fafbfd; }}

/* 哈希列等长串允许在任意字符处折行 */
td code {{ word-break: break-all; }}

/* ---------- 代码与等宽块 ---------- */
code {{
  font-family: {FONT_MONO};
  font-size: 0.86em;
  background: #f2f4f7;
  border: 0.4pt solid #dde3ea;
  border-radius: 2pt;
  padding: 0 1.6pt;
}}

pre {{
  font-family: {FONT_MONO};
  font-size: 7.3pt;
  line-height: 1.34;
  background: #f7f9fb;
  border: 0.5pt solid #d6dee6;
  border-left: 3pt solid #2f6fa8;
  border-radius: 2pt;
  padding: 6pt 8pt;
  margin: 7pt 0 11pt;
  white-space: pre-wrap;
  word-break: break-all;
  page-break-inside: auto;
}}

pre code {{
  background: none;
  border: 0;
  padding: 0;
  font-size: 1em;
}}

/* ---------- 引用块（哈希声明、风险提示） ---------- */
blockquote {{
  margin: 8pt 0 11pt;
  padding: 6pt 10pt;
  background: #f4f8fc;
  border-left: 3.5pt solid #2f6fa8;
  color: #20405c;
  page-break-inside: avoid;
}}

blockquote p:last-child {{ margin-bottom: 0; }}

/* ---------- 图片 ---------- */
img {{
  max-width: 100%;
  border: 0.5pt solid #ccd6e0;
  margin: 5pt 0 2pt;
  page-break-inside: avoid;
}}

p > img {{ display: block; margin-left: auto; margin-right: auto; }}

em {{
  font-family: {FONT_SANS};
  font-size: 8.6pt;
  font-style: normal;
  color: #666;
}}

hr {{
  border: 0;
  border-top: 0.6pt dashed #b9c6d3;
  margin: 14pt 0;
}}
"""

HTML_TMPL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
{body}
</body>
</html>
"""


def find_source():
    cands = sorted(glob.glob(os.path.join(ROOT, "专利证据材料_源程序与研发过程_*.md")))
    if not cands:
        sys.exit("[err] 未找到 专利证据材料_源程序与研发过程_*.md，请先运行 build_evidence_md.py")
    return cands[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", help="指定输入 Markdown（默认取最新一份）")
    ap.add_argument("--out", help="输出 PDF 路径（默认与 Markdown 同名）")
    ap.add_argument("--keep-html", action="store_true", help="保留中间 HTML 文件")
    args = ap.parse_args()

    md_path = args.md or find_source()
    if not os.path.exists(md_path):
        sys.exit(f"[err] 输入文件不存在: {md_path}")

    pdf_path = args.out or os.path.splitext(md_path)[0] + ".pdf"
    html_path = os.path.splitext(md_path)[0] + ".html"

    with open(md_path, encoding="utf-8") as f:
        text = f.read()

    body = markdown.markdown(
        text,
        extensions=["tables", "fenced_code", "sane_lists", "attr_list", "md_in_html"],
        output_format="html5",
    )
    title = os.path.splitext(os.path.basename(md_path))[0]
    html = HTML_TMPL.format(title=title, css=CSS, body=body)

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    # 相对路径（图片 scripts/patent_evidence/out/img/...）需以仓库根目录为基准
    print(f"[..] 渲染中: {os.path.basename(html_path)} -> {os.path.basename(pdf_path)}")
    proc = subprocess.run(
        ["weasyprint", "-e", "utf-8", "-u", ROOT + os.sep, html_path, pdf_path],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr)
        sys.exit(f"[err] weasyprint 渲染失败（退出码 {proc.returncode}）")

    warn = [l for l in (proc.stderr or "").splitlines() if l.strip()]
    if warn:
        print("[warn] weasyprint 提示:")
        for l in warn[:20]:
            print("      " + l)

    if not args.keep_html:
        os.remove(html_path)

    size_kb = os.path.getsize(pdf_path) / 1024
    print(f"[ok] 已输出: {pdf_path}")
    print(f"     大小   : {size_kb:.1f} KB")
    print(f"     来源   : {os.path.basename(md_path)}")
    print(f"     字体   : {FONT_SERIF} / {FONT_MONO}")


if __name__ == "__main__":
    main()
