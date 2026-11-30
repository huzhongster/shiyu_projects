# -*- coding: utf-8 -*-
"""core.attachments — 聊天附件的暂存、归属、迁移与清理。

为什么要单独抽一层
------------------
源项目把 ``resolve_attachments()`` 放在 ``routes/chat_portal_routes.py`` 里，
而 ``core/artifacts.py`` 又要调它 —— 于是 ``core`` 反向 import ``routes``，
形成 ``core → routes → core`` 环。分层倒挂的直接后果是：单独 import
``core.artifacts`` 会连带拉起整个 FastAPI 路由层，测试和脚本都没法用。

本项目把**文件系统语义**（暂存区→会话目录、路径清洗、清理）沉到 ``core.attachments``，
``routes.chat_portal_routes`` 只负责 HTTP 外壳（multipart 解析、状态码）。
依赖方向固定为 ``routes → core``，单向量。元信息读写交给
:mod:`core.attachment_repo`（表 ``cc_chat_attachment``），本模块不写 SQL。

目录约定
--------
::

    data/uploads/
      ├── index.json                 **历史遗留**（已迁表，仅迁移脚本读取）
      ├── tmp/{file_id}_{name}       暂存区：会话可能还没创建就先落盘
      └── {thread_id}/{name}         会话目录：随消息发送后移入

``data/uploads`` 已在 ``core.paths.DOWNLOAD_ROOTS`` 白名单内，
会话目录里的附件可直接通过 ``/download`` 下载与预览。

与源项目的差异
--------------
1. **无鉴权**：本项目不做登录，``file_id`` 不再带 ``-{user_id}`` 尾段；
   ``resolve_attachments()`` 仍保留 ``user_id`` 形参（默认 ``None``）以便
   将来接入鉴权时不必改调用方，但当前不做属主校验。
2. **``file_id`` 只由 uuid 组成**：源项目的 ``{uuid12}-{user_id}`` 是为了从
   id 反查属主；没有用户体系时这个后缀只会带来歧义。
3. **元信息落 MySQL**（``cc_chat_attachment``），不再读 ``index.json`` ——
   解析摘要（``summary``）要跟着历史会话一起被查询/回放，JSON 文件没法支撑；
   旧 ``index.json`` 由 ``tools/migrate_upload_index.py`` 一次性导入。
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from core import attachment_repo as repo
from core.paths import PROJECT_ROOT, UPLOAD_DIR

logger = logging.getLogger(__name__)

# ── 目录 ──
UPLOAD_ROOT: Path = UPLOAD_DIR
UPLOAD_TMP_DIR: Path = UPLOAD_ROOT / "tmp"
#: 历史遗留索引（只读，供迁移脚本与 ``describe()`` 提示用）
UPLOAD_INDEX_FILE: Path = UPLOAD_ROOT / "index.json"

# ── 上传约束 ──
# 聊天附件要么作为技能脚本的输入（数据类），要么供解析（文档类）。
# 刻意不收 .py / .sh / .zip：技能脚本自己会读数据文件，不需要执行用户代码。
ALLOWED_UPLOAD_EXTS = {
    ".md", ".pdf", ".png", ".jpg", ".jpeg", ".csv", ".xlsx",
    ".log", ".txt", ".html", ".json", ".docx",
}
MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 单文件 50MB
#: 单次请求最多上传几张图片 / 几个文档（**按类型分别计数**，超出部分进 failures，
#: 不整批失败）。两者独立，因此一次可以同时传 5 张图 + 5 个文档。
MAX_IMAGES_PER_UPLOAD = 5
MAX_DOCS_PER_UPLOAD = 5
#: 单次请求的兜底总闸（默认取两者之和，仅防止一次请求塞进几百个文件）
MAX_FILES_PER_UPLOAD = MAX_IMAGES_PER_UPLOAD + MAX_DOCS_PER_UPLOAD

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}

MIME_TYPES: Dict[str, str] = {
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
}

STATUS_TMP = "tmp"      # 暂存，尚未随消息发送
STATUS_SENT = "sent"    # 已随消息发送，位于某个会话目录

_CHUNK = 1024 * 1024


class UploadTooLarge(Exception):
    """单文件超过大小限制。由调用方（路由层）转成 413/400。"""


class StoreUnavailable(Exception):
    """归档库不可用（连接失败 / SQL 报错）。路由层据此给出可读提示。"""


# ============================================================
# 基础工具
# ============================================================

def ensure_dirs() -> None:
    UPLOAD_TMP_DIR.mkdir(parents=True, exist_ok=True)


def new_file_id() -> str:
    """12 位十六进制随机 id。足够短（URL 友好）、足够长（不撞）。"""
    return uuid.uuid4().hex[:12]


def download_url(base_url: str, rel_posix: str) -> str:
    return f"{base_url}/download?filename={quote(rel_posix)}"


def _rel(path: Path) -> str:
    return path.relative_to(PROJECT_ROOT).as_posix()


def kind_of(ext: str) -> str:
    """``.png`` → ``image``，其余 → ``document``。"""
    return "image" if str(ext or "").lower() in IMAGE_EXTS else "document"


def mime_of(ext: str) -> str:
    return MIME_TYPES.get(str(ext or "").lower(), "application/octet-stream")


def sha256_of(path: Path) -> str:
    """整文件 sha256（解析缓存与同会话去重都用它）。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(_CHUNK), b""):
                h.update(chunk)
    except OSError as exc:
        logger.warning("附件哈希计算失败 | path=%s error=%s", path, exc)
        return ""
    return h.hexdigest()


