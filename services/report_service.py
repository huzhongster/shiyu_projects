# -*- coding: utf-8 -*-
"""问答报告产物：把最终回答落成 Markdown + PDF，并返回前端可下载的 artifact。

## 为什么在回答之后做

用户问「生成一份报告 / 导出 PDF」时，正文本身已经是一份结构化答案。再让模型
调用一次工具重写内容既慢又容易丢结论，所以这里直接拿**最终回答**做排版：

    /chat/stream DONE 前 ──► report_service.create_report()
                                ├─ 写 log/output/<thread>/reports/xxx.md
                                ├─ Markdown → 自包含 HTML（PDF 渲染中间文件）
                                ├─ HTML → PDF（Playwright Chromium）
                                └─ 返回 artifacts → meta + done + assistant extras

PDF 是**尽力而为**：浏览器缺失/超时/字体异常时只返回 Markdown，并在 warning 里
写清原因，绝不让报告生成的失败影响回答本身。

## 安全

报告目录固定在 ``log/output/<safe_thread>/reports``，文件名只保留中文/字母/数字/
``-_``；``/download`` 仍会做根目录白名单与路径穿越校验。
"""
from __future__ import annotations

import hashlib
import html as html_mod
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from core import paths

logger = logging.getLogger("mes.report")

__all__ = ["config", "should_generate", "create_report", "Artifact"]

_CONFIG_PATH = paths.CONF_DIR / "report_config.json"

_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "min_answer_chars": 200,
    "title_max_chars": 60,
    "trigger_keywords": [
        "报告", "报表", "日报", "周报", "月报", "年报", "导出",
        "生成文档", "生成一份", "汇总文档", "pdf", "word", "markdown",
    ],
    "pdf_enabled": True,
    "pdf_timeout_s": 60,
    "pdf_format": "A4",
    "pdf_margin_mm": 14,
}

_FORMAT_LABEL = {"pdf": "PDF 报告", "md": "Markdown 文档"}
_MIME = {"pdf": "application/pdf", "md": "text/markdown; charset=utf-8"}
_CONFIG_CACHE: tuple[float, dict[str, Any]] | None = None

_HTML_ESCAPE = html_mod.escape
#: 即使用户问题先被「根因/SPC」等规则命中，只要出现明确的报告动作也生成文件
_REPORT_ACTION = re.compile(
    r"(生成|导出|下载|输出|整理|汇总|写|做|给我|发我).{0,16}"
    r"(报告|报表|文档|pdf|word|markdown|日报|周报|月报|年报)",
    re.I,
)


# ============================================================
# 配置 / 触发
# ============================================================
def config() -> dict[str, Any]:
    """读 ``conf/report_config.json``（按 mtime 缓存，改文件即生效）。"""
    global _CONFIG_CACHE
    try:
        mtime = _CONFIG_PATH.stat().st_mtime
    except OSError:
        return dict(_DEFAULTS)
    if _CONFIG_CACHE and _CONFIG_CACHE[0] == mtime:
        return _CONFIG_CACHE[1]
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(_DEFAULTS)
    merged = dict(_DEFAULTS)
    if isinstance(raw, dict):
        merged.update({k: v for k, v in raw.items() if not str(k).startswith("_")})
    _CONFIG_CACHE = (mtime, merged)
    return merged


def should_generate(user_text: str, answer: str, intent: str) -> bool:
    """是否在本轮回答后生成报告。

    要求同时满足：用户原文命中报告/导出关键词、回答足够长；意图是
    ``report_generation`` 或用户明确要求「生成/导出/下载…报告/文档」。

    「这个报告很差」「你好」这类没有文件动作的提问不出文件，避免制造垃圾。
    """
    cfg = config()
    if not bool(cfg.get("enabled", True)):
        return False
    text = str(answer or "").strip()
    if len(text) < int(cfg.get("min_answer_chars") or 200):
        return False
    haystack = str(user_text or "").lower()
    keywords = [str(k).strip().lower() for k in (cfg.get("trigger_keywords") or []) if str(k).strip()]
    if not any(keyword in haystack for keyword in keywords):
        return False
    if str(intent or "") == "report_generation":
        return True
    # 例如「帮我生成一份不良原因分析报告」会先命中 rca_analysis；
    # 只要用户明确要求生成/导出文件，也应当交付报告。
    return bool(_REPORT_ACTION.search(str(user_text or "")))


