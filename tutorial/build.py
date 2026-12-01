#!/usr/bin/env python3
"""把 ``tutorial/chapters/*.md`` 打包成一个可离线阅读的单文件 HTML。

设计取舍
--------
* **零依赖**：只用标准库。现场实施的人拿到就能跑，不用 pip install 一堆东西。
* **图片内联**：默认把 PNG 以 base64 塞进 HTML，得到**一个文件**，断网可看。
  ``--no-inline`` 则把图片拷到 ``out/images/`` 并保留相对链接（文件小、便于替换）。
* **只为这套教程服务**：只实现教程用到的 Markdown 子集（标题/段落/表格/列表/
  引用/代码块/图片），不追求通用性 —— 少写代码，少出 bug。

用法::

    python tutorial/build.py                 # 生成 tutorial/out/tutorial.html
    python tutorial/build.py --no-inline     # 图片外置到 tutorial/out/images/
    python tutorial/build.py --open-inline   # 不要 base64（只留链接，调试用）

产物::

    tutorial/out/tutorial.html
"""

from __future__ import annotations

import argparse
import base64
import html
import re
import shutil
import sys
from pathlib import Path

TUTORIAL_DIR = Path(__file__).resolve().parent
CHAPTERS_DIR = TUTORIAL_DIR / "chapters"
IMAGES_DIR = TUTORIAL_DIR / "images"
OUT_DIR = TUTORIAL_DIR / "out"

#: 章节顺序：正文按数字前缀，附录排在最后按字母
PATTERN_CH = re.compile(r"^(\d+)_")
PATTERN_APX = re.compile(r"^apx_([a-z])_")

INLINE_CODE = re.compile(r"`([^`]+)`")
IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
TABLE_SEP = re.compile(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def chapter_sort_key(path: Path) -> tuple[int, int, str]:
    """正文在前（按章号），附录在后（按字母）。"""
    match = PATTERN_CH.match(path.name)
    if match:
        return (0, int(match.group(1)), path.name)
    match = PATTERN_APX.match(path.name)
    if match:
        return (1, ord(match.group(1)), path.name)
    return (2, 0, path.name)


def collect_sources() -> list[Path]:
    files = sorted(CHAPTERS_DIR.glob("*.md"), key=chapter_sort_key)
    if not files:
        raise SystemExit(f"没有找到任何章节：{CHAPTERS_DIR}")
    return files


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def first_heading(md: str, fallback: str) -> str:
    for line in md.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def slugify(text: str) -> str:
    """保留中文，去掉排版符号，得到一个稳定锚点。"""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "-", text).strip("-")
    return cleaned or "section"


def plain(text: str) -> str:
    """把 Markdown 行内标记去掉，只留给人看的文字（用于目录）。"""
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("**", "").replace("~~", "")
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", text)
    return text.strip()


# ---------------------------------------------------------------------------
# 行内标记
# ---------------------------------------------------------------------------
def render_inline(text: str) -> str:
    """粗体 / 斜体 / 行内码 / 链接 / 图片。先转义，再按占位符保护行内码。"""
    stash: list[str] = []

    def keep_code(match: re.Match[str]) -> str:
        stash.append(f"<code>{html.escape(match.group(1))}</code>")
        return f"\x00{len(stash) - 1}\x00"

    text = INLINE_CODE.sub(keep_code, text)

    def keep_image(match: re.Match[str]) -> str:
        alt, src = match.group(1), match.group(2)
        stash.append(
            f'<img class="inline-img" src="{html.escape(src)}" alt="{html.escape(alt)}">'
        )
        return f"\x00{len(stash) - 1}\x00"

    text = IMAGE_RE.sub(keep_image, text)
    text = html.escape(text, quote=False)

    text = LINK_RE.sub(
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', text
    )
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", text)

    def restore(match: re.Match[str]) -> str:
        return stash[int(match.group(1))]

    return re.sub(r"\x00(\d+)\x00", restore, text)


