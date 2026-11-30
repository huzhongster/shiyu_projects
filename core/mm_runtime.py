# -*- coding: utf-8 -*-
"""core.mm_runtime —— 图片与扫描件的多模态理解（「图片 → 文本」桥）。

## 为什么必须单独调一次模型

主 Agent 走的是文本对话链路，图片 block 会被忽略或直接报错。正确做法是
**在进入 Agent 之前**先用一次独立的视觉调用把图片读成文字，再把这段文字
当普通文本内联进 HumanMessage —— 主链路保持纯文本，既不改运行时，也不
影响工具调用与 SSE 帧格式。

扫描件 PDF 同理：``doc_parse`` 只能抽文字层，没有文字层的页交给本模块用
``pypdfium2`` 渲染成 PNG，再逐页走视觉模型。

## 配置

``config/llm_config.json`` 的 ``multimodal`` 段；缺省全部继承主 LLM
（同一 OpenAI 兼容端点、同一 key）。环境变量优先级最高::

    MM_ENABLED=0            关闭视觉（图片降级为「元数据 + 未解析」）
    MM_MODEL=xxx
    MM_BASE_URL=https://...
    MM_API_KEY=sk-...

## 失败语义

视觉调用可能因为模型不支持图片、超时、鉴权失败而报错。这里**不抛异常**，
返回 ``{"ok": False, "error": "..."}``，由调用方在 Prompt 里写明
「（图片解析失败：原因）」。降级后用户依然能提问，只是答复里不会引用图片内容。
"""
from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from core.config_manager import get_llm_config

logger = logging.getLogger("mes.mm")

__all__ = [
    "mm_config",
    "mm_enabled",
    "describe_image",
    "describe_pdf_pages",
    "clear_cache",
    "PROMPT",
]

#: 视觉调用的固定提问模板（与用户问题解耦：先用「通用读图」拿事实，
#: 再让主 Agent 结合用户问题做推理，避免图片描述被提问带偏）。
PROMPT = """你是动力电池 MES 的质量分析助手，请仔细阅读这张图片，输出中文要点，严格按以下四段（没有内容就写「无」）：

1. 图片类型：是现场照片、检测报告截图、控制图/趋势图、表格截图、还是示意图？
2. 可见文字与数字：逐条列出你能看清的标题、字段名、数值、单位、编号（看不清的标注「模糊」）。
3. 图表/表格结构：如果是图表，说明横纵轴含义、量程、曲线走势与异常点；如果是表格，说明列名与行数。
4. 与质量相关的疑点：超差、判异、报警、异常趋势、缺失项等。

只描述图片里**确实存在**的信息，不要推测数据来源，不要编造数值。"""

_FORMAT_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
}

#: 图片理解结果缓存：同一张图在一次会话里可能被追问多次，重复计费没有必要。
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_MAX = 128
_CACHE_TTL = 1800.0
_LOCK = threading.RLock()

#: 单页 PDF 渲染 DPI。150 足够看清表格文字，再高只是把 base64 撑大。
_PDF_DPI = 150


def _coerce_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("0", "false", "no", "off", "")


def _first_env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return ""


def mm_config() -> dict[str, Any]:
    """读 ``multimodal`` 配置：缺省继承主 LLM，环境变量优先。"""
    main = get_llm_config()
    mm: dict[str, Any] = {}
    raw_mm = main.get("multimodal")
    if isinstance(raw_mm, dict):
        mm = dict(raw_mm)
    elif isinstance(raw_mm, str):
        # 兼容 "multimodal": {"enabled": "0"} 这种手工写法的极端情况
        mm = {"enabled": raw_mm}

    cfg = {
        "enabled": _coerce_bool(mm.get("enabled"), True),
        "model": str(mm.get("model") or main.get("model") or ""),
        "base_url": str(mm.get("base_url") or main.get("base_url") or ""),
        "api_key": str(mm.get("api_key") or main.get("api_key") or ""),
        "timeout_s": float(mm.get("timeout_s") or 60),
        "max_tokens": int(mm.get("max_tokens") or 800),
        "max_image_mb": float(mm.get("max_image_mb") or 10),
        "pdf_vision_pages": int(mm.get("pdf_vision_pages") or 3),
        "pdf_vision_dpi": int(mm.get("pdf_vision_dpi") or _PDF_DPI),
        "disable_thinking": _coerce_bool(mm.get("disable_thinking", True), True),
    }

    if os.environ.get("MM_ENABLED"):
        cfg["enabled"] = _coerce_bool(os.environ["MM_ENABLED"], True)
    if _first_env("MM_MODEL"):
        cfg["model"] = _first_env("MM_MODEL")
    if _first_env("MM_BASE_URL"):
        cfg["base_url"] = _first_env("MM_BASE_URL")
    if _first_env("MM_API_KEY"):
        cfg["api_key"] = _first_env("MM_API_KEY")
    if not cfg["api_key"]:
        cfg["api_key"] = _first_env("LLM_API_KEY", "DEEPSEEK_API_KEY")
    return cfg