# ============================================================
# 路径 / artifact
# ============================================================
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+")


def _safe_slug(text: str, max_chars: int = 60) -> str:
    value = _UNSAFE_NAME.sub("_", str(text or "")).strip("._-")
    value = re.sub(r"_{2,}", "_", value)
    return (value[:max_chars].strip("._-") or "report")


def _first_heading(markdown: str) -> str:
    for line in str(markdown or "").splitlines():
        text = line.strip()
        if text.startswith("# "):
            return text[2:].strip()
    return ""


def _title_from_question(text: str) -> str:
    """从用户问题里抽一个像标题的短语，避免用回答第一句长句当文件名。"""
    value = str(text or "").strip()
    value = re.sub(r"^(请|帮我|帮忙|麻烦|给我|我要|需要|能否|可以)+", "", value)
    value = re.sub(r"^(生成|导出|下载|输出|整理|汇总|写|做|来)+", "", value)
    value = re.sub(r"^(一份|一个|一下|份|个)+", "", value)
    match = re.search(r"(?:关于)?([^，。；;！!？?]{2,60}?)(?:的)?(?:报告|报表|文档)", value)
    candidate = (match.group(1) if match else value).strip(" ，。；;：:、")
    candidate = re.sub(r"[，。；;：:].*$", "", candidate).strip()
    return candidate if len(candidate) >= 2 else ""


def _infer_title(markdown: str, explicit: str = "", max_chars: int = 60) -> str:
    title = str(explicit or "").strip()
    if title:
        return title[:max_chars]
    heading = _first_heading(markdown)
    if heading:
        return heading[:max_chars]
    for line in str(markdown or "").splitlines():
        text = line.strip()
        if text:
            return text.lstrip("#").strip()[:max_chars] or "分析报告"
    return "分析报告"


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    suffix = path.suffix
    stem = path.name[: -len(suffix)] if suffix else path.name
    for index in range(2, 1000):
        candidate = path.with_name(f"{stem}-{index}{suffix}")
        if not candidate.exists():
            return candidate
    return path


def _artifact(path: Path, title: str, ext: str, *, primary: bool) -> dict[str, Any]:
    stat = path.stat()
    try:
        rel = path.relative_to(paths.PROJECT_ROOT).as_posix()
    except ValueError:  # pragma: no cover - 目录被挪到项目外
        rel = path.as_posix()
    digest = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]
    return {
        "id": f"rep_{digest}",
        "name": path.name,
        "title": title,
        "ext": ext,
        "kind": "report" if ext == "pdf" else "md",
        "format": _FORMAT_LABEL.get(ext, ext.upper()),
        "mime": _MIME.get(ext, "application/octet-stream"),
        "size": int(stat.st_size),
        "mtime": int(stat.st_mtime),
        "path": rel,
        "is_primary": bool(primary),
        "status": "ready",
    }


# ============================================================
# Markdown / HTML / PDF
# ============================================================
def _compose_markdown(title: str, markdown: str, *, thread_id: str, model: str) -> str:
    body = str(markdown or "").strip()
    meta = (
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  \n"
        f"> 会话：{thread_id}  \n"
        f"> 模型：{model or '—'}  \n"
        "> 说明：本报告由 AI 基于本轮问答生成，关键结论请结合 MES 原始数据核对。"
    )
    lines = body.splitlines()
    if lines and lines[0].strip().startswith("# "):
        # 保留答案自己的标题，把元信息插在标题之后
        return "\n".join([lines[0], "", meta, "", *lines[1:]]).strip()
    return "\n".join([f"# {title}", "", meta, "", body]).strip()