def render_formula(raw: str) -> str:
    """把极简 LaTeX 公式降级成可读文本（离线环境不引 KaTeX）。"""
    text = raw.strip()
    text = re.sub(r"\\text\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\[a-zA-Z]+", "", text)
    text = text.replace("\\", "")
    text = re.sub(r"\s+", " ", text).strip()
    return f'<p class="formula">{html.escape(text)}</p>'


# ---------------------------------------------------------------------------
# 块级渲染
# ---------------------------------------------------------------------------
class Renderer:
    def __init__(
        self,
        source: Path,
        inline_images: bool,
        no_inline: bool,
        anchor_prefix: str = "",
    ) -> None:
        self.source = source
        self.source_dir = source.parent
        self.inline_images = inline_images
        self.no_inline = no_inline
        # 每章独立渲染，锚点必须带章前缀，否则跨章 id 会重名、目录跳错位置
        self.anchor_prefix = anchor_prefix
        self.toc: list[tuple[int, str, str]] = []
        self.anchor_seq = 0
        self.missing: list[str] = []

    # -- 图片 ------------------------------------------------------------
    def image_src(self, src: str) -> str:
        if re.match(r"^(https?:)?//", src) or src.startswith("data:"):
            return src
        target = (self.source_dir / src).resolve()
        if not target.exists():
            self.missing.append(f"{self.source.name} → {src}")
            return ""
        if not self.inline_images:
            try:
                rel = target.relative_to(IMAGES_DIR)
                return (Path("images") / rel).as_posix()
            except ValueError:
                return target.as_posix()
        suffix = target.suffix.lower().lstrip(".") or "png"
        mime = "jpeg" if suffix in {"jpg", "jpeg"} else suffix
        payload = base64.b64encode(target.read_bytes()).decode("ascii")
        return f"data:image/{mime};base64,{payload}"

    def figure(self, alt: str, src: str) -> str:
        real = self.image_src(src)
        if not real:
            return (
                f'<figure class="figure figure--missing"><div class="ph">'
                f"缺图：{html.escape(src)}</div></figure>"
            )
        caption = html.escape(alt) if alt else ""
        return (
            f'<figure class="figure"><img src="{real}" alt="{html.escape(alt)}" loading="lazy">'
            f'<figcaption>{caption}</figcaption></figure>'
        )

    # -- 表格 ------------------------------------------------------------
    def table(self, rows: list[str]) -> str:
        def cells(line: str) -> list[str]:
            inner = line.strip().strip("|")
            return [c.strip() for c in inner.split("|")]

        header = cells(rows[0])
        aligns: list[str] = []
        if len(rows) > 1 and TABLE_SEP.match(rows[1].strip()):
            for cell in cells(rows[1]):
                if cell.startswith(":") and cell.endswith(":"):
                    aligns.append("center")
                elif cell.endswith(":"):
                    aligns.append("right")
                else:
                    aligns.append("left")
            body_rows = rows[2:]
        else:
            body_rows = rows[1:]

        def style(index: int) -> str:
            if index < len(aligns):
                return f' style="text-align:{aligns[index]}"'
            return ""

        out = ['<div class="table-wrap"><table><thead><tr>']
        for index, cell in enumerate(header):
            out.append(f"<th{style(index)}>{render_inline(cell)}</th>")
        out.append("</tr></thead><tbody>")
        for row in body_rows:
            out.append("<tr>")
            for index, cell in enumerate(cells(row)):
                out.append(f"<td{style(index)}>{render_inline(cell)}</td>")
            out.append("</tr>")
        out.append("</tbody></table></div>")
        return "".join(out)

    # -- 列表 ------------------------------------------------------------
    def list_block(self, lines: list[str]) -> str:
        items: list[tuple[int, str, bool]] = []
        for raw in lines:
            match = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", raw)
            if not match:
                continue
            indent = len(match.group(1).replace("\t", "  "))
            ordered = match.group(2)[0].isdigit()
            text = match.group(3)
            text = re.sub(r"^\[( |x|X)\]\s*", lambda m: "☑ " if m.group(1) != " " else "☐ ", text)
            items.append((indent, text, ordered))

        out: list[str] = []
        stack: list[tuple[int, str]] = []
        for indent, text, ordered in items:
            tag = "ol" if ordered else "ul"
            while stack and indent < stack[-1][0]:
                out.append(f"</li></{stack.pop()[1]}>")
            if stack and indent == stack[-1][0] and stack[-1][1] != tag:
                out.append(f"</li></{stack.pop()[1]}><{tag}><li>")
                stack.append((indent, tag))
            elif not stack or indent > stack[-1][0]:
                if stack:
                    out.append(f"<{tag}>")
                else:
                    out.append(f"<{tag}>")
                stack.append((indent, tag))
                out.append("<li>")
            else:
                out.append("</li><li>")
            out.append(render_inline(text))
        while stack:
            out.append(f"</li></{stack.pop()[1]}>")
        return "".join(out)

    # -- 主循环 ----------------------------------------------------------
    def render(self, md: str) -> str:
        lines = md.splitlines()
        out: list[str] = []
        index = 0
        total = len(lines)
        while index < total:
            line = lines[index]
            stripped = line.strip()

            # 代码围栏
            if stripped.startswith("```"):
                lang = stripped[3:].strip()
                index += 1
                buf: list[str] = []
                while index < total and not lines[index].strip().startswith("```"):
                    buf.append(lines[index])
                    index += 1
                index += 1
                body = "\n".join(buf)
                if lang == "mermaid":
                    out.append(
                        '<div class="diagram"><div class="diagram__hint">流程图</div>'
                        f'<pre class="mermaid">{html.escape(body)}</pre></div>'
                    )
                else:
                    cls = f' class="language-{html.escape(lang)}"' if lang else ""
                    out.append(f"<pre><code{cls}>{html.escape(body)}</code></pre>")
                continue

            # 空行
            if not stripped:
                index += 1
                continue

            # 分隔线
            if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
                out.append("<hr>")
                index += 1
                continue

            # 标题
            heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
            if heading:
                level = len(heading.group(1))
                text = heading.group(2).strip()
                self.anchor_seq += 1
                anchor = f"{self.anchor_prefix}-h{self.anchor_seq}"
                self.toc.append((level, text, anchor))
                out.append(f'<h{level} id="{anchor}">{render_inline(text)}</h{level}>')
                index += 1
                continue

            # 展示公式
            if stripped.startswith("$$"):
                buf = []
                if stripped.endswith("$$") and len(stripped) > 4:
                    out.append(render_formula(stripped[2:-2]))
                    index += 1
                    continue
                index += 1
                while index < total and not lines[index].strip().endswith("$$"):
                    buf.append(lines[index])
                    index += 1
                index += 1
                out.append(render_formula(" ".join(buf)))
                continue

            # 表格
            if stripped.startswith("|") and index + 1 < total and TABLE_SEP.match(
                lines[index + 1].strip()
            ):
                rows: list[str] = []
                while index < total and lines[index].strip().startswith("|"):
                    rows.append(lines[index])
                    index += 1
                out.append(self.table(rows))
                continue

            # 引用块
            if stripped.startswith(">"):
                buf = []
                while index < total and lines[index].strip().startswith(">"):
                    buf.append(re.sub(r"^\s*>\s?", "", lines[index]))
                    index += 1
                inner = " ".join(part for part in buf if part.strip())
                out.append(f'<blockquote><p>{render_inline(inner)}</p></blockquote>')
                continue

            # 列表
            if re.match(r"^\s*([-*]|\d+\.)\s+", line):
                buf = []
                while index < total and re.match(r"^\s*([-*]|\d+\.)\s+", lines[index]):
                    buf.append(lines[index])
                    index += 1
                out.append(self.list_block(buf))
                continue

            # 单行图片 → <figure>
            single = re.fullmatch(r"!\[([^\]]*)\]\(([^)\s]+)\)", stripped)
            if single:
                out.append(self.figure(single.group(1), single.group(2)))
                index += 1
                continue

            # 段落（连续非空、非特殊行）
            buf = []
            while index < total:
                candidate = lines[index]
                text = candidate.strip()
                if not text:
                    break
                if (
                    text.startswith("#")
                    or text.startswith("```")
                    or text.startswith(">")
                    or text.startswith("|")
                    or text.startswith("$$")
                    or re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", text)
                    or re.match(r"^([-*]|\d+\.)\s+", candidate)
                ):
                    break
                buf.append(text)
                index += 1
            if buf:
                out.append(f"<p>{render_inline(' '.join(buf))}</p>")
            else:  # 兜底，避免死循环
                index += 1
        return "\n".join(out)


