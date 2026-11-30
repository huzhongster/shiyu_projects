# -*- coding: utf-8 -*-
"""routes.chat_portal_routes — 聊天门户：会话状态、附件上传、附件管理。

本模块**只做 HTTP 外壳**：解析 multipart、映射状态码、拼响应；文件系统与解析
逻辑分别在 ``core.attachments`` 与 ``core.attachment_parse``。

::

    ┌─ 上传 ─────────────────────────────────────────────────────────┐
    │ POST /api/chat/upload（multipart，字段名 files，可多文件）        │
    │   每个文件：落暂存区 → 算 sha256 → 解析（文档抽取文本/表格，图片走 │
    │   视觉模型）→ 摘要落 cc_chat_attachment；返回 file_id 供消息体引用。│
    ├─ 随消息发送 ────────────────────────────────────────────────────┤
    │ POST /chat 或 /chat/stream 请求体 attachments: [file_id, ...]     │
    │   服务端把文件从暂存区移入 data/uploads/{thread_id}/ 并把解析摘要   │
    │   注入 HumanMessage（另附指令：shell 用相对路径、文件工具用 /data/…）│
    ├─ 文件管理 ──────────────────────────────────────────────────────┤
    │ GET    /api/chat/files/{file_id}   查询单个上传文件信息            │
    │ DELETE /api/chat/files/{file_id}   移除尚未发送的暂存文件          │
    ├─ 状态 ──────────────────────────────────────────────────────────┤
    │ GET    /api/portal/status          模型 / 技能数 / 版本 / 存储现状 │
    └─────────────────────────────────────────────────────────────────┘

与源项目的差异
--------------
1. **无鉴权**：没有 ``_require_user``，也就没有 401/403。删附件不再校验属主。
2. **状态不再靠 server.py 回填**：直接读 ``config/llm_config.json`` 与 ``skills/``
   目录，随取随用、不会忘。
3. **``file_id`` 不带用户后缀**。
4. **限额随状态接口下发**：前端不用再硬编码 ``maxImages`` / ``maxDocs`` / ``maxFiles`` /
   ``maxMb``，也不必为此新增一个 HTTP 端点（少一个端点就少一条 openapi 冒烟用例）。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from core import attachment_parse as ap
from core import attachments as att
from core.paths import CONFIG_DIR, SKILL_BASE_DIR

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["聊天门户"])

# ── 对外基础 URL ──
# 产物下载链接的 host 来源。request.base_url 取自请求 Host 头，经反向代理或
# 端口转发时会解析成 127.0.0.1，用户浏览器打不开。部署时固定
# export PUBLIC_BASE_URL=http://<公网IP>:<端口> 即可。
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")


def get_public_base_url(request: Request) -> str:
    """解析对外可访问的基础 URL（无尾斜杠）。

    优先级：``PUBLIC_BASE_URL`` 环境变量 > ``X-Forwarded-*`` 头 > ``request.base_url``。
    """
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    xf_host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    if xf_host:
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or "http"
        return f"{proto}://{xf_host}"
    return str(request.base_url).rstrip("/")


# ============================================================
# 状态
# ============================================================

def _model_name() -> Optional[str]:
    """从 ``config/llm_config.json`` 读模型名。读不到就返回 None，不编造。"""
    path = (CONFIG_DIR if isinstance(CONFIG_DIR, Path) else Path(CONFIG_DIR)) / "llm_config.json"
    try:
        with open(path, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("model")
    except (OSError, json.JSONDecodeError):
        return None


def _skills_count() -> int:
    """``skills/`` 下的业务技能数（``cc-`` 前缀目录，不含 ``_shared``）。"""
    try:
        base = Path(SKILL_BASE_DIR)
        return sum(1 for p in base.iterdir() if p.is_dir() and p.name.startswith("cc-"))
    except OSError:
        return 0


@router.get("/portal/status", summary="聊天门户状态")
async def portal_status() -> Dict[str, Any]:
    """前端初始化时调用：确认服务可用、展示模型/技能数/版本、取上传限额。

    同时回显附件存储现状（``storage``），排障时不用另外 curl 一个接口。
    """
    return {
        "status": "ok",
        "service": "Changcheng Diecast Agent",
        "model": _model_name(),
        "skills_count": _skills_count(),
        "version": os.environ.get("CC_VERSION", "1.0.0"),
        "auth": "disabled",
        "storage": att.describe(),
        "limits": att.public_limits(),
    }


# ============================================================
# 上传
# ============================================================

def _public_file(dto: Dict[str, Any], base_url: str) -> Dict[str, Any]:
    """DTO + 兼容旧字段（``size`` / ``path`` / ``url``）。

    ``path`` 是相对项目根的存储路径（如 ``data/uploads/tmp/xxx_报告.csv``）。
    前端下载必须靠它：``url`` 里的 host 取自请求头，经开发代理（changeOrigin）
    会变成 127.0.0.1，远程浏览器打不开；而且 url 里是 URL 编码 + 暂存期文件名
    带 file_id 前缀，直接当保存文件名会得到一串乱码。
    """
    rel = str(dto.get("path") or "")
    return {
        **dto,
        "size": int(dto.get("size") or 0),
        "url": att.download_url(base_url, rel) if rel else "",
    }


@router.post("/chat/upload", summary="上传聊天附件")
async def chat_upload(
    request: Request,
    files: List[UploadFile] = File(...),
    thread_id: Optional[str] = Form(None),
) -> Dict[str, Any]:
    """上传聊天附件（multipart/form-data，字段名 ``files``，可多文件）。

    - 单文件上限：文档 50MB / 图片 10MB（``conf/attachment_limits.json`` 可调）；
    - **数量按类型分别限额**：图片与文档各自独立计数（默认各 5），
      因此一次可以同时传多张图片 + 多个文档；``max_files`` 只是总量兜底；
    - 后缀白名单见 ``core.attachments.ALLOWED_UPLOAD_EXTS``；
    - 上传即解析：文档抽文本+表格（docx 内嵌图片也会读成文字），
      图片走视觉模型读成文字，摘要落库；
    - **部分失败不整体失败**：合法文件正常落盘，非法/超额文件进 ``failures``；
    - ``thread_id`` 可选：带上则同会话内同内容文件自动去重（复用旧记录）。
    """
    if not files:
        raise HTTPException(status_code=400, detail="未收到任何文件（multipart 字段名应为 files）")

    cfg = att.limits()
    max_images = int(cfg.get("max_images") or att.MAX_IMAGES_PER_UPLOAD)
    max_docs = int(cfg.get("max_docs") or att.MAX_DOCS_PER_UPLOAD)
    max_files = int(cfg.get("max_files") or att.MAX_FILES_PER_UPLOAD)
    base_url = get_public_base_url(request)
    saved: List[Dict[str, Any]] = []
    failures: List[Dict[str, Any]] = []

    # 按类型分别计数：图片和文档互不挤占名额，多出的进 failures 而不是整批失败
    accepted: List[UploadFile] = []
    counted = {"image": 0, "document": 0}
    for uf in files:
        raw_name = uf.filename or ""
        try:
            _safe_name, ext = att.validate_name(raw_name)
        except ValueError as exc:
            failures.append({"name": raw_name, "reason": str(exc)})
            continue
        kind = att.kind_of(ext)
        cap = max_images if kind == "image" else max_docs
        if counted[kind] >= cap:
            label = "张图片" if kind == "image" else "个文档"
            failures.append({
                "name": raw_name,
                "reason": f"单次最多上传 {cap} {label}",
            })
            continue
        if len(accepted) >= max_files:
            failures.append({
                "name": raw_name,
                "reason": f"单次最多上传 {max_files} 个文件",
            })
            continue
        counted[kind] += 1
        accepted.append(uf)
    files = accepted

    for uf in files:
        raw_name = uf.filename or ""
        try:
            dto = await ap.ingest(thread_id, raw_name, uf)
        except ValueError as exc:
            failures.append({"name": raw_name, "reason": str(exc)})
            continue
        except att.UploadTooLarge:
            kind = att.kind_of(Path(raw_name).suffix.lower())
            limit_mb = att.max_bytes(kind) // (1024 * 1024)
            failures.append({
                "name": raw_name,
                "reason": f"超过单文件 {limit_mb}MB 限制",
            })
            continue
        except att.StoreUnavailable as exc:
            failures.append({"name": raw_name, "reason": str(exc)})
            continue
        except Exception as exc:  # noqa: BLE001 - 单个文件失败不该打断整批
            logger.warning("附件保存失败 | name=%s error=%s: %s",
                           raw_name, type(exc).__name__, exc)
            failures.append({"name": raw_name, "reason": f"保存失败: {exc}"})
            continue

        saved.append(_public_file(dto, base_url))
        logger.info(
            "附件已上传 | file_id=%s name=%s size=%d kind=%s parse=%s",
            dto.get("file_id"), dto.get("name"), dto.get("size") or 0,
            dto.get("kind"), dto.get("parseStatus"),
        )

    return {
        "success": True,
        "files": saved,
        "failures": failures,
        "limits": att.public_limits(cfg),
    }


# ============================================================
# 附件查询 / 移除
# ============================================================

@router.get("/chat/files/{file_id}", summary="查询上传文件信息")
async def chat_file_info(file_id: str, request: Request) -> Dict[str, Any]:
    """返回单个上传文件的元信息、解析摘要与下载链接。"""
    try:
        row = att.get_row(file_id)
    except att.StoreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if not row:
        raise HTTPException(status_code=404, detail="文件不存在或已被移除")

    dto = ap.to_dto(row) or {}
    base_url = get_public_base_url(request)
    return {
        "success": True,
        "file_id": file_id,
        **_public_file(dto, base_url),
    }


@router.delete("/chat/files/{file_id}", summary="移除暂存附件")
async def chat_file_delete(file_id: str) -> Dict[str, Any]:
    """移除**尚未**随消息发送的暂存文件（发送后的随会话删除清理）。"""
    try:
        att.drop_staged(file_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="文件不存在或已被移除")
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except att.StoreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    logger.info("附件已移除 | file_id=%s", file_id)
    return {"success": True, "file_id": file_id, "message": "已移除"}


# ============================================================
# 附加信息
# ============================================================

@router.get("/portal/storage", summary="附件存储现状")
async def portal_storage() -> Dict[str, Any]:
    """附件存储现状（记录数、暂存/已发送/已解析计数、白名单、单文件上限）。"""
    return {"success": True, **att.describe()}
