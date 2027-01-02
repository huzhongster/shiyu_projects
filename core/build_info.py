# -*- coding: utf-8 -*-
"""core.build_info —— 构建指纹：证明运行中的 skills/prompts 到底是哪一版。

为什么需要
----------
镜像把 ``skills/`` 与 ``prompts/`` 一起 COPY 进去，运行时没有挂载。历史上出现过
"新镜像里还是旧技能脚本"——只看 ``/health.version = 1.0.0`` 完全看不出来。这里对
两棵目录做确定性哈希，``/health.build`` 与部署包 ``MANIFEST.txt`` 对比即可发现漂移。

哈希只算文件相对路径 + 内容，排除 ``__pycache__`` / ``*.pyc``；结果在进程内缓存，
运行期不会反复扫盘。
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from core.paths import PROMPTS_DIR, SKILL_BASE_DIR

__all__ = ["tree_sha256", "build_info", "clear_cache"]

#: 进程内缓存；测试或多阶段打包需要重新计算时调 clear_cache()
_CACHE: dict[str, Any] | None = None

_SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache"}
_SKIP_SUFFIXES = {".pyc", ".pyo"}


def tree_sha256(root: Path) -> str:
    """目录树哈希：相对路径 + 文件内容，按路径排序，保证跨机可复现。"""
    digest = hashlib.sha256()
    base = Path(root)
    if not base.is_dir():
        return ""
    files = sorted(p for p in base.rglob("*")
                   if p.is_file()
                   and not any(part in _SKIP_DIRS for part in p.parts)
                   and p.suffix not in _SKIP_SUFFIXES)
    for path in files:
        rel = path.relative_to(base).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\0")
    return digest.hexdigest()


def _prompt_version() -> str:
    try:
        from prompts import system_main  # 延迟导入，避免 core 层依赖 prompts
        return str(getattr(system_main, "PROMPT_VERSION", "") or "")
    except Exception:  # noqa: BLE001 —— 指纹失败不能影响 /health
        return ""


def build_info(app_version: str = "") -> dict[str, Any]:
    """返回 ``{app_version, prompt_version, skills_sha256, prompts_sha256}``。"""
    global _CACHE
    if _CACHE is None:
        _CACHE = {
            "prompt_version": _prompt_version(),
            "skills_sha256": tree_sha256(SKILL_BASE_DIR),
            "prompts_sha256": tree_sha256(PROMPTS_DIR),
            "build_time": os.environ.get("JAC_BUILD_TIME", ""),
        }
    out = dict(_CACHE)
    out["app_version"] = str(app_version or "")
    return out


def clear_cache() -> None:
    """清空缓存（测试 / 打包脚本在文件变更后重新计算）。"""
    global _CACHE
    _CACHE = None