def _render_html(markdown: str, title: str) -> str:
    """Markdown → 自包含 HTML（仅用于 PDF 渲染，也可人工排障）。"""
    try:
        import markdown2  # type: ignore

        body = markdown2.markdown(
            markdown,
            extras=["tables", "fenced-code-blocks", "break-on-newline", "cuddled-lists", "strike"],
        )
    except ImportError:
        body = f"<pre>{_HTML_ESCAPE(markdown)}</pre>"
    except Exception as exc:  # noqa: BLE001
        logger.warning("[report] Markdown 渲染失败，降级为 pre：%s", exc)
        body = f"<pre>{_HTML_ESCAPE(markdown)}</pre>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>{_HTML_ESCAPE(title)}</title>
<style>
  @page {{ size: A4; margin: 14mm; }}
  :root {{
    --ink: #1f2937; --muted: #64748b; --line: #d9e0e7;
    --head: #0f3d5c; --soft: #f2f5f8; --accent: #1a6fa8;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; color: var(--ink);
    font-family: -apple-system, "Segoe UI", "Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", sans-serif;
    font-size: 12.5px; line-height: 1.7; word-break: break-word;
  }}
  h1 {{ font-size: 24px; color: var(--head); margin: 0 0 10px; letter-spacing: .2px; }}
  h2 {{ font-size: 18px; color: var(--head); margin: 22px 0 10px; padding-bottom: 5px; border-bottom: 1px solid var(--line); }}
  h3 {{ font-size: 15px; color: var(--head); margin: 16px 0 8px; }}
  h4 {{ font-size: 13.5px; margin: 12px 0 6px; }}
  p {{ margin: 7px 0; }}
  a {{ color: var(--accent); text-decoration: none; }}
  ul, ol {{ margin: 7px 0 7px 22px; padding: 0; }}
  li {{ margin: 3px 0; }}
  blockquote {{
    margin: 10px 0; padding: 8px 12px; color: var(--muted);
    background: var(--soft); border-left: 3px solid var(--accent); border-radius: 3px;
  }}
  table {{ width: 100%; border-collapse: collapse; margin: 10px 0 14px; font-size: 11.5px; }}
  th, td {{ border: 1px solid var(--line); padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: var(--soft); color: var(--head); font-weight: 600; }}
  tr {{ break-inside: avoid; }}
  code {{ font-family: "JetBrains Mono", Consolas, monospace; font-size: 11px; background: var(--soft); padding: 1px 4px; border-radius: 3px; }}
  pre {{ background: #0f172a; color: #e2e8f0; padding: 10px 12px; border-radius: 5px; overflow: auto; font-size: 10.5px; line-height: 1.5; white-space: pre-wrap; }}
  pre code {{ background: transparent; color: inherit; padding: 0; }}
  hr {{ border: 0; border-top: 1px solid var(--line); margin: 18px 0; }}
  img {{ max-width: 100%; }}
</style>
</head>
<body>
{body}
</body>
</html>
"""


def _render_pdf(html_path: Path, pdf_path: Path, cfg: dict[str, Any]) -> tuple[bool, str | None]:
    """HTML → PDF（Playwright Chromium）。失败返回 ``(False, reason)``，绝不抛。"""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError:
        return False, "未安装 playwright（pip install playwright && playwright install chromium）"

    timeout_ms = int(float(cfg.get("pdf_timeout_s") or 60) * 1000)
    margin = f"{float(cfg.get('pdf_margin_mm') or 14):g}mm"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            try:
                page = browser.new_page(viewport={"width": 1240, "height": 1754})
                page.set_default_timeout(timeout_ms)
                page.goto(html_path.as_uri(), wait_until="load")
                page.emulate_media(media="print")
                page.pdf(
                    path=str(pdf_path),
                    format=str(cfg.get("pdf_format") or "A4"),
                    print_background=True,
                    margin={"top": margin, "bottom": margin, "left": margin, "right": margin},
                    display_header_footer=True,
                    header_template="<div></div>",
                    footer_template=(
                        "<div style='width:100%;text-align:center;font-size:8px;"
                        "color:#94a3b8;font-family:Arial,sans-serif'>"
                        "<span class='pageNumber'></span> / <span class='totalPages'></span>"
                        "</div>"
                    ),
                )
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001 - 浏览器缺失/超时/字体异常都只降级
        logger.warning("[report] PDF 渲染失败：%s: %s", type(exc).__name__, exc)
        return False, f"{type(exc).__name__}: {str(exc)[:240]}"

    if not pdf_path.is_file() or pdf_path.stat().st_size <= 0:
        return False, "PDF 文件为空"
    return True, None


# ============================================================
# 对外入口
# ============================================================
def create_report(
    thread_id: str,
    title: str,
    markdown: str,
    *,
    model: str = "",
    user_text: str = "",
) -> dict[str, Any]:
    """把最终回答落成 Markdown/PDF，返回 ``{"artifacts": [...], "warning": ...}``。

    失败不抛异常：报告不可用只影响下载入口，不影响已生成的回答。
    """
    cfg = config()
    out: dict[str, Any] = {"artifacts": [], "warning": None}
    body = str(markdown or "").strip()
    if not body:
        return out

    max_title = int(cfg.get("title_max_chars") or 60)
    question_title = _title_from_question(user_text)
    if question_title.lower() in ("报告", "报表", "文档", "pdf", "word", "markdown"):
        question_title = ""
    title_text = (
        str(title or "").strip()
        or _first_heading(body)
        or question_title
        or "分析报告"
    )[:max_title]
    logger.info(
        "报告生成开始 | thread=%s | title=%s | markdown_chars=%d | pdf_enabled=%s",
        thread_id, title_text, len(body), bool(cfg.get("pdf_enabled", True)),
    )
    slug = _safe_slug(title_text, int(cfg.get("title_max_chars") or 60))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    reports_dir = paths.output_dir_for(thread_id) / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{slug}_{stamp}"

    md_path = _unique(reports_dir / f"{stem}.md")
    md_text = _compose_markdown(title_text, body, thread_id=thread_id, model=model)
    try:
        md_path.write_text(md_text, encoding="utf-8")
    except OSError as exc:
        logger.exception("[report] Markdown 写入失败 | thread=%s | path=%s", thread_id, md_path)
        return {**out, "warning": f"报告写入失败：{type(exc).__name__}"}
    logger.info(
        "报告 Markdown 已写入 | thread=%s | path=%s | bytes=%d",
        thread_id, md_path, md_path.stat().st_size,
    )

    artifacts = [_artifact(md_path, title_text, "md", primary=False)]

    if bool(cfg.get("pdf_enabled", True)):
        html_path = md_path.with_suffix(".html")
        try:
            html_path.write_text(_render_html(md_text, title_text), encoding="utf-8")
            pdf_path = _unique(md_path.with_suffix(".pdf"))
            ok, reason = _render_pdf(html_path, pdf_path, cfg)
        except Exception as exc:  # noqa: BLE001
            ok, reason = False, f"{type(exc).__name__}: {exc}"
        if ok:
            artifacts.insert(0, _artifact(pdf_path, title_text, "pdf", primary=True))
            logger.info(
                "报告 PDF 已生成 | thread=%s | path=%s | bytes=%d",
                thread_id, pdf_path, pdf_path.stat().st_size,
            )
        else:
            out["warning"] = f"PDF 生成失败：{reason}；已提供 Markdown 报告"
            logger.warning("[report] 仅生成 Markdown | thread=%s | reason=%s", thread_id, reason)

    if not any(item["is_primary"] for item in artifacts):
        artifacts[0]["is_primary"] = True
    out["artifacts"] = artifacts
    logger.info(
        "报告生成完成 | thread=%s | artifacts=%s | warning=%s",
        thread_id,
        [(item["ext"], item["name"], item["size"], item["is_primary"]) for item in artifacts],
        out.get("warning") or "",
    )
    return out
