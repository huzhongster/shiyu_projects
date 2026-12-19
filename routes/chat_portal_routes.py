# -*- coding: utf-8 -*-
"""聊天门户路由：会话状态、聊天附件上传与文件管理。

对齐 docs/index.html 前端原型（豆包风格聊天页）的后端能力：

  ┌─ 上传 ─────────────────────────────────────────────────────────┐
  │ POST /api/chat/upload（multipart，支持多文件、XHR 进度上传）      │
  │   文件先落暂存区 data/uploads/tmp/{file_id}_{name}               │
  │   （此时会话可能尚未创建）；返回 file_id 供消息体引用。             │
  ├─ 随消息发送 ────────────────────────────────────────────────────┤
  │ POST /chat 或 /chat/stream 请求体 attachments: [file_id, ...]    │
  │   服务端将文件从暂存区移入会话目录 data/uploads/{thread_id}/{name} │
  │   并向 Agent 注入双路径指令：                                     │
  │     - shell/技能脚本相对路径 data/uploads/{tid}/{name}            │
  │     - read_file 等文件工具虚拟路径 /data/uploads/{tid}/{name}     │
  │   技能脚本可直接以该路径作为输入参数（--csv/--input 等）。          │
  ├─ 文件管理 ──────────────────────────────────────────────────────┤
  │ GET    /api/chat/files/{file_id}  查询单个上传文件信息            │
  │ DELETE /api/chat/files/{file_id}  移除尚未发送的暂存文件          │
  └─ 状态 ──────────────────────────────────────────────────────────┘
  │ GET    /api/portal/status  会话状态（模型/技能数/版本/当前用户）   │
  └─────────────────────────────────────────────────────────────────┘

设计约定：
  - 元信息索引存 data/uploads/index.json（轻量文件索引，不建数据库表）；
    file_id 形如 "{uuid12}-{user_id}"，尾部段承载属主，便于归属校验。
  - data/uploads 已在 server.py 的 DOWNLOAD_ROOTS 白名单内，
    会话目录中的附件可直接通过 /download 下载与预览。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["聊天门户"])

# ── 依赖路径注入（与其他 routes 模块保持一致）──
_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ── 对外基础 URL（产物下载/预览链接的 host 来源）──
# 背景：request.base_url 取自请求 Host 头，前端经反向代理或本机转发时
# 会解析成 http://127.0.0.1:8000，导致产物链接在用户浏览器不可达。
# 部署时在 start_monitor.sh 固定 export PUBLIC_BASE_URL=http://<公网IP>:8000
# 即可永久保持公网地址写法。
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")


def get_public_base_url(request) -> str:
    """解析对外可访问的基础 URL（无尾斜杠）。

    优先级：
      1. PUBLIC_BASE_URL 环境变量（部署固定公网地址，最稳定）；
      2. X-Forwarded-Host / X-Forwarded-Proto（反向代理透传的原始访问地址）；
      3. request.base_url（请求 Host 头，直接访问时正确）。
    """
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    xf_host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    if xf_host:
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or "http"
        return f"{proto}://{xf_host}"
    return str(request.base_url).rstrip("/")

UPLOAD_ROOT = _PROJECT_ROOT / "data" / "uploads"        # 会话上传根目录
UPLOAD_TMP_DIR = UPLOAD_ROOT / "tmp"                    # 暂存区（发送前）
UPLOAD_INDEX_FILE = UPLOAD_ROOT / "index.json"          # file_id → 元信息索引

# 上传后缀白名单：聊天附件可作为技能脚本输入（数据类）或供解析的文档类
ALLOWED_UPLOAD_EXTS = {
    ".md", ".pdf", ".png", ".jpg", ".jpeg", ".csv", ".xlsx",
    ".log", ".txt", ".html", ".json", ".docx",
}
MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 单文件 50MB

# 状态信息（由 server.py 启动时回填 model/skills_count，避免循环导入）
STATUS_INFO: dict[str, Any] = {
    "model": None,
    "version": "1.0.0",
    "skills_count": None,
}

_index_lock = threading.Lock()


class _UploadTooLarge(Exception):
    """单文件超过大小限制（内部信号）。"""


# ============================================================
# 内部工具
# ============================================================

def _ensure_dirs() -> None:
    UPLOAD_TMP_DIR.mkdir(parents=True, exist_ok=True)


def _load_index() -> dict[str, dict[str, Any]]:
    try:
        with open(UPLOAD_INDEX_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_index(index: dict[str, dict[str, Any]]) -> None:
    _ensure_dirs()
    tmp = UPLOAD_INDEX_FILE.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False)
    tmp.replace(UPLOAD_INDEX_FILE)


def _require_user(request: Request) -> dict[str, Any]:
    """解析 Bearer JWT；失败抛 401。返回 user_info 字典。"""
    from auth.jwt_handler import get_user_from_token

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="未提供有效的 Bearer Token")
    user_info = get_user_from_token(auth[7:])
    if not user_info:
        raise HTTPException(status_code=401, detail="Token 无效或已过期")
    return user_info


def _new_file_id(user_id: int) -> str:
    """file_id = {uuid12}-{user_id}：尾部段承载属主，便于归属校验。"""
    return f"{uuid.uuid4().hex[:12]}-{user_id}"


def _file_owner(file_id: str) -> int | None:
    try:
        return int(file_id.rsplit("-", 1)[1])
    except (IndexError, ValueError):
        return None


def _download_url(base_url: str, rel_posix: str) -> str:
    return f"{base_url}/download?filename={quote(rel_posix)}"


# ============================================================
# 会话状态
# ============================================================

@router.get("/portal/status")
async def portal_status(request: Request):
    """会话状态（前端初始化时调用：确认登录、展示模型/技能数/版本）。

    需携带 Bearer JWT；401 表示未登录或 Token 失效。
    """
    user = _require_user(request)
    return {
        "status": "ok",
        "service": "DeepAgent PLC",
        "model": STATUS_INFO.get("model"),
        "skills_count": STATUS_INFO.get("skills_count"),
        "version": STATUS_INFO.get("version"),
        "user": {
            "user_id": user.get("user_id"),
            "username": user.get("username"),
        },
    }


# ============================================================
# 聊天附件上传
# ============================================================

@router.post("/chat/upload")
async def chat_upload(request: Request, files: list[UploadFile] = File(...)):
    """上传聊天附件（multipart/form-data，字段名 files，可多文件）。

    - 单文件 ≤ 50MB；后缀白名单见 ALLOWED_UPLOAD_EXTS；
    - 文件先落暂存区 data/uploads/tmp/{file_id}_{name}；
    - 前端在发送消息时把返回的 file_id 放入 /chat(/stream) 请求体 attachments。
    """
    user = _require_user(request)
    user_id = int(user["user_id"])
    if not files:
        raise HTTPException(status_code=400, detail="未收到任何文件（multipart 字段名应为 files）")

    _ensure_dirs()
    base_url = get_public_base_url(request)
    saved: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    with _index_lock:
        index = _load_index()
        for uf in files:
            raw_name = uf.filename or ""
            safe_name = Path(raw_name).name  # 去掉任何路径成分
            ext = Path(safe_name).suffix.lower()
            if not safe_name or safe_name.startswith("."):
                failures.append({"name": raw_name, "reason": "非法文件名"})
                continue
            if ext not in ALLOWED_UPLOAD_EXTS:
                failures.append({
                    "name": raw_name,
                    "reason": f"不支持的文件类型: {ext or '(无后缀)'}",
                })
                continue

            file_id = _new_file_id(user_id)
            dest = UPLOAD_TMP_DIR / f"{file_id}_{safe_name}"
            size = 0
            try:
                with open(dest, "wb") as out:
                    while True:
                        chunk = await uf.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_UPLOAD_SIZE:
                            raise _UploadTooLarge(safe_name)
                        out.write(chunk)
            except _UploadTooLarge:
                dest.unlink(missing_ok=True)
                failures.append({
                    "name": raw_name,
                    "reason": f"超过单文件 {MAX_UPLOAD_SIZE // (1024 * 1024)}MB 限制",
                })
                continue
            except Exception as e:
                dest.unlink(missing_ok=True)
                failures.append({"name": raw_name, "reason": f"保存失败: {e}"})
                continue

            rel = dest.relative_to(_PROJECT_ROOT).as_posix()
            index[file_id] = {
                "name": safe_name,
                "ext": ext,
                "size": size,
                "user_id": user_id,
                "status": "tmp",       # tmp=暂存未发送 / sent=已随消息发送
                "thread_id": None,
                "path": rel,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            saved.append({
                "file_id": file_id,
                "name": safe_name,
                "ext": ext,
                "size": size,
                "url": _download_url(base_url, rel),
            })
            logger.info("附件已暂存 | user_id=%s file_id=%s name=%s size=%d",
                        user_id, file_id, safe_name, size)
        _save_index(index)

    return {
        "success": True,
        "files": saved,
        "failures": failures,
    }


# ============================================================
# 上传文件查询 / 移除
# ============================================================

@router.get("/chat/files/{file_id}")
async def chat_file_info(file_id: str, request: Request):
    """查询单个上传文件的元信息与下载链接（仅属主可见）。"""
    user = _require_user(request)
    with _index_lock:
        meta = _load_index().get(file_id)
    if not meta:
        raise HTTPException(status_code=404, detail="文件不存在或已被移除")
    if meta.get("user_id") != int(user["user_id"]):
        raise HTTPException(status_code=403, detail="无权访问该文件")
    base_url = get_public_base_url(request)
    return {
        "success": True,
        "file_id": file_id,
        **meta,
        "url": _download_url(base_url, meta.get("path", "")),
    }


@router.delete("/chat/files/{file_id}")
async def chat_file_delete(file_id: str, request: Request):
    """移除尚未随消息发送的暂存文件（发送后不可移除，随会话删除清理）。"""
    user = _require_user(request)
    with _index_lock:
        index = _load_index()
        meta = index.get(file_id)
        if not meta:
            raise HTTPException(status_code=404, detail="文件不存在或已被移除")
        if meta.get("user_id") != int(user["user_id"]):
            raise HTTPException(status_code=403, detail="无权操作该文件")
        if meta.get("status") != "tmp":
            raise HTTPException(status_code=400, detail="文件已随消息发送，无法移除")
        try:
            (_PROJECT_ROOT / meta.get("path", "")).unlink(missing_ok=True)
        except OSError as e:
            logger.warning("附件暂存文件删除失败 | file_id=%s error=%s", file_id, e)
        del index[file_id]
        _save_index(index)
    logger.info("附件已移除 | user_id=%s file_id=%s", user["user_id"], file_id)
    return {"success": True, "file_id": file_id, "message": "已移除"}


# ============================================================
# 附件随消息发送（供 server.py 调用）
# ============================================================

def resolve_attachments(
    file_ids: list[str],
    thread_id: str,
    user_id: int | None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """把附件从暂存区移入会话目录（幂等），返回 (resolved, errors)。

    - 首次发送：data/uploads/tmp/{fid}_{name} → data/uploads/{thread_id}/{name}
      （同目录已有同名文件时加 {fid}- 前缀避免覆盖）；
    - 同会话重发：直接复用已就位文件；
    - 跨会话复用：复制一份到当前会话目录（索引指向最新会话，原文件保留）。

    resolved 元素：{file_id, name, size, path, vpath}
      - path  : 相对项目根的 shell 路径（技能脚本/execute 直接可用）
      - vpath : read_file 等文件工具的虚拟路径
    """
    resolved: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    conv_dir = UPLOAD_ROOT / thread_id

    with _index_lock:
        index = _load_index()
        changed = False
        for fid in file_ids:
            meta = index.get(fid)
            if not meta:
                errors.append({"file_id": fid, "reason": "文件不存在或已被移除"})
                continue
            if user_id is not None and meta.get("user_id") != int(user_id):
                errors.append({"file_id": fid, "reason": "无权使用该文件"})
                continue

            src = _PROJECT_ROOT / meta.get("path", "")
            name = str(meta.get("name", "file"))

            if meta.get("status") == "tmp":
                if not src.is_file():
                    errors.append({"file_id": fid, "reason": "暂存文件已丢失"})
                    continue
                conv_dir.mkdir(parents=True, exist_ok=True)
                dst = conv_dir / name
                if dst.exists():
                    dst = conv_dir / f"{fid}-{name}"
                try:
                    shutil.move(str(src), str(dst))
                except Exception as e:
                    errors.append({"file_id": fid, "reason": f"文件移动失败: {e}"})
                    continue
                meta.update(status="sent", thread_id=thread_id,
                            path=dst.relative_to(_PROJECT_ROOT).as_posix())
                changed = True
                logger.info("附件已移入会话目录 | file_id=%s thread_id=%s name=%s",
                            fid, thread_id, dst.name)
            elif meta.get("status") == "sent" and meta.get("thread_id") != thread_id:
                # 跨会话复用：复制到当前会话目录
                if not src.is_file():
                    errors.append({"file_id": fid, "reason": "源文件已丢失"})
                    continue
                conv_dir.mkdir(parents=True, exist_ok=True)
                dst = conv_dir / name
                try:
                    shutil.copy2(str(src), str(dst))
                except Exception as e:
                    errors.append({"file_id": fid, "reason": f"文件复制失败: {e}"})
                    continue
                meta.update(thread_id=thread_id,
                            path=dst.relative_to(_PROJECT_ROOT).as_posix())
                changed = True
                logger.info("附件已复制到会话目录 | file_id=%s thread_id=%s name=%s",
                            fid, thread_id, dst.name)
            # 同会话重发：保持现状，直接复用

            rel = str(meta.get("path", ""))
            resolved.append({
                "file_id": fid,
                "name": str(meta.get("name", "")),
                "size": int(meta.get("size", 0)),
                "path": rel,
                "vpath": "/" + rel,
            })
        if changed:
            _save_index(index)

    return resolved, errors