def cleanup_conversation_dirs(thread_id: str) -> List[str]:
    """会话删除后清理其专属目录（产物 + 附件），best-effort。

    只删 ``log/output/{thread_id}/`` 与 ``data/uploads/{thread_id}/`` 两个
    **会话专属**目录，不碰 ``tmp/`` 与历史 ``index.json``（其他会话仍在用）。

    Returns:
        实际被删除的目录列表（用于回显）。
    """
    removed: List[str] = []
    for base in (
        PROJECT_ROOT / "log" / "output" / thread_id,
        UPLOAD_ROOT / thread_id,
    ):
        try:
            if base.exists():
                shutil.rmtree(base, ignore_errors=True)
                removed.append(str(base))
                logger.info("会话目录已清理 | dir=%s", base)
        except Exception as exc:  # noqa: BLE001
            logger.warning("会话目录清理失败 | dir=%s error=%s", base, exc)
    return removed


# ============================================================
# 限额
# ============================================================

def limits() -> Dict[str, Any]:
    """上传/解析限额（``conf/attachment_limits.json``，缺失用内置默认值）。

    刻意**不做 ttl_cache**：配置文件改完重启即生效，而每请求读一个 1KB JSON
    的成本可以忽略；缓存反而制造「改了不生效」的困惑。
    """
    from core.paths import CONF_DIR

    defaults: Dict[str, Any] = {
        "max_images": MAX_IMAGES_PER_UPLOAD,
        "max_docs": MAX_DOCS_PER_UPLOAD,
        "max_files": MAX_FILES_PER_UPLOAD,
        "max_mb": MAX_UPLOAD_SIZE // (1024 * 1024),
        "max_image_mb": 10,
        "inline_chars": 6000,
        "inline_total_chars": 12000,
        "inline_table_rows": 20,
        "inline_sheets": 3,
        # docx 内嵌图片：最多解析多少张、单张说明保留多少字、小于多少字节视为图标跳过
        "max_doc_images": 10,
        "doc_image_chars": 500,
        "doc_image_min_bytes": 2048,
        "parse_timeout_s": 30,
        "mm_timeout_s": 60,
        "recent_context": True,
        "recent_context_chars": 800,
        "recent_context_hours": 2,
        "ttl_days": 7,
    }
    cfg = dict(defaults)
    path = Path(CONF_DIR) / "attachment_limits.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, value in raw.items():
                if not str(key).startswith("_"):
                    cfg[key] = value
    except FileNotFoundError:
        logger.debug("附件限额配置不存在：%s（使用内置默认值）", path)
    except (OSError, ValueError) as exc:  # noqa: BLE001
        logger.warning("附件限额配置解析失败：%s | %s（使用内置默认值）", path, exc)
    return cfg


def max_bytes(kind: str = "document") -> int:
    cfg = limits()
    mb = cfg.get("max_image_mb") if kind == "image" else cfg.get("max_mb")
    try:
        return int(float(mb) * 1024 * 1024)
    except (TypeError, ValueError):
        return MAX_UPLOAD_SIZE


