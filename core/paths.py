# -*- coding: utf-8 -*-
"""core.paths — 项目路径、下载/产物白名单的单一真相源。

原为 server.py 顶部常量区（P1-4 抽取）；供 server / routes / tools / core 共享，
不含任何重型依赖，可在第三方库导入前安全加载（同时完成 PATH 与 sys.path 注入）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ── 执行环境 PATH 注入 ──
# execute / 子进程工具默认在非登录 shell(/bin/sh)里运行，其 PATH 不含 conda，
# 导致 SKILL.md 里的裸 `python` 命令报 `python: not found`(exit 127)。
# 在此把解释器所在目录前置到 PATH，子进程继承 os.environ 后裸 `python` 即可用，
# SKILL.md 无需绑定环境名、保持纯 `python`，迁移时只改 PY_BIN_DIR 环境变量。
_PY_BIN_DIR = os.environ.get("PY_BIN_DIR") or str(Path(sys.executable).resolve().parent)
if _PY_BIN_DIR and _PY_BIN_DIR not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _PY_BIN_DIR + os.pathsep + os.environ.get("PATH", "")

# ── 项目路径配置 ──
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_BASE_DIR = PROJECT_ROOT / "skills"
CONFIG_DIR = PROJECT_ROOT / "config"
LOG_DIR = PROJECT_ROOT / "data" / "Log" / "Log"
ROOT_CAUSE_REPORT_DIR = PROJECT_ROOT / "data"
ROOT_CAUSE_REPORT_DIR.mkdir(parents=True, exist_ok=True)

# ── 下载白名单目录（多根，按优先级排序） ──
# /download 端点与纯文本路径扫描均只允许访问这些目录（含各自子目录）内的 .md/.pdf 文件
DOWNLOAD_ROOTS: list[Path] = [
    ROOT_CAUSE_REPORT_DIR,                     # data/（历史报告主目录）
    (PROJECT_ROOT / "log" / "output").resolve(),  # log/output/（通用分析脚本产物）
    # ── 聊天门户产物体系扩展 ──
    (PROJECT_ROOT / "data" / "uploads").resolve(),                    # 会话上传附件（data/uploads/{thread_id}/）
    (PROJECT_ROOT / "skills" / "influxdb-skill" / "data").resolve(),   # 技能硬编码数据目录（兼容旧产物）
    (PROJECT_ROOT / "skills" / "company-fault-analysis").resolve(),    # 客户故障分析报告目录（兼容旧产物）
]
for _dr in DOWNLOAD_ROOTS:
    _dr.mkdir(parents=True, exist_ok=True)

# ── 下载/产物文件后缀白名单（聊天门户产物体系：报告之外支持图表/数据/文本等）──
DOWNLOAD_ALLOWED_EXTS: set[str] = {
    ".md", ".pdf", ".png", ".jpg", ".jpeg", ".csv", ".xlsx",
    ".log", ".txt", ".html", ".json",
}
# 后缀 → Content-Type（/download 响应与 inline 预览使用）
DOWNLOAD_MIME_TYPES: dict[str, str] = {
    ".md": "text/markdown; charset=utf-8",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".csv": "text/csv; charset=utf-8",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

# 纯文本路径扫描仅对通用 shell 类工具生效，避免 read_file 等工具读到文档中
# 提到的既有文件造成误报（execute 输出经核实含 ls/脚本产物路径）
_TEXT_SCAN_TOOLS = {"execute", "bash"}

# 产物 kind 分类：前端据此区分「主报告」与辅助产物（图表/数据/日志等）。
# 所有下载/预览产物统一走 artifacts 字段，kind 用于渲染优先级与图标。
_ARTIFACT_KINDS: dict[str, str] = {
    ".pdf": "report",
    ".md": "md",
    ".html": "html",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".csv": "data",
    ".xlsx": "data",
    ".json": "data",
    ".log": "log",
    ".txt": "log",
}


def _artifact_kind(ext: str) -> str:
    """按后缀返回产物 kind；未知后缀回退为 'file'。"""
    return _ARTIFACT_KINDS.get(ext.lower(), "file")

# 将项目根目录加入 sys.path 方便 alarm_tools 导入
sys.path.insert(0, str(PROJECT_ROOT))


def current_project_root() -> Path:
    """PROJECT_ROOT 的运行期取值（测试可通过 monkeypatch server.PROJECT_ROOT 覆盖）。"""
    from core import app_runtime

    return app_runtime.resolve("PROJECT_ROOT", PROJECT_ROOT)


def current_download_roots() -> list[Path]:
    """DOWNLOAD_ROOTS 的运行期取值（测试可覆盖，用于隔离真实项目目录）。"""
    from core import app_runtime

    return app_runtime.resolve("DOWNLOAD_ROOTS", DOWNLOAD_ROOTS)
