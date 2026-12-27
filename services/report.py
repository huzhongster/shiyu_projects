# -*- coding: utf-8 -*-
"""services.report —— 分析报告（``jac_report`` + ``log/reports/`` 双源）。

数据来源两处，缺一不可：

* ``jac_paint_agent.jac_report`` —— 元数据（标题 / 关联会话 / 路径 / 字节数 / 生成时间）
* ``log/reports/*.md``            —— 正文（工具 ``finalize_report`` 落盘的 Markdown）

**表为准、目录为证**：列表与详情都以表里的行为入口；正文按 ``md_path`` 去磁盘读，
读不到就如实报 ``file_missing``（而不是凭目录里的文件倒推出一条假记录）。

## 路径安全

``md_path`` 由 ``tools/server_tools.py::finalize_report`` 写入，理论上是可信的，
但它终究是数据库里的字符串。读取前一律 ``resolve()`` 后校验落在
``core.paths.DOWNLOAD_ROOTS`` 之内，防止 ``../`` 或绝对路径越权。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from dao import archive_dao
from services import file_store
from routes.api_v1.envelope import fmt_time

logger = logging.getLogger("jac_s800.services.report")

__all__ = ["list_reports", "get_report", "report_file", "save_report"]

def _md_to_html(markdown_text: str, title: str) -> str:
    """Markdown → 自带样式的单页 HTML；先转义原始 HTML，避免报告注入脚本。"""
    from html import escape

    safe_md = escape(markdown_text)
    try:
        import markdown2

        body = markdown2.markdown(
            safe_md,
            extras=["tables", "fenced-code-blocks", "strike", "task_list"],
        )
    except Exception:  # noqa: BLE001 - 渲染失败不该让下载失败
        body = f"<pre>{safe_md}</pre>"
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN"><head><meta charset="utf-8">'
        f"<title>{escape(str(title or ''))}</title>"
        "<style>body{max-width:960px;margin:40px auto;padding:0 20px;"
        "font:15px/1.75 -apple-system,'Segoe UI','Microsoft YaHei',sans-serif;color:#1f2430}"
        "h1,h2,h3{color:#0f172a;border-bottom:1px solid #e6e9ef;padding-bottom:6px}"
        "table{border-collapse:collapse;width:100%;margin:12px 0}"
        "th,td{border:1px solid #dfe3ea;padding:6px 10px;text-align:left}"
        "th{background:#f5f7fa}code{background:#f5f7fa;padding:1px 5px;border-radius:4px}"
        "pre{background:#f5f7fa;padding:12px;border-radius:8px;overflow:auto}"
        "</style></head><body>\n" + body + "\n</body></html>\n"
    )


def _item(row: dict[str, Any]) -> dict[str, Any]:
    fid = str(row.get("file_id") or "").strip()
    meta = file_store.get_file(fid, purpose="report") if fid else None
    return {
        "id": int(row.get("id") or 0),
        "threadId": row.get("thread_id") or "",
        "title": row.get("title") or "未命名报告",
        "kind": "md",
        "format": "markdown",
        "size": int(row.get("bytes") or 0),
        "fileId": fid,
        "hasMarkdown": meta is not None,
        "hasHtml": meta is not None,
        "createdAt": fmt_time(row.get("created_at")),
    }


# ============================================================
# 写入
# ============================================================
def save_report(
    thread_id: str,
    title: Any,
    file_id: Any,
    *,
    size: int = 0,
) -> int:
    """登记一份数据库文件报告；失败只记日志。"""
    try:
        report_id = archive_dao.record_report(thread_id, title, file_id, size=size)
        logger.info(
            "[report.save] 报告已登记 | tid=%s report_id=%s file_id=%s size=%d",
            thread_id, report_id, file_id, int(size or 0),
        )
        if report_id:
            try:
                from services.evidence import auto_submit
                auto_submit("report", report_id, summary=f"质量报告 #{report_id} {title or ''}".strip())
            except Exception as exc:  # noqa: BLE001
                logger.warning("[report.save] 报告自动上链失败 | id=%s | %s", report_id, exc)
        return report_id
    except Exception as e:  # noqa: BLE001 - 登记失败不该让工具调用失败
        logger.warning("[report.save] 登记失败 | tid=%s | %s: %s", thread_id, type(e).__name__, e)
        return 0


# ============================================================
# 查询
# ============================================================
def list_reports(
    *,
    keyword: str | None = None,
    thread_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """``GET /reports`` —— 报告列表。"""
    rows, total = archive_dao.list_reports(
        keyword=keyword, thread_id=thread_id, start=start, end=end,
        page=page, page_size=page_size,
    )
    return {
        "items": [_item(r) for r in rows],
        "total": total,
        "page": max(1, int(page or 1)),
        "pageSize": max(1, int(page_size or 20)),
    }


def get_report(report_id: Any, *, fmt: str = "markdown") -> dict[str, Any] | None:
    """``GET /reports/{id}`` —— 详情（正文 + 元数据）；记录不存在返回 ``None``。"""
    row = archive_dao.get_report(report_id)
    if not row:
        return None
    data = _item(row)
    fid = str(row.get("file_id") or "").strip()
    markdown_text = ""
    if fid:
        try:
            markdown_text = file_store.read_all(fid, purpose="report").decode("utf-8", "replace")
        except Exception:
            markdown_text = ""
    wants_html = str(fmt or "").lower() in ("html", "htm")
    html_text = _md_to_html(markdown_text, data["title"]) if wants_html and markdown_text else ""
    data["markdown"] = markdown_text
    data["html"] = html_text
    data["chars"] = len(markdown_text)
    data["fileMissing"] = not bool(markdown_text)
    return data


def report_file(report_id: Any, *, fmt: str = "md") -> dict[str, Any] | None:
    """``GET /reports/{id}/download`` —— 下载载荷；记录不存在返回 ``None``。

    磁盘文件丢了但表还在时返回空正文（HTTP 层给 200 + 空文件），并在
    ``contentType`` 上如实标注 —— 比 500 更有用，前端能提示「文件已清理」。
    """
    row = archive_dao.get_report(report_id)
    if not row:
        return None
    wants_html = str(fmt or "").lower() in ("html", "htm")
    item = _item(row)
    fid = str(row.get("file_id") or "").strip()
    markdown_text = ""
    if fid:
        try:
            markdown_text = file_store.read_all(fid, purpose="report").decode("utf-8", "replace")
        except Exception:
            markdown_text = ""
    if wants_html:
        text = _md_to_html(markdown_text, item["title"]) if markdown_text else ""
        suffix, mime = "html", "text/html; charset=utf-8"
    else:
        text = markdown_text
        suffix, mime = "md", "text/markdown; charset=utf-8"
    safe = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in item["title"])[:60] or "report"
    filename = f"{item['id']:04d}-{safe}.{suffix}"
    return {
        "filename": filename,
        "contentType": mime,
        "content": text,
        "bytes": len(text.encode("utf-8")),
        "missing": not bool(text),
        "report": item,
    }