def mm_enabled() -> bool:
    cfg = mm_config()
    return bool(cfg["enabled"] and cfg["api_key"] and cfg["model"])


def clear_cache() -> int:
    with _LOCK:
        n = len(_CACHE)
        _CACHE.clear()
        return n


def _cache_get(key: str) -> dict[str, Any] | None:
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        expire, value = hit
        if expire <= now:
            _CACHE.pop(key, None)
            return None
        return value


def _cache_put(key: str, value: dict[str, Any]) -> None:
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)), None)
        _CACHE[key] = (time.monotonic() + _CACHE_TTL, value)


def _mime_of(ext: str) -> str:
    return _FORMAT_MIME.get(str(ext or "").lower(), "image/png")


def _prepare_image(raw: bytes, mime: str, cfg: dict[str, Any]) -> tuple[bytes, str, str | None]:
    """把图片压到可接受的大小（有 Pillow 才做，没有就原样发）。返回 (bytes, mime, warning)。"""
    max_bytes = int(float(cfg.get("max_image_mb") or 10) * 1024 * 1024)
    if len(raw) <= max_bytes:
        return raw, mime, None
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return raw, mime, "图片超过大小上限且服务端未安装 Pillow，无法压缩"

    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        # 长边压到 2000px：视觉模型对 2000px 以内的表格截图足够，再大只是多花 token
        limit = 2000
        if max(image.size) > limit:
            ratio = limit / float(max(image.size))
            image = image.resize(
                (max(1, int(image.width * ratio)), max(1, int(image.height * ratio))),
                Image.LANCZOS,
            )
        out = io.BytesIO()
        fmt = "PNG" if mime == "image/png" else "JPEG"
        if fmt == "JPEG":
            image.save(out, format=fmt, quality=88, optimize=True)
            mime = "image/jpeg"
        else:
            image.save(out, format=fmt, optimize=True)
        return out.getvalue(), mime, None
    except Exception as exc:  # noqa: BLE001 - 压缩失败就发原图
        logger.debug("[mm] 图片压缩失败：%s", exc)
        return raw, mime, None


def _message_text(response: Any) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                text = block.get("text") or block.get("content")
                if text:
                    parts.append(str(text))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts).strip()
    return str(content or "").strip()