def public_limits(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """暴露给前端的限额（不含服务端路径等内部信息）。"""
    cfg = cfg or limits()
    return {
        "maxImages": int(cfg.get("max_images") or MAX_IMAGES_PER_UPLOAD),
        "maxDocs": int(cfg.get("max_docs") or MAX_DOCS_PER_UPLOAD),
        "maxFiles": int(cfg.get("max_files") or MAX_FILES_PER_UPLOAD),
        "maxMb": float(cfg.get("max_mb") or 50),
        "maxImageMb": float(cfg.get("max_image_mb") or 10),
        "allowedExts": sorted(ALLOWED_UPLOAD_EXTS),
    }


# ============================================================
# 暂存
# ============================================================

def validate_name(name: str) -> Tuple[str, str]:
    """校验上传文件名，返回 ``(safe_name, ext)``。

    只取 basename（去掉 ``../`` 之类路径成分），并且：
    文件名非空、不以 ``.`` 开头（避免生成隐藏文件）、后缀在白名单内。

    Raises:
        ValueError: 上述任一条件不满足。
    """
    safe_name = Path(name or "").name          # 去掉任何路径成分（../ 攻击面）
    ext = Path(safe_name).suffix.lower()
    if not safe_name or safe_name.startswith("."):
        raise ValueError("非法文件名")
    if ext not in ALLOWED_UPLOAD_EXTS:
        raise ValueError(f"不支持的文件类型: {ext or '(无后缀)'}")
    return safe_name, ext


def staged_path(file_id: str, safe_name: str) -> Path:
    """暂存区物理路径。``{file_id}_{name}`` 前缀保证同名文件不互相覆盖。"""
    return UPLOAD_TMP_DIR / f"{file_id}_{safe_name}"


def build_meta(
    file_id: str,
    safe_name: str,
    ext: str,
    size: int,
    dest: Path,
    *,
    sha256: str = "",
) -> Dict[str, Any]:
    """构造用于写入 ``cc_chat_attachment`` 的行字典。"""
    return {
        "file_id": file_id,
        "thread_id": None,
        "name": safe_name,
        "ext": ext,
        "kind": kind_of(ext),
        "mime": mime_of(ext),
        "bytes": size,
        "sha256": sha256 or None,
        "stored_path": _rel(dest),
        "status": STATUS_TMP,
    }


def record(row: Dict[str, Any]) -> Dict[str, Any]:
    """把 :func:`build_meta` 的结果落表，返回带 ``created_at`` 的行。

    Raises:
        StoreUnavailable: 归档库不可用。
    """
    try:
        repo.insert(row)
        return repo.get(str(row.get("file_id"))) or row
    except Exception as exc:  # noqa: BLE001
        raise StoreUnavailable(f"归档库不可用：{type(exc).__name__}: {exc}") from exc


def stage_file(name: str, stream_reader) -> Dict[str, Any]:
    """把一个**同步**上传流写入暂存区并落表（脚本/测试用）。

    ``stream_reader`` 是无参可调用对象，返回 ``bytes`` 块（``b""`` 表示结束）。
    HTTP 路由里 ``UploadFile.read`` 是协程，无法直接用这个函数 —— 路由自己按块
    写盘，再调 :func:`validate_name` + :func:`build_meta` + :func:`record`，
    语义与本函数一致。

    Raises:
        ValueError: 文件名非法 / 后缀不在白名单。
        UploadTooLarge: 超过 ``MAX_UPLOAD_SIZE``。
        StoreUnavailable: 归档库不可用。
    """
    safe_name, ext = validate_name(name)
    ensure_dirs()
    file_id = new_file_id()
    dest = staged_path(file_id, safe_name)
    size = 0
    digest = hashlib.sha256()
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = stream_reader()
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_SIZE:
                    raise UploadTooLarge(safe_name)
                digest.update(chunk)
                out.write(chunk)
    except UploadTooLarge:
        dest.unlink(missing_ok=True)
        raise
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    meta = build_meta(file_id, safe_name, ext, size, dest, sha256=digest.hexdigest())
    return record(meta)


# ============================================================
# 查询
# ============================================================

def get_row(file_id: str) -> Optional[Dict[str, Any]]:
    """取一行（不存在返回 ``None``）。库不可用抛 :class:`StoreUnavailable`。"""
    try:
        return repo.get(str(file_id or ""))
    except Exception as exc:  # noqa: BLE001
        raise StoreUnavailable(f"归档库不可用：{type(exc).__name__}: {exc}") from exc


def list_rows(thread_id: str, *, limit: int = 50) -> List[Dict[str, Any]]:
    try:
        return repo.list_by_thread(thread_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise StoreUnavailable(f"归档库不可用：{type(exc).__name__}: {exc}") from exc


def path_of(row: Dict[str, Any]) -> Path:
    """行 → 磁盘路径，并**强制**限定在 ``data/uploads`` 内（防越权读取）。"""
    rel = str(row.get("stored_path") or "")
    candidate = (PROJECT_ROOT / rel).resolve() if rel else None
    root = UPLOAD_ROOT.resolve()
    if candidate is None or (candidate != root and root not in candidate.parents):
        raise ValueError(f"附件路径越界：{rel}")
    return candidate


# ============================================================
# 随消息发送：暂存区 → 会话目录
# ============================================================

def resolve_attachments(
    file_ids: List[str],
    thread_id: str,
    user_id: Optional[int] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """把附件从暂存区移入会话目录（幂等），返回 ``(resolved, errors)``。

    三种情形：

    - **首次发送**：``tmp/{fid}_{name}`` → ``{thread_id}/{name}``；
      同目录已有同名文件时加 ``{fid}-`` 前缀避免覆盖。
    - **同会话重发**：文件已就位，直接复用，不动磁盘。
    - **跨会话复用**：复制一份到当前会话目录（原文件保留，索引指向最新会话）。

    Args:
        file_ids: 请求体里的附件 id 列表。
        thread_id: 目标会话 id。
        user_id: 保留形参，当前不做属主校验（无鉴权）。

    Returns:
        ``resolved`` 元素形如::

            {"file_id", "name", "size", "kind", "ext", "mime", "sha256",
             "path":  "data/uploads/{tid}/x.csv",     # shell / 技能脚本可直接用
             "vpath": "/data/uploads/{tid}/x.csv"}    # read_file 等文件工具的虚拟路径
    """
    resolved: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    if not file_ids:
        return resolved, errors

    conv_dir = UPLOAD_ROOT / thread_id

    try:
        rows = repo.get_many([str(f) for f in file_ids if f])
    except Exception as exc:  # noqa: BLE001
        raise StoreUnavailable(f"归档库不可用：{type(exc).__name__}: {exc}") from exc
    by_id = {str(r.get("file_id")): r for r in rows}

    for fid in file_ids:
        fid = str(fid or "").strip()
        if not fid:
            continue
        meta = by_id.get(fid)
        if not meta:
            errors.append({"file_id": fid, "reason": "文件不存在或已被移除"})
            continue

        src = PROJECT_ROOT / str(meta.get("stored_path", ""))
        name = str(meta.get("name", "file"))
        status = meta.get("status")
        patch: Dict[str, Any] = {}

        if status == STATUS_TMP:
            if not src.is_file():
                errors.append({"file_id": fid, "reason": "暂存文件已丢失"})
                continue
            try:
                conv_dir.mkdir(parents=True, exist_ok=True)
                dst = conv_dir / name
                if dst.exists():
                    dst = conv_dir / f"{fid}-{name}"
                shutil.move(str(src), str(dst))
            except Exception as exc:  # noqa: BLE001
                errors.append({"file_id": fid, "reason": f"文件移动失败: {exc}"})
                continue
            patch = {"status": STATUS_SENT, "thread_id": thread_id,
                     "stored_path": _rel(dst)}
            meta.update(patch)
            logger.info("附件已移入会话目录 | file_id=%s thread_id=%s name=%s",
                        fid, thread_id, dst.name)

        elif status == STATUS_SENT and meta.get("thread_id") != thread_id:
            if not src.is_file():
                errors.append({"file_id": fid, "reason": "源文件已丢失"})
                continue
            try:
                conv_dir.mkdir(parents=True, exist_ok=True)
                dst = conv_dir / name
                shutil.copy2(str(src), str(dst))
            except Exception as exc:  # noqa: BLE001
                errors.append({"file_id": fid, "reason": f"文件复制失败: {exc}"})
                continue
            patch = {"thread_id": thread_id, "stored_path": _rel(dst)}
            meta.update(patch)
            logger.info("附件已复制到会话目录 | file_id=%s thread_id=%s name=%s",
                        fid, thread_id, dst.name)

        # 同会话重发：保持现状

        if patch:
            try:
                repo.update(fid, patch)
            except Exception as exc:  # noqa: BLE001 - 磁盘已就位，落表失败只警告
                logger.warning("附件归属写入失败 | file_id=%s error=%s", fid, exc)

        rel = str(meta.get("stored_path", ""))
        resolved.append({
            "file_id": fid,
            "name": str(meta.get("name", "")),
            "size": int(meta.get("bytes") or 0),
            "kind": str(meta.get("kind") or "document"),
            "ext": str(meta.get("ext") or ""),
            "mime": str(meta.get("mime") or "application/octet-stream"),
            "sha256": meta.get("sha256"),
            "path": rel,
            "vpath": "/" + rel,
        })

    return resolved, errors


def drop_staged(file_id: str) -> Dict[str, Any]:
    """移除尚未发送的暂存文件。发送后的文件只能随会话删除清理。

    Raises:
        KeyError: ``file_id`` 不存在。
        RuntimeError: 文件已随消息发送。
        StoreUnavailable: 归档库不可用。
    """
    meta = get_row(file_id)
    if not meta:
        raise KeyError(file_id)
    if meta.get("status") != STATUS_TMP:
        raise RuntimeError("文件已随消息发送，无法移除")
    try:
        (PROJECT_ROOT / str(meta.get("stored_path", ""))).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("附件暂存文件删除失败 | file_id=%s error=%s", file_id, exc)
    try:
        repo.delete(str(file_id))
    except Exception as exc:  # noqa: BLE001
        raise StoreUnavailable(f"归档库不可用：{type(exc).__name__}: {exc}") from exc
    return meta


def remove(file_id: str) -> bool:
    """删除任意状态的附件（记录 + 文件）；返回是否真的删掉了记录。"""
    meta = get_row(file_id)
    if not meta:
        return False
    try:
        deleted = repo.delete(str(file_id)) > 0
    except Exception as exc:  # noqa: BLE001
        raise StoreUnavailable(f"归档库不可用：{type(exc).__name__}: {exc}") from exc
    if deleted:
        try:
            (PROJECT_ROOT / str(meta.get("stored_path", ""))).unlink(missing_ok=True)
        except OSError:
            pass
    return deleted


def describe() -> Dict[str, Any]:
    """存储现状（供 ``/api/portal/status`` / ``/api/portal/storage``）。

    库不可用时**不抛异常**：这里是排障入口，库挂了更应该能打开页面看到原因。
    """
    _cfg = limits()
    out: Dict[str, Any] = {
        "store_table": repo.TABLE,
        "store_ok": False,
        "file_count": 0,
        "staged_count": 0,
        "sent_count": 0,
        "parsed_count": 0,
        "failed_count": 0,
        "allowed_exts": sorted(ALLOWED_UPLOAD_EXTS),
        "max_size_mb": MAX_UPLOAD_SIZE // (1024 * 1024),
        "max_images": int(_cfg.get("max_images") or MAX_IMAGES_PER_UPLOAD),
        "max_docs": int(_cfg.get("max_docs") or MAX_DOCS_PER_UPLOAD),
        "max_files": int(_cfg.get("max_files") or MAX_FILES_PER_UPLOAD),
        "upload_root": str(UPLOAD_ROOT),
        "legacy_index_file": str(UPLOAD_INDEX_FILE),
        "legacy_index_exists": UPLOAD_INDEX_FILE.is_file(),
        "store_error": None,
    }
    try:
        counts = repo.counts()
        out.update(
            store_ok=True,
            file_count=counts["total"],
            staged_count=counts["staged"],
            sent_count=counts["sent"],
            parsed_count=counts["ready"],
            failed_count=counts["failed"],
        )
    except Exception as exc:  # noqa: BLE001
        out["store_error"] = f"{type(exc).__name__}: {exc}"
    return out
