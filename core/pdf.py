# -*- coding: utf-8 -*-
"""core.pdf — HTML/Markdown → PDF（weasyprint CLI 子进程）。

为什么是子进程而不是 import
---------------------------
weasyprint 装在本机的**系统 python**（``/usr/bin/python3``）里，而 Web 服务跑在
``shiyu`` conda 环境（3.12）。跨解释器 ``import weasyprint`` 必然
``ModuleNotFoundError``；往共享 conda 环境里 pip install 又会牵动
pydyf/cffi/pillow 一堆传递依赖，可能把同环境里其它项目的版本打翻。

所以这里走 ``/usr/local/bin/weasyprint`` 命令行：零新增依赖、不动共享环境、
与渲染结果完全等价。开销是多一个进程（报告场景可忽略）。

降级契约
--------
**任何失败都不抛异常**，统一返回 ``None``：报告的主产物是 Markdown / HTML，
PDF 只是附加交付格式。渲染器缺失、字体缺失、超时、非零退出码 —— 全部只记日志，
调用方照常返回 md+html。
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Optional

from core.paths import pdf_engine_path

logger = logging.getLogger(__name__)

__all__ = ["is_available", "engine_name", "html_to_pdf", "md_to_pdf"]

# 报告 PDF 可能含几十张图，30s 不够；但也不能无限等，否则一次卡死拖住整个 SSE 流。
_TIMEOUT_SEC = 180


def engine_name() -> Optional[str]:
    """可用渲染器路径（无则 ``None``）。"""
    return pdf_engine_path()


def is_available() -> bool:
    """本机是否具备把报告转成 PDF 的能力。"""
    return engine_name() is not None


def html_to_pdf(html_path: Path | str, pdf_path: Path | str | None = None) -> Optional[Path]:
    """把 HTML 渲染成 PDF。失败返回 ``None``（不抛异常）。

    Args:
        html_path: 已存在的 HTML 文件（``finalize_report`` 的渲染稿即可）。
        pdf_path: 输出路径；留空则同名替换后缀。

    Returns:
        成功返回 PDF 路径，失败返回 ``None``。
    """
    engine = engine_name()
    if engine is None:
        logger.debug("[pdf] 未检测到 weasyprint，跳过 PDF 生成")
        return None

    src = Path(html_path)
    if not src.is_file():
        logger.warning("[pdf] HTML 不存在，跳过 PDF 生成 | path=%s", src)
        return None

    dst = Path(pdf_path) if pdf_path else src.with_suffix(".pdf")
    dst.parent.mkdir(parents=True, exist_ok=True)

    # 相对图片（图表 PNG）以 HTML 所在目录为基准解析 —— 报告的 md/html/png
    # 通常同级，这样 `![](x.png)` 才能在 PDF 里正常显示。
    cmd = [engine, "--base-url", str(src.parent) + os.sep, str(src), str(dst)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=_TIMEOUT_SEC, check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("[pdf] 渲染超时(%ss) | path=%s", _TIMEOUT_SEC, src)
        return None
    except OSError as exc:
        logger.warning("[pdf] 渲染器无法执行 | engine=%s error=%s", engine, exc)
        return None

    if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size == 0:
        logger.warning(
            "[pdf] 渲染失败 | rc=%s path=%s stderr=%s",
            proc.returncode, src, (proc.stderr or "").strip()[:400],
        )
        return None

    logger.info("[pdf] 渲染完成 | %s -> %s (%d bytes)", src.name, dst.name, dst.stat().st_size)
    return dst


def md_to_pdf(md_path: Path | str, pdf_path: Path | str | None = None,
              *, html_renderer=None) -> Optional[Path]:
    """Markdown → PDF。需要调用方提供 ``html_renderer(md_text) -> html_text``。

    Markdown 的渲染风格必须与 ``finalize_report`` 生成的 HTML **完全一致**，
    所以这里不自己实现渲染，而是由调用方注入（避免网页版和内嵌版两套排版漂移）。

    ``html_renderer`` 为 ``None`` 时先尝试 ``markdown2``；仍不可用则返回 ``None``。
    """
    src = Path(md_path)
    if not src.is_file():
        return None

    try:
        md_text = src.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        md_text = src.read_text(encoding="utf-8", errors="replace")

    if html_renderer is not None:
        html_text = html_renderer(md_text)
    else:
        try:
            import markdown2  # type: ignore
        except ImportError:
            logger.debug("[pdf] 无 markdown2，无法自渲染 Markdown")
            return None
        html_text = markdown2.markdown(md_text, extras=["tables", "fenced-code-blocks"])

    dst = Path(pdf_path) if pdf_path else src.with_suffix(".pdf")
    tmp_html = dst.with_suffix(".src.html")
    try:
        tmp_html.write_text(html_text, encoding="utf-8")
        return html_to_pdf(tmp_html, dst)
    finally:
        tmp_html.unlink(missing_ok=True)