def _describe_bytes(
    raw: bytes,
    *,
    mime: str,
    key_extra: str,
    question: str,
    timeout_s: float | None,
) -> dict[str, Any]:
    """内部统一入口：bytes + mime → 视觉描述。"""
    t0 = time.monotonic()
    cfg = mm_config()
    result: dict[str, Any] = {
        "ok": False,
        "text": "",
        "model": cfg["model"],
        "cached": False,
        "elapsed_ms": 0.0,
        "error": None,
        "warning": None,
    }
    if not cfg["enabled"]:
        result["error"] = "多模态能力未启用（multimodal.enabled=false / MM_ENABLED=0）"
        return result
    if not cfg["api_key"]:
        result["error"] = "未配置视觉模型密钥（MM_API_KEY / LLM_API_KEY）"
        return result
    if not cfg["model"]:
        result["error"] = "未配置视觉模型（multimodal.model / MM_MODEL）"
        return result

    raw, mime, warning = _prepare_image(raw, mime, cfg)
    result["warning"] = warning
    digest = hashlib.sha256(raw).hexdigest()
    key = f"{digest}:{hashlib.sha256((key_extra or '').encode('utf-8')).hexdigest()[:12]}"
    cached = _cache_get(key)
    if cached:
        out = dict(cached)
        out["cached"] = True
        out["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 2)
        return out

    try:
        from langchain_core.messages import HumanMessage  # 惰性导入
        from langchain_openai import ChatOpenAI
    except ImportError as exc:  # pragma: no cover - 依赖缺失
        result["error"] = f"缺少 langchain-openai 依赖：{exc}"
        return result

    extra_body: dict[str, Any] = {}
    if cfg["disable_thinking"]:
        extra_body["thinking"] = {"type": "disabled"}

    data_url = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    try:
        llm = ChatOpenAI(
            model=cfg["model"],
            api_key=cfg["api_key"],
            base_url=cfg["base_url"] or None,
            temperature=0.1,
            max_tokens=int(cfg["max_tokens"]),
            timeout=float(timeout_s or cfg["timeout_s"]),
            max_retries=1,
            extra_body=extra_body or None,
        )
        message = HumanMessage(
            content=[
                {"type": "text", "text": PROMPT},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]
        )
        response = llm.invoke([message])
    except Exception as exc:  # noqa: BLE001 - 视觉调用失败一律降级
        result["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        result["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 2)
        logger.warning("[mm.describe] 失败 | %s | %s", key_extra, result["error"])
        return result

    text = _message_text(response)
    if not text:
        result["error"] = "视觉模型返回空内容"
        result["elapsed_ms"] = round((time.monotonic() - t0) * 1000, 2)
        return result

    out = {
        "ok": True,
        "text": text,
        "model": cfg["model"],
        "cached": False,
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
        "error": None,
        "warning": warning,
    }
    _cache_put(key, out)
    logger.info("[mm.describe] ok | %s | %s | %.0fms", key_extra, cfg["model"], out["elapsed_ms"])
    return out


def describe_image(
    path: Path | str | bytes,
    *,
    question: str = "",
    ext: str = "",
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """把一张图片读成结构化中文说明。

    Args:
        path: 图片绝对路径或原始字节（调用方已做过白名单校验）。
        question: 用户本轮问题（只参与缓存键，图片描述本身走通用模板）。
        ext: 后缀（缺省取 ``path.suffix``；字节输入建议显式传）。

    Returns:
        ``{"ok": bool, "text": str, "model": str, "cached": bool,
        "elapsed_ms": float, "error": str|None, "warning": str|None}``
    """
    if isinstance(path, (bytes, bytearray)):
        raw = bytes(path)
        suffix = str(ext or ".png").lower()
        name = "image" + suffix
    else:
        p = Path(path)
        name = p.name
        suffix = str(ext or p.suffix or ".png").lower()
        try:
            raw = p.read_bytes()
        except OSError as exc:
            return {
                "ok": False, "text": "", "model": mm_config()["model"],
                "cached": False, "elapsed_ms": 0.0,
                "error": f"图片读取失败：{type(exc).__name__}", "warning": None,
            }
    out = _describe_bytes(
        raw,
        mime=_mime_of(suffix),
        key_extra=name,
        question=question,
        timeout_s=timeout_s,
    )
    out["name"] = name
    return out


def _render_pdf_page(pdf_path: Path, page_no: int, dpi: int) -> bytes:
    """第 ``page_no`` 页（1 开始）→ PNG bytes。"""
    import pypdfium2 as pdfium  # type: ignore

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        page = pdf[page_no - 1]
        bitmap = page.render(scale=max(1.0, dpi / 72.0))
        image = bitmap.to_pil()
        out = io.BytesIO()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        image.save(out, format="PNG", optimize=True)
        return out.getvalue()
    finally:
        try:
            pdf.close()
        except Exception:  # noqa: BLE001  # pragma: no cover
            pass


def describe_pdf_pages(
    path: Path | str,
    pages: Iterable[int],
    *,
    question: str = "",
    max_pages: int = 3,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """把没有文字层的 PDF 页渲染成图片并调用视觉模型。

    Returns:
        ``{"ok": bool, "text": str, "pages": [{"page","ok","text","error"}],
        "warnings": [str], "error": str|None}``
    """
    p = Path(path)
    cfg = mm_config()
    all_pages = [int(x) for x in pages if int(x) > 0]
    page_list = all_pages[: max(0, int(max_pages or 0))]
    out: dict[str, Any] = {
        "ok": False, "text": "", "pages": [], "warnings": [], "error": None,
    }
    if not page_list:
        out["error"] = "没有需要识别的扫描页"
        return out
    if not cfg["enabled"] or not cfg["api_key"]:
        out["error"] = "多模态能力未启用，扫描页未识别"
        return out

    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        out["error"] = "缺少 pypdfium2 依赖，无法渲染扫描页"
        return out

    dpi = int(cfg.get("pdf_vision_dpi") or _PDF_DPI)
    chunks: list[str] = []
    for index, page_no in enumerate(page_list):
        try:
            raw = _render_pdf_page(p, page_no, dpi)
        except Exception as exc:  # noqa: BLE001
            message = f"第 {page_no} 页渲染失败：{type(exc).__name__}: {exc}"
            out["warnings"].append(message)
            out["pages"].append({"page": page_no, "ok": False, "text": "", "error": message})
            continue
        result = _describe_bytes(
            raw,
            mime="image/png",
            key_extra=f"{p.name}#page={page_no}",
            question=question,
            timeout_s=timeout_s,
        )
        out["pages"].append({
            "page": page_no,
            "ok": bool(result.get("ok")),
            "text": str(result.get("text") or ""),
            "error": result.get("error"),
        })
        if result.get("ok"):
            chunks.append(f"### 第 {page_no} 页（视觉识别）\n{result['text']}")
        elif index == 0:
            # 第一页就失败，通常是配置/鉴权/模型不支持，没必要逐页重试
            out["error"] = str(result.get("error") or "视觉模型调用失败")
            break
        else:
            out["warnings"].append(
                f"第 {page_no} 页视觉识别失败：{result.get('error') or '未知原因'}"
            )

    out["text"] = "\n\n".join(chunks).strip()
    out["ok"] = bool(out["text"])
    if len(page_list) < len(all_pages):
        out["warnings"].append(
            f"扫描页较多，仅识别前 {len(page_list)} 页（multimodal.pdf_vision_pages 可调）"
        )
    return out