# ---------------------------------------------------------------------------
# 页面外壳
# ---------------------------------------------------------------------------
CSS = """
:root{--fg:#1f2328;--muted:#57606a;--line:#d8dee4;--bg:#fff;--soft:#f6f8fa;
--accent:#0969da;--warn:#9a6700;--warn-bg:#fff8c5;--tip-bg:#ddf4ff;--note-bg:#f6f8fa}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--fg);
font:16px/1.75 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",
"Hiragino Sans GB","Microsoft YaHei",sans-serif}
.layout{display:flex;align-items:flex-start;max-width:1500px;margin:0 auto;gap:32px;
padding:24px}
nav.toc{position:sticky;top:24px;flex:0 0 300px;max-height:calc(100vh - 48px);
overflow:auto;border-right:1px solid var(--line);padding-right:16px;font-size:14px}
nav.toc h2{font-size:13px;letter-spacing:.08em;text-transform:uppercase;
color:var(--muted);margin:0 0 12px}
nav.toc a{display:block;color:var(--fg);text-decoration:none;padding:3px 0;
border-radius:4px}
nav.toc a:hover{color:var(--accent)}
nav.toc .lv1{font-weight:700;margin-top:14px}
nav.toc .lv2{padding-left:12px;color:var(--muted)}
nav.toc .lv3{padding-left:26px;font-size:13px;color:var(--muted)}
main{flex:1 1 auto;min-width:0}
article{margin:0 0 72px;padding-bottom:40px;border-bottom:1px solid var(--line)}
h1{font-size:30px;line-height:1.3;margin:0 0 20px;padding-bottom:12px;
border-bottom:2px solid var(--fg)}
h2{font-size:23px;margin:36px 0 14px;padding-bottom:6px;border-bottom:1px solid var(--line)}
h3{font-size:19px;margin:28px 0 10px}
h4{font-size:17px;margin:22px 0 8px}
p{margin:12px 0}
a{color:var(--accent)}
code{background:var(--soft);border-radius:4px;padding:.15em .35em;
font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.9em}
pre{background:var(--soft);border:1px solid var(--line);border-radius:8px;
padding:14px 16px;overflow:auto;font-size:13.5px;line-height:1.6}
pre code{background:none;padding:0;font-size:inherit}
blockquote{margin:16px 0;padding:12px 16px;background:var(--note-bg);
border-left:4px solid var(--line);border-radius:0 6px 6px 0}
blockquote p{margin:0}
.table-wrap{overflow:auto;margin:16px 0}
table{border-collapse:collapse;width:100%;font-size:14.5px}
th,td{border:1px solid var(--line);padding:8px 10px;vertical-align:top}
th{background:var(--soft);text-align:left;white-space:nowrap}
tbody tr:nth-child(even){background:#fcfcfd}
ul,ol{margin:12px 0;padding-left:26px}
li{margin:5px 0}
hr{border:0;border-top:1px solid var(--line);margin:28px 0}
figure{margin:20px 0;text-align:center}
figure img{max-width:100%;border:1px solid var(--line);border-radius:8px}
figcaption{margin-top:8px;font-size:14px;color:var(--muted)}
.figure--missing .ph{padding:40px;background:var(--warn-bg);border:1px dashed #d4a72c;
border-radius:8px;color:var(--warn)}
.inline-img{max-width:100%}
.formula{margin:16px 0;padding:12px;background:var(--soft);border-radius:8px;
text-align:center;font-family:ui-monospace,Consolas,monospace;font-size:15px}
.diagram{margin:18px 0;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.diagram__hint{padding:6px 12px;background:var(--soft);border-bottom:1px solid var(--line);
font-size:12px;color:var(--muted)}
.diagram pre{margin:0;border:0;border-radius:0}
.doc-meta{color:var(--muted);font-size:14px;margin:0 0 28px}
@media (max-width:1100px){.layout{display:block;padding:16px}
nav.toc{position:static;max-height:none;border-right:0;border-bottom:1px solid var(--line);
padding:0 0 16px;margin-bottom:24px}}
@media print{
  nav.toc{display:none}
  .layout{display:block;padding:0;max-width:none}
  body{font-size:11pt}
  article{page-break-after:always;border-bottom:0}
  h1{page-break-before:always}
  article:first-of-type h1{page-break-before:avoid}
  figure,table,pre,blockquote{page-break-inside:avoid}
  a{color:inherit;text-decoration:none}
  pre,figure img{border:1px solid #ccc}
}
"""

