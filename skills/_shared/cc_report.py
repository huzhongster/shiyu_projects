#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序数据技能集 —— Markdown 报告构造器 + PDF 导出。

所有分析技能共用同一套报告骨架，保证"换技能不换阅读方式"：

    # <标题>
    > 生成时间 / 数据范围 / 数据源 / 结论强度声明
    ## 1. 对象与范围
    ## 2. 总评一览
    ## 3. 分项详情
    ## 4. 结论
    ## 5. 数据缺口与后续动作

:class:`Report` 用链式调用拼装，最后 :meth:`Report.save` 落盘到
``tmp/skills_report/``（默认，不污染 ``docs/``）。

PDF 导出是**尽力而为**：渲染器缺失时返回 ``None`` 而不是抛异常，调用方按
"Markdown 已产出"继续即可。

渲染器探测顺序（见 :func:`pdf_engine`）：``import weasyprint``（本解释器可用）
→ ``weasyprint`` 命令行 → ``pandoc`` → ``None``。长城项目的 Web 服务跑在
shiyu conda 环境，weasyprint 装在系统 python 里，所以实际走的是**命令行**分支。

用法::

    from cc_report import Report, fmt_table

    rep = Report("压铸机异常检测", scope="2026-08-01 全天")
    rep.h2("1. 对象与范围").para("设备 SP-YZ-JQ0443 ...")
    rep.table(["点位", "异常数"], [["AT_P_NACC_A1", 3]])
    path = rep.save()
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from cc_paths import paths
from cc_stats import fmt

TZ_UTC8 = timezone(timedelta(hours=8))


