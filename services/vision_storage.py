# -*- coding: utf-8 -*-
"""services.vision_storage —— 视觉检测配置、上传校验与旧文件路径兼容。

新上传的图片/标注直接存入数据库 ``jac_vision_blob``（见 services.vision_blob）；
本模块保留内存校验与历史 ``data/uploads/vision/`` 文件的只读兼容：

    tasks/<task_id>/originals/<seq>_<name>
    tasks/<task_id>/annotated/<seq>_<name>.png
    tasks/<task_id>/exports/<task_id>.<ext>
    samples/<batch_id>/images/<prefix>_<name>
    samples/<batch_id>/annotations/<prefix>_<stem>.<ext>

数据库只保存相对项目根的路径；读取时统一经 :func:`resolve_path` 校验必须仍在
``data/uploads/vision`` 目录内，防止路径穿越。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from core import paths

__all__ = [
    "VisionStorageError",
    "load_config",
    "limits",
    "public_limits",
    "vision_root",
    "safe_name",
    "ext_of",
    "save_stream",
    "read_upload_bytes",
    "rel_path",
    "resolve_path",
    "remove_tree",
    "remove_file",
    "read_json",
    "write_json",
    "dir_size_files",
]

_MAGIC_OK = {
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "bmp": (b"BM",),
    "webp": (b"RIFF",),  # 偏移 8 另行校验 WEBP
}


class VisionStorageError(Exception):
    """上传文件校验失败（可安全展示给前端）。"""

    def __init__(self, reason: str, code: str = "bad_file"):
        super().__init__(reason)
        self.reason = reason
        self.code = code


def _env_str(key: str) -> str:
    return (os.environ.get(key) or "").strip()


def _deep_get(data: dict[str, Any], path: str, default: Any = None) -> Any:
    cur: Any = data
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def load_config() -> dict[str, Any]:
    """读取 ``conf/vision_config.json``，叠加环境变量覆盖（每次读取，便于测试）。"""
    raw: dict[str, Any] = {}
    cfg_path = paths.CONF_DIR / "vision_config.json"
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 缺文件/坏 JSON 退回内置默认
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    cfg: dict[str, Any] = {
        "api_url": str(raw.get("api_url") or "http://192.168.186.13:31003/82056bf6-415e-47b5-80ca-7a27fa7c0b60/"),
        "threshold": float(raw.get("threshold", 0.5)),
        "timeout_s": float(raw.get("timeout_s", 120)),
        "connect_timeout_s": float(raw.get("connect_timeout_s", 5)),
        "verify_tls": bool(raw.get("verify_tls", True)),
        "headers": dict(raw.get("headers") or {}),
        "ok_keywords": list(raw.get("ok_keywords") or ["OK", "PASS", "NORMAL", "GOOD"]),
        "ng_keywords": list(raw.get("ng_keywords") or ["NG", "DEFECT", "FAIL", "ABNORMAL", "BAD"]),
        "draw": {
            "font_path": str(_deep_get(raw, "draw.font_path", "") or ""),
            "font_size": int(_deep_get(raw, "draw.font_size", 18) or 18),
            "line_width": int(_deep_get(raw, "draw.line_width", 9) or 9),
            "ok_color": list(_deep_get(raw, "draw.ok_color", [0, 255, 0]) or [0, 255, 0]),
            "ng_color": list(_deep_get(raw, "draw.ng_color", [255, 0, 0]) or [255, 0, 0]),
            "thumb_max_side": int(_deep_get(raw, "draw.thumb_max_side", 320) or 320),
        },
        "limits": {
            "max_detect_files": int(_deep_get(raw, "limits.max_detect_files", 50) or 50),
            "max_sample_files": int(_deep_get(raw, "limits.max_sample_files", 200) or 200),
            "max_image_mb": float(_deep_get(raw, "limits.max_image_mb", 10) or 10),
            "max_annotation_mb": float(_deep_get(raw, "limits.max_annotation_mb", 2) or 2),
            "allowed_image_exts": [
                str(x).lower().lstrip(".")
                for x in (_deep_get(raw, "limits.allowed_image_exts", None)
                          or ["jpg", "jpeg", "png", "bmp", "webp"])
            ],
            "allowed_annotation_exts": [
                str(x).lower().lstrip(".")
                for x in (_deep_get(raw, "limits.allowed_annotation_exts", None)
                          or ["xml", "json"])
            ],
        },
    }
    if _env_str("VISION_API_URL"):
        cfg["api_url"] = _env_str("VISION_API_URL")
    if _env_str("VISION_API_THRESHOLD"):
        try:
            cfg["threshold"] = float(_env_str("VISION_API_THRESHOLD"))
        except ValueError:
            pass
    if _env_str("VISION_API_TIMEOUT_S"):
        try:
            cfg["timeout_s"] = float(_env_str("VISION_API_TIMEOUT_S"))
        except ValueError:
            pass
    if _env_str("VISION_API_VERIFY_TLS"):
        cfg["verify_tls"] = _env_str("VISION_API_VERIFY_TLS").lower() not in ("0", "false", "no", "off")
    if _env_str("VISION_FONT_PATH"):
        cfg["draw"]["font_path"] = _env_str("VISION_FONT_PATH")
    if _env_str("VISION_APP_CODE"):
        cfg["headers"]["X-Apig-AppCode"] = _env_str("VISION_APP_CODE")
    if _env_str("VISION_AUTH_TOKEN"):
        cfg["headers"]["X-Auth-Token"] = _env_str("VISION_AUTH_TOKEN")
    return cfg


def limits(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    return dict((cfg or load_config()).get("limits") or {})


def public_limits(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    lim = limits(cfg)
    return {
        "maxDetectFiles": int(lim.get("max_detect_files") or 50),
        "maxSampleFiles": int(lim.get("max_sample_files") or 200),
        "maxImageMb": float(lim.get("max_image_mb") or 10),
        "maxAnnotationMb": float(lim.get("max_annotation_mb") or 2),
        "allowedImageExts": list(lim.get("allowed_image_exts") or []),
        "allowedAnnotationExts": list(lim.get("allowed_annotation_exts") or []),
    }


def vision_root() -> Path:
    root = paths.UPLOAD_DIR / "vision"
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_name(name: str, *, limit: int = 180) -> str:
    """清洗文件名：去目录、去控制字符，保留中文与扩展名。"""
    raw = str(name or "").replace("\\", "/").split("/")[-1].strip()
    raw = "".join(ch for ch in raw if ch >= " " and ch not in '<>:"|?*')
    if not raw:
        return ""
    if len(raw) > limit:
        stem, dot, ext = raw.rpartition(".")
        if dot and len(ext) <= 12:
            raw = stem[: limit - len(ext) - 1] + "." + ext
        else:
            raw = raw[:limit]
    return raw


def ext_of(name: str) -> str:
    return Path(str(name or "")).suffix.lower().lstrip(".")


def rel_path(path: Path) -> str:
    """路径入库格式：优先相对项目根，否则存绝对路径。"""
    try:
        return path.resolve().relative_to(paths.PROJECT_ROOT.resolve()).as_posix()
    except Exception:  # noqa: BLE001 - 测试临时目录在项目外
        return str(path.resolve())


def resolve_path(stored: str) -> Path:
    """把入库路径解析回文件，并强制校验仍在 vision 上传根内。"""
    raw = str(stored or "").strip()
    if not raw:
        raise VisionStorageError("文件路径为空", "not_found")
    p = Path(raw)
    if not p.is_absolute():
        p = paths.PROJECT_ROOT / p
    try:
        resolved = p.resolve()
        root = vision_root().resolve()
        resolved.relative_to(root)
    except Exception as exc:  # noqa: BLE001
        raise VisionStorageError("文件路径非法", "path_forbidden") from exc
    if not resolved.is_file():
        raise VisionStorageError("文件不存在", "not_found")
    return resolved


def save_stream(
    fileobj: Any,
    target: Path,
    *,
    max_bytes: int,
    allowed_exts: list[str] | None = None,
    require_image: bool = False,
    chunk_size: int = 65536,
) -> dict[str, Any]:
    """流式落盘并做大小/扩展名/magic 校验，返回元信息。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    ext = ext_of(target.name)
    if allowed_exts is not None and ext not in allowed_exts:
        raise VisionStorageError(f"不支持的文件类型：.{ext or '?'}", "unsupported_type")
    part = target.with_name(target.name + ".part")
    h = hashlib.sha256()
    size = 0
    head = b""
    try:
        with open(part, "wb") as fh:
            while True:
                chunk = fileobj.read(chunk_size)
                if not chunk:
                    break
                if isinstance(chunk, str):
                    chunk = chunk.encode("utf-8")
                size += len(chunk)
                if size > max_bytes:
                    raise VisionStorageError(
                        f"文件超过大小限制（{max_bytes / 1024 / 1024:.1f}MB）", "file_too_large"
                    )
                if len(head) < 16:
                    head += chunk[: 16 - len(head)]
                h.update(chunk)
                fh.write(chunk)
        if size <= 0:
            raise VisionStorageError("文件为空", "empty_file")
        if require_image and ext:
            magics = _MAGIC_OK.get(ext, ())
            if magics and not any(head.startswith(m) for m in magics):
                raise VisionStorageError("文件内容不是有效图片", "unsupported_type")
        os.replace(part, target)
    except Exception:
        try:
            part.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        raise
    return {
        "path": target,
        "filename": target.name,
        "ext": ext,
        "bytes": size,
        "sha256": h.hexdigest(),
    }