MERMAID_SCRIPT = """
<script type="module">
// 联网时把 <pre class="mermaid"> 渲染成图；断网时保留源码文本，不影响阅读。
try {
  const { default: mermaid } = await import('https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs');
  mermaid.initialize({ startOnLoad: true, theme: 'neutral' });
} catch (err) {
  console.warn('Mermaid 未加载（离线），流程图以源码形式展示');
}
</script>
"""


def build_html(
    sources: list[Path],
    inline_images: bool,
    no_inline: bool,
    title: str,
) -> tuple[str, list[str], list[str]]:
    articles: list[str] = []
    toc_entries: list[tuple[int, str, str]] = []
    missing: list[str] = []

    for path in sources:
        md = read_text(path)
        anchor = slugify(path.stem)
        renderer = Renderer(
            path,
            inline_images=inline_images,
            no_inline=no_inline,
            anchor_prefix=anchor,
        )
        body = renderer.render(md)
        missing.extend(renderer.missing)
        heading = first_heading(md, path.stem)
        articles.append(f'<article id="{html.escape(anchor)}">\n{body}\n</article>')
        toc_entries.append((1, heading, anchor))
        for level, text, inner_anchor in renderer.toc:
            if level in (2, 3):
                toc_entries.append((level, text, inner_anchor))

    nav = ['<nav class="toc"><h2>目录</h2>']
    for level, text, anchor in toc_entries:
        label = html.escape(plain(text))
        nav.append(f'<a class="lv{level}" href="#{html.escape(anchor)}">{label}</a>')
    nav.append("</nav>")

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="layout">
{''.join(nav)}
<main>
<p class="doc-meta">{html.escape(title)} · 共 {len(sources)} 篇 · 图片{'已内联' if inline_images else '为外链'}</p>
{''.join(articles)}
</main>
</div>
{MERMAID_SCRIPT}
</body>
</html>
"""
    return page, [entry[1] for entry in toc_entries], missing


def main() -> int:
    parser = argparse.ArgumentParser(description="生成离线单文件教程 HTML")
    parser.add_argument("--no-inline", action="store_true", help="图片拷到 out/images/，不内联")
    parser.add_argument("--out", default=str(OUT_DIR / "tutorial.html"), help="输出文件")
    parser.add_argument("--title", default="草莓工业AI小工单 · 客户操作示范教程", help="页面标题")
    args = parser.parse_args()

    sources = collect_sources()
    inline_images = not args.no_inline

    if not inline_images:
        dest = OUT_DIR / "images"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(IMAGES_DIR, dest)

    page, headings, missing = build_html(sources, inline_images, args.no_inline, args.title)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page, encoding="utf-8")

    size_mb = out_path.stat().st_size / 1024 / 1024
    print(f"[build] {len(sources)} 篇 → {out_path}  {size_mb:.1f} MB")
    print(f"[build] 目录条目 {len(headings)} 条，图片{'内联' if inline_images else '外置'}")
    if missing:
        print(f"[build] ⚠ 缺图 {len(missing)} 张：")
        for item in missing:
            print(f"        - {item}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