def now_text() -> str:
    return datetime.now(TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")


def stamp() -> str:
    return datetime.now(TZ_UTC8).strftime("%Y%m%d_%H%M%S")


def ms_text(ms: Optional[int]) -> str:
    """毫秒时间戳 → ``YYYY-MM-DD HH:MM:SS``（UTC+8）。"""
    if ms is None:
        return "—"
    try:
        return datetime.fromtimestamp(int(ms) / 1000, TZ_UTC8).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        return "—"


def _cell(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "✓" if v else "✗"
    if isinstance(v, float):
        return fmt(v)
    s = str(v)
    return s.replace("|", "\\|").replace("\n", " ")


class Report:
    """流式 Markdown 报告构造器。"""

    def __init__(self, title: str, *, scope: Optional[str] = None,
                 strength: Optional[str] = None,
                 source: str = "InfluxDB changcheng_line_ts / dict 词典",
                 meta: Optional[Dict[str, Any]] = None) -> None:
        self.title = title
        self.lines: List[str] = [f"# {title}", ""]
        head = [
            f"> 生成时间：{now_text()}",
            f"> 数据范围：{scope or '未指定'}",
            f"> 数据源：{source}",
        ]
        if strength:
            head.append(f"> **结论强度**：{strength}")
        for k, v in (meta or {}).items():
            head.append(f"> {k}：{v}")
        self.lines.extend(head)
        self.lines.append("")
        self._tables = 0

    # ---- 构造 -------------------------------------------------------------
    def raw(self, text: str) -> "Report":
        self.lines.append(text)
        return self

    def blank(self) -> "Report":
        if self.lines and self.lines[-1] != "":
            self.lines.append("")
        return self

    def h1(self, text: str) -> "Report":
        return self.raw(f"# {text}").blank()

    def h2(self, text: str) -> "Report":
        return self.raw(f"## {text}").blank()

    def h3(self, text: str) -> "Report":
        return self.raw(f"### {text}").blank()

    def para(self, text: str) -> "Report":
        return self.raw(text).blank()

    def bullet(self, text: str, level: int = 0) -> "Report":
        return self.raw(f"{'  ' * level}- {text}")

    def bullets(self, items: Iterable[str], level: int = 0) -> "Report":
        for it in items:
            self.bullet(it, level)
        return self.blank()

    def numbered(self, items: Sequence[str]) -> "Report":
        for i, it in enumerate(items, 1):
            self.raw(f"{i}. {it}")
        return self.blank()

    def quote(self, text: str) -> "Report":
        return self.raw(f"> {text}").blank()

    def warn(self, text: str) -> "Report":
        return self.raw(f"> ⚠️ **注意**：{text}").blank()

    def skip(self, text: str) -> "Report":
        return self.raw(f"> ⏭️ **跳过**：{text}").blank()

    def code(self, text: str, lang: str = "flux") -> "Report":
        return self.raw(f"```{lang}\n{text.strip()}\n```").blank()

    def table(self, headers: Sequence[str], rows: Iterable[Sequence[Any]],
              align: Optional[str] = None) -> "Report":
        rows = list(rows)
        self._tables += 1
        self.raw("| " + " | ".join(_cell(h) for h in headers) + " |")
        if align is None:
            self.raw("|" + "|".join(["---"] * len(headers)) + "|")
        else:
            marks = {"l": ":--", "c": ":-:", "r": "--:"}
            self.raw("|" + "|".join(marks.get(c, "---") for c in align) + "|")
        if not rows:
            self.raw("| " + " | ".join(["—"] * len(headers)) + " |")
        for r in rows:
            self.raw("| " + " | ".join(_cell(c) for c in r) + " |")
        return self.blank()

    def kv_table(self, data: Dict[str, Any], key_header: str = "项目",
                 value_header: str = "值") -> "Report":
        return self.table([key_header, value_header], list(data.items()))

    def details(self, summary: str, body_lines: Sequence[str]) -> "Report":
        self.raw(f"<details><summary>{summary}</summary>").raw("")
        for b in body_lines:
            self.raw(b)
        return self.raw("").raw("</details>").blank()

    def json_block(self, obj: Any) -> "Report":
        return self.raw("```json\n" + json.dumps(obj, ensure_ascii=False, indent=2) + "\n```").blank()

    # ---- 输出 -------------------------------------------------------------
    def text(self) -> str:
        out = "\n".join(self.lines).rstrip() + "\n"
        return out

    def save(self, target: Optional[Any] = None, *, slug: Optional[str] = None,
             out_dir: Optional[Any] = None) -> Path:
        if target is not None:
            p = Path(target)
        else:
            d = Path(out_dir) if out_dir else paths().report_dir
            d.mkdir(parents=True, exist_ok=True)
            base = slug or _slugify(self.title)
            p = d / f"{base}_{stamp()}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.text(), encoding="utf-8")
        return p

    def __str__(self) -> str:
        return self.text()


def _slugify(text: str) -> str:
    keep = []
    for ch in text:
        if ch.isalnum() or ch in "-_":
            keep.append(ch)
        elif ch in " \t/\\":
            keep.append("_")
    s = "".join(keep).strip("_")
    return s[:60] or "report"


# ---------------------------------------------------------------------------
# PDF（尽力而为）
# ---------------------------------------------------------------------------
def _have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def pdf_engine() -> Optional[str]:
    """探测可用的 Markdown→PDF 方案。

    Returns:
        ``'weasyprint'``（本解释器可直接 import）| ``'weasyprint-cli'``
        （仅命令行可用）| ``'pandoc'`` | ``None``。
    """
    try:
        import weasyprint  # noqa: F401
        return "weasyprint"
    except Exception:  # noqa: BLE001
        pass
    # 跨解释器场景：weasyprint 装在系统 python，但命令行全局可用
    if _have("weasyprint"):
        return "weasyprint-cli"
    if _have("pandoc"):
        return "pandoc"
    return None


_PDF_CSS = """
@page { size: A4; margin: 18mm 15mm; }
body { font-family: "Noto Sans CJK SC", "WenQuanYi Zen Hei", sans-serif;
       font-size: 10.5pt; line-height: 1.55; color: #222; }
h1 { font-size: 18pt; border-bottom: 2px solid #333; padding-bottom: 6px; }
h2 { font-size: 14pt; margin-top: 18px; border-left: 4px solid #4a7ebb; padding-left: 8px; }
h3 { font-size: 12pt; margin-top: 14px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0; font-size: 9.5pt; }
th, td { border: 1px solid #bbb; padding: 4px 6px; text-align: left; vertical-align: top; }
th { background: #eef2f7; }
code, pre { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt; }
pre { background: #f6f8fa; border: 1px solid #ddd; padding: 8px; overflow-wrap: break-word;
      white-space: pre-wrap; }
blockquote { border-left: 3px solid #ccc; margin: 8px 0; padding-left: 10px; color: #555; }
"""


def _render_md(md_text: str) -> Optional[str]:
    """Markdown → HTML 片段。优先 Python-Markdown，退到 markdown2，都没有则 ``None``。

    两个库的 ``extras`` 语义不同，参数不能混用，所以分开写。
    """
    try:
        import markdown as mdlib  # type: ignore
        return mdlib.markdown(md_text, extensions=["tables", "fenced_code", "toc", "nl2br"])
    except Exception:  # noqa: BLE001
        pass
    try:
        import markdown2  # type: ignore
        return markdown2.markdown(md_text, extras=[
            "tables", "fenced-code-blocks", "break-on-newline", "cuddled-lists", "strike",
        ])
    except Exception:  # noqa: BLE001
        return None


def md_to_pdf(md_path: Any, pdf_path: Optional[Any] = None) -> Optional[Path]:
    """把 Markdown 转 PDF。失败返回 ``None``（不抛异常）。"""
    src = Path(md_path)
    if not src.exists():
        return None
    dst = Path(pdf_path) if pdf_path else src.with_suffix(".pdf")

    engine = pdf_engine()
    try:
        if engine == "weasyprint":
            from weasyprint import HTML  # type: ignore
            body = _render_md(src.read_text(encoding="utf-8"))
            if body is None:
                return None
            HTML(string=f"<style>{_PDF_CSS}</style>{body}").write_pdf(str(dst))
            return dst
        if engine == "weasyprint-cli":
            # 命令行只吃 HTML/URL，先把 Markdown 渲染成带样式的 HTML。
            # 注意：shiyu 环境里只有 markdown2（没有 Python-Markdown），
            # 所以这里不能硬写 `import markdown`。
            body = _render_md(src.read_text(encoding="utf-8"))
            if body is None:
                return None
            tmp_html = dst.with_suffix(".src.html")
            tmp_html.write_text(
                "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
                f"<style>{_PDF_CSS}</style></head><body>{body}</body></html>",
                encoding="utf-8",
            )
            try:
                r = subprocess.run(
                    ["weasyprint", str(tmp_html), str(dst)],
                    capture_output=True, text=True, timeout=180,
                )
            finally:
                tmp_html.unlink(missing_ok=True)
            if r.returncode == 0 and dst.exists():
                return dst
            print(f"[cc_report] weasyprint 命令行导出失败：{(r.stderr or '').strip()[:300]}",
                  file=sys.stderr)
            return None
        if engine == "pandoc":
            cmd = [
                "pandoc", str(src), "-o", str(dst),
                "--pdf-engine=xelatex",
                "-V", "CJKmainfont=Noto Sans CJK SC",
                "--metadata", f"title={src.stem}",
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            if r.returncode == 0 and dst.exists():
                return dst
            cmd2 = ["pandoc", str(src), "-o", str(dst), "--pdf-engine=weasyprint"]
            r2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=300)
            if r2.returncode == 0 and dst.exists():
                return dst
            print(f"[cc_report] pandoc 导出失败：{r.stderr.strip()[:300]}", file=sys.stderr)
            return None
    except Exception as exc:  # noqa: BLE001
        print(f"[cc_report] PDF 导出失败（{engine}）：{exc}", file=sys.stderr)
        return None

    print(
        "[cc_report] 本机没有可用的 PDF 引擎。Markdown 已产出，可直接阅读。\n"
        "  如需 PDF：pip install weasyprint markdown   或   安装 pandoc + xelatex",
        file=sys.stderr,
    )
    return None


def finalize(md_path: Any, *, want_pdf: bool = False,
             pdf_path: Optional[Any] = None) -> Dict[str, Optional[str]]:
    """报告收尾：返回 ``{markdown, md, pdf, pdf_engine}`` 供脚本打印。

    ``md`` 与 ``markdown`` 是**同一个值的两个键名**：Web 层的产物捕获契约读
    ``md``（与 ``finalize_report`` 工具对齐），历史脚本读 ``markdown``。
    少一个键就会导致技能报告被静默漏收。
    """
    md = Path(md_path)
    engine = pdf_engine()
    out = {"markdown": str(md), "md": str(md), "pdf": None, "pdf_engine": engine}
    if want_pdf:
        got = md_to_pdf(md, pdf_path)
        out["pdf"] = str(got) if got else None
    return out


def fmt_table(rows: Iterable[Sequence[Any]], headers: Sequence[str]) -> str:
    """工具函数：直接拿字符串表格（不想用 Report 时用）。"""
    rep = Report("_tmp")
    rep.table(headers, rows)
    return "\n".join(rep.lines[5:])


__all__ = [
    "Report", "now_text", "stamp", "ms_text", "TZ_UTC8",
    "md_to_pdf", "pdf_engine", "finalize", "fmt_table",
]
