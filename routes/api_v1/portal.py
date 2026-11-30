# -*- coding: utf-8 -*-
"""``/api/v1/portal`` —— 附件上传 / 列表 / 下载 / 删除 / 限额。

## 为什么要 ``HAS_MULTIPART`` 分支

FastAPI 在**定义路由时**就会检查 multipart 依赖：只要某个端点声明了
``UploadFile`` 参数而环境里没有 ``python-multipart``，``include_router`` 阶段就抛
``RuntimeError`` —— 整个应用起不来（不是某个接口 500，是**全部** 502）。

``requirements.txt`` 里原来没有这个包，而部署环境是否装了无法在运行时确认。
所以：

* 有 → 注册真正的上传端点；
* 没有 → **同一个路径**仍注册，返回 501 并说明怎么修。

两种情况下路径都存在，``REQUIRED_ENDPOINTS`` 契约测试与前端探测都不会误判。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from core import attachment_parse, attachment_store
from core.api_errors import ApiError, ErrorCode

from .envelope import ok

try:  # pragma: no cover - 取决于部署环境
    # starlette 用 python-multipart 解析表单；新版本包名是 python_multipart，
    # 老名字 import multipart 还能用但会发 PendingDeprecationWarning，先试新名。
    try:
        import python_multipart  # noqa: F401
    except ImportError:
        import multipart  # noqa: F401

    HAS_MULTIPART = True
except ImportError:  # pragma: no cover
    HAS_MULTIPART = False

router = APIRouter(prefix="/portal", tags=["portal"])

_MEDIA_TYPES = {
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".html": "text/html",
    ".htm": "text/html",
    ".log": "text/plain",
    ".sql": "text/plain",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
}

#: HTML/HTM 永远 attachment；图片和普通文本/CSV/PDF 可 inline 预览。
_INLINE_SAFE_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
    ".csv", ".tsv", ".txt", ".md", ".json", ".log", ".sql", ".pdf",
}


def _content_disposition_type(path: Path, inline: bool) -> str:
    return "inline" if inline and path.suffix.lower() in _INLINE_SAFE_SUFFIXES else "attachment"


@router.get("/limits", summary="当前附件限额（含被拒格式的转换建议）")
def limits() -> dict[str, Any]:
    cfg = attachment_store.limits()
    return ok(
        {
            **cfg,
            "upload_root": str(attachment_store.UPLOAD_ROOT),
            "limits_file": str(attachment_store.LIMITS_PATH),
            "multipart_available": HAS_MULTIPART,
        }
    )


if HAS_MULTIPART:  # pragma: no cover - 依赖环境
    from fastapi import File, UploadFile

    async def _read_capped(upload: "UploadFile", cap: int) -> bytes:
        """分块读，超限立刻中断 —— 不会等整个文件传完/落盘后再拒绝。"""
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = await upload.read(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > cap:
                raise ApiError(
                    ErrorCode.BAD_PARAM,
                    f"文件过大：{upload.filename}（超过 {cap // (1024 * 1024)} MB）",
                    hint="先抽样再上传，或改 conf/attachment_limits.json 的 max_file_bytes",
                )
            chunks.append(chunk)
        return b"".join(chunks)

    @router.post("/upload", summary="上传对话附件（multipart，字段名 files）")
    async def upload(
        files: list[UploadFile] = File(..., description="可多选，字段名统一为 files"),
        thread_id: str = Query("default", max_length=80),
    ) -> dict[str, Any]:
        cfg = attachment_store.limits()
        if not files:
            raise ApiError(ErrorCode.BAD_PARAM, "没有收到文件", hint="字段名必须是 files")
        max_files = int(cfg.get("max_files_per_request") or 20)
        max_images = int(cfg.get("max_images_per_request") or 10)
        max_documents = int(cfg.get("max_documents_per_request") or 10)
        max_total = int(cfg.get("max_total_bytes") or 200 * 1024 * 1024)

        saved: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        total = 0
        counts = {"image": 0, "document": 0}
        accepted = 0
        quota_hint = "超出配额的文件已跳过，其余文件正常上传"

        for upload_file in files:
            name = upload_file.filename or "unnamed.txt"
            try:
                attachment_store.check_file(name, int(upload_file.size or 0) or 1)
                # 图片和文档用不同上限：一张 9MB 的现场照片不该被 5MB 的旧兜底拒掉
                kind = attachment_store.kind_of(Path(name).suffix.lower())

                # 数量配额：图片/文档分别计数，另有总数上限。超出部分进 skipped，
                # 不再像旧版那样让第 21 个文件把前 20 个也一起 400 掉。
                if accepted >= max_files:
                    skipped.append({
                        "name": name, "code": ErrorCode.BAD_PARAM,
                        "message": f"单次最多 {max_files} 个文件", "hint": quota_hint,
                    })
                    continue
                if kind == "image" and counts["image"] >= max_images:
                    skipped.append({
                        "name": name, "code": ErrorCode.BAD_PARAM,
                        "message": f"图片最多 {max_images} 张", "hint": quota_hint,
                    })
                    continue
                if kind == "document" and counts["document"] >= max_documents:
                    skipped.append({
                        "name": name, "code": ErrorCode.BAD_PARAM,
                        "message": f"文档最多 {max_documents} 个", "hint": quota_hint,
                    })
                    continue

                cap_key = "max_image_bytes" if kind == "image" else "max_file_bytes"
                cap = int(cfg.get(cap_key) or (10 if kind == "image" else 100) * 1024 * 1024)
                data = await _read_capped(upload_file, cap)
                if total + len(data) > max_total:
                    skipped.append({
                        "name": name, "code": ErrorCode.BAD_PARAM,
                        "message": f"本次请求总大小超过 {max_total // (1024 * 1024)} MB",
                        "hint": "超出总大小的文件已跳过；可分批上传",
                    })
                    continue

                # xlsx / pdf 的解析是 CPU + 阻塞 IO（openpyxl 解 zip），视觉模型还会
                # 等网络 —— 直接 await 会卡住整个事件循环，同一个 worker 上还有 SSE
                # 在推 token。整段「落盘 → 解析 → 索引」放到线程池里。
                record = await run_in_threadpool(
                    attachment_parse.ingest, thread_id, name, data,
                )
            except ApiError as exc:
                # 单个文件不合规不该让整批失败：前端要能显示「这 3 个传上去了，那个 xlsx 不行」
                skipped.append({"name": name, "code": exc.code, "message": exc.message, "hint": exc.hint})
                continue
            except Exception as exc:  # noqa: BLE001 - 单个文件失败不打断整批
                skipped.append({
                    "name": name,
                    "code": ErrorCode.BAD_PARAM,
                    "message": f"附件处理失败：{type(exc).__name__}: {exc}",
                    "hint": "确认文件能正常打开；损坏/加密文件请另存后重试",
                })
                continue
            # 解析失败的文件也会返回 record（parseStatus=failed），仍占用配额
            total += len(data)
            counts[kind] += 1
            accepted += 1
            saved.append(record)

        if not saved:
            first = skipped[0] if skipped else {}
            raise ApiError(
                ErrorCode.BAD_PARAM,
                first.get("message") or "没有文件上传成功",
                hint=first.get("hint"),
                detail={"skipped": skipped},
            )

        return ok(
            {"thread_id": thread_id, "saved": saved, "skipped": skipped},
            message=(
                f"已保存 {len(saved)} 个附件（图片 {counts['image']} / 文档 {counts['document']}）"
                + (f"，跳过 {len(skipped)} 个" if skipped else "")
            ),
            total_bytes=total,
        )

else:  # pragma: no cover - 依赖环境

    @router.post("/upload", summary="上传对话附件（当前环境缺少 python-multipart）")
    async def upload_unavailable(thread_id: str = Query("default", max_length=80)) -> dict[str, Any]:
        raise ApiError(
            ErrorCode.NOT_IMPLEMENTED,
            "服务端未安装 python-multipart，附件上传不可用",
            hint="pip install python-multipart 后重启服务；或改用 POST /api/v1/data/query 直接查库",
            detail={"missing": "python-multipart", "thread_id": thread_id},
        )


@router.get("/files", summary="附件列表（按会话，或全部）")
def list_files(
    thread_id: str = Query("", max_length=80),
    limit: int = Query(200, ge=1, le=1000),
) -> dict[str, Any]:
    items = (
        attachment_store.list_files(thread_id) if thread_id else attachment_store.list_all(limit=limit)
    )
    return ok(
        items,
        total=len(items),
        thread_id=thread_id,
        total_bytes=sum(int(item.get("bytes") or 0) for item in items),
    )


@router.get("/files/{thread_id}/{stored_name}", summary="下载/预览附件")
def download(
    thread_id: str,
    stored_name: str,
    inline: bool = Query(False, description="true 时按内嵌方式返回（图片预览用）"),
) -> FileResponse:
    path = attachment_store.resolve(thread_id, stored_name)
    meta = attachment_store.read_meta(path)
    return FileResponse(
        str(path),
        media_type=_MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        filename=str(meta.get("name") or path.name),
        content_disposition_type=_content_disposition_type(path, inline),
    )


@router.delete("/files/{thread_id}/{stored_name}", summary="删除附件")
def delete(thread_id: str, stored_name: str) -> dict[str, Any]:
    return ok(attachment_store.delete(thread_id, stored_name))


@router.post("/prune", summary="清理过期附件（默认 dry_run，只报告不删）")
def prune(
    days: int = Query(0, ge=0, le=3650, description="0 表示用配置里的 retention_days"),
    dry_run: bool = Query(True),
) -> dict[str, Any]:
    return ok(attachment_store.prune(days=days, dry_run=dry_run))


__all__ = ["router", "HAS_MULTIPART"]