def read_upload_bytes(
    fileobj: Any,
    *,
    filename: str,
    max_bytes: int,
    allowed_exts: list[str] | None = None,
    require_image: bool = False,
    chunk_size: int = 65536,
) -> dict[str, Any]:
    """在内存中读取上传文件并做大小/扩展名/magic 校验（不落盘）。

    与 :func:`save_stream` 使用同一套校验口径，返回 ``data`` / ``sha256`` /
    ``bytes`` / ``ext`` / ``filename``；视觉图片会直接写入数据库。
    """
    name = safe_name(filename)
    ext = ext_of(name)
    if allowed_exts is not None and ext not in allowed_exts:
        raise VisionStorageError(f"不支持的文件类型：.{ext or '?'}", "unsupported_type")
    h = hashlib.sha256()
    size = 0
    head = b""
    chunks: list[bytes] = []
    try:
        while True:
            chunk = fileobj.read(chunk_size)
            if not chunk:
                break
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            size += len(chunk)
            if size > max_bytes:
                raise VisionStorageError(
                    f"文件超过大小限制（{max_bytes / 1024 / 1024:.1f}MB）", "file_too_large"
                )
            if len(head) < 16:
                head += chunk[: 16 - len(head)]
            h.update(chunk)
            chunks.append(chunk)
    except VisionStorageError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise VisionStorageError(f"读取上传文件失败：{type(exc).__name__}", "read_failed") from exc
    if size <= 0:
        raise VisionStorageError("文件为空", "empty_file")
    if require_image and ext:
        if ext == "webp":
            magic_ok = head.startswith(b"RIFF") and head[8:12] == b"WEBP"
        else:
            magics = _MAGIC_OK.get(ext, ())
            magic_ok = bool(magics) and any(head.startswith(m) for m in magics)
        if not magic_ok:
            raise VisionStorageError("文件内容不是有效图片", "unsupported_type")
    data = b"".join(chunks)
    return {
        "data": data,
        "filename": name,
        "ext": ext,
        "bytes": size,
        "sha256": h.hexdigest(),
    }


def remove_tree(path: Path) -> None:
    import shutil

    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        elif path.exists():
            path.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass


def remove_file(path: Path | str | None) -> None:
    if not path:
        return
    try:
        p = resolve_path(str(path))
        p.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        try:
            p = Path(str(path))
            if p.is_file():
                p.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def dir_size_files(path: Path) -> int:
    total = 0
    if path.is_dir():
        for p in path.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
    return total
