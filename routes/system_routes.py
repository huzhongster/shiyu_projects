# -*- coding: utf-8 -*-
"""routes.system_routes — 系统级端点。

与 deepagent_plc/routes/system_routes.py 同构，裁剪掉依赖未迁移子系统的端点：

  保留：/health、/download
  删掉：/notify/test（notify_service 未迁移）、/monitor/downtime_alerts（APS 未迁移）、
        /alarm_stats（device_alarm 未迁移）
  延后：/recommended_questions（P4 依赖 LLM 实例装配后加入）
"""
from __future__ import annotations

import fnmatch
import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from core.paths import (
    CONFIG_DIR,
    DOWNLOAD_ALLOWED_EXTS,
    DOWNLOAD_MIME_TYPES,
    current_download_roots,
    current_project_root,
    ensure_skill_path,
)

router = APIRouter(tags=["系统与工具"])
logger = logging.getLogger("changcheng_plc.system")


def _model_name() -> str:
    """当前模型名：优先取运行期绑定的 LLM_MODEL，否则读 config/llm_config.json。

    P0 阶段 ``core.llm_runtime`` 尚未装配，此时不应为了一个字符串去
    实例化 ChatOpenAI，所以直接读配置。
    """
    from core import app_runtime as _rt

    bound = _rt.resolve("LLM_MODEL", "")
    if bound:
        return str(bound)
    path = CONFIG_DIR / "llm_config.json"
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("model", ""))
    except Exception:  # noqa: BLE001
        return ""


@router.get("/health", summary="健康检查")
async def health_check(deep: int = 0) -> dict[str, Any]:
    """健康检查。

    Args:
        deep: 1 = 附带 MySQL / InfluxDB 探测结果（较慢，供运维使用）
    """
    from core import app_runtime as _rt

    info: dict[str, Any] = {
        "status": "ok",
        "service": "Changcheng Diecast Agent",
        "version": "1.0.0",
        "model": _model_name(),
        "runtime": _rt.snapshot(),
    }
    if deep:
        from core.config_manager import ping as _db_ping

        info["mysql"] = _db_ping()
        try:
            ensure_skill_path()
            from cc_env import influx_settings  # type: ignore

            st = influx_settings()
            info["influxdb"] = {
                "ok": True,
                "url": getattr(st, "url", None),
                "org": getattr(st, "org", None),
                "bucket": getattr(st, "bucket", None),
                "measurement": getattr(st, "measurement", None),
                "token": "***",
            }
        except Exception as exc:  # noqa: BLE001
            info["influxdb"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return info


@router.get("/download", summary="下载或预览产物文件")
async def download_report(filename: str, inline: int = 0):
    """按文件名下载产物。多白名单根 + 两种形态 + 中文编码兼容。

    支持两种 filename 形态：
      1. 子路径（推荐）：相对项目根、且落在白名单目录内的路径，
         如 ``log/output/x.pdf``（URL 编码后 ``%2F``）；
      2. basename（旧链接兼容）：如 ``x.pdf``，按白名单根顺序递归查找。

    后缀白名单见 ``core.paths.DOWNLOAD_ALLOWED_EXTS``；``inline=1`` 时
    以 inline 方式返回，供浏览器内预览（图片 / 文本 / PDF）。
    """
    decoded: list[str] = []
    seen: set[str] = set()
    for cand in (filename, unquote(filename), unquote(unquote(filename))):
        if cand and cand not in seen:
            decoded.append(cand)
            seen.add(cand)

    roots = [r.resolve() for r in current_download_roots()]
    project_root = current_project_root().resolve()
    file_path: Path | None = None

    # ── 1) 子路径形态：必须落在某个白名单根内（防路径穿越）──
    for cand in decoded:
        p_raw = Path(cand)
        if not p_raw.parts or p_raw.is_absolute() or ".." in p_raw.parts:
            continue
        if any(part.startswith(".") for part in p_raw.parts):
            continue
        candidate = (project_root / p_raw).resolve()
        if any(candidate.is_relative_to(root) for root in roots) and candidate.is_file():
            file_path = candidate
            break

    # ── 2) basename 兜底：按白名单根顺序递归 glob（旧链接兼容）──
    if file_path is None:
        for cand in decoded:
            base = Path(cand).name
            if not base or base.startswith("."):
                continue
            for root in roots:
                for p in root.rglob("*"):
                    if p.is_file() and fnmatch.fnmatch(p.name, base):
                        file_path = p.resolve()
                        break
                if file_path is not None:
                    break
            if file_path is not None:
                break

    if file_path is None or not file_path.exists():
        raise HTTPException(status_code=404, detail=f"File not found: {filename}")

    suffix = file_path.suffix.lower()
    if suffix not in DOWNLOAD_ALLOWED_EXTS:
        raise HTTPException(
            status_code=403,
            detail=(
                f"不支持的文件类型: {suffix or '(无后缀)'}，"
                f"仅允许 {', '.join(sorted(DOWNLOAD_ALLOWED_EXTS))}"
            ),
        )

    media_type = DOWNLOAD_MIME_TYPES.get(suffix, "application/octet-stream")
    if inline:
        # 必须交给 Starlette 自己拼 Content-Disposition：手写
        # `f'inline; filename="{name}"'` 看似等价，但 HTTP 头只能装 latin-1，
        # 中文文件名（压铸报告名基本都是中文）会在写响应头时抛
        # UnicodeEncodeError → 500。官方的 filename + inline 组合会自动生成
        # `filename="..."; filename*=utf-8''...`，中文与引号都能安全转义。
        return FileResponse(
            path=file_path,
            media_type=media_type,
            filename=file_path.name,
            content_disposition_type="inline",
        )
    return FileResponse(path=file_path, media_type=media_type, filename=file_path.name)
