# -*- coding: utf-8 -*-
"""core.paths — 项目路径、下载/产物白名单的单一真相源。

与 deepagent_plc/core/paths.py 同构，差异只在目录约定：

    deepagent_plc              changcheng_project
    ----------------------     ----------------------
    config/                    config/  （Web 服务运行时配置）
    （无）                      conf/    （技能层业务配置，与 skills/_shared 共用）
    data/Log/Log               log/     （会话工作区 log/output/{thread_id}/）
    data/                      data/    （上传附件 data/uploads/{thread_id}/）

本模块不含任何重型依赖，可在第三方库导入前安全加载（同时完成 PATH 与 sys.path 注入）。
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
SKILL_SHARED_DIR = SKILL_BASE_DIR / "_shared"     # cc_*.py 公共库（无 SKILL.md，不是技能）
CONFIG_DIR = PROJECT_ROOT / "config"          # Web 服务运行时配置（LLM / 人效 / DB）
CONF_DIR = PROJECT_ROOT / "conf"              # 技能层业务配置（阈值 / 产线 / TS sink / 规格限）
DICT_DIR = PROJECT_ROOT / "dict"              # 点位/设备字典（由 build_dictionary.py 生成，只读）
DATA_DIR = PROJECT_ROOT / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
LOG_DIR = PROJECT_ROOT / "log"                # 会话工作区 log/output/{thread_id}/
OUTPUT_DIR = LOG_DIR / "output"
REPORT_DIR = LOG_DIR / "reports"
# 技能脚本自身的产物目录（skills/_shared/cc_paths.py::Paths.report_dir 写这里）。
# 不单列出来加入下载白名单的话，dq_report.py 等技能报告永远不可下载。
SKILL_REPORT_DIR = PROJECT_ROOT / "tmp" / "skills_report"

for _d in (CONFIG_DIR, CONF_DIR, DICT_DIR, DATA_DIR, UPLOAD_DIR, LOG_DIR, OUTPUT_DIR,
           REPORT_DIR, SKILL_REPORT_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ── 下载白名单目录（多根，按优先级排序） ──
# /download 端点与纯文本路径扫描均只允许访问这些目录（含各自子目录）内的白名单后缀文件
DOWNLOAD_ROOTS: list[Path] = [
    REPORT_DIR,                                  # log/reports/（结构化报告主目录）
    OUTPUT_DIR,                                  # log/output/（通用分析脚本产物）
    UPLOAD_DIR,                                  # data/uploads/（会话上传附件）
    DATA_DIR,                                    # data/（历史产物兼容）
    SKILL_REPORT_DIR,                            # tmp/skills_report/（技能脚本产物）
]

# ── 下载/产物文件后缀白名单 ──
# 必须与 core.attachments.ALLOWED_UPLOAD_EXTS 保持一致：能上传的就要能取回，
# 否则用户上传 .docx 后拿不到自己的原件（403）。
DOWNLOAD_ALLOWED_EXTS: set[str] = {
    ".md", ".pdf", ".png", ".jpg", ".jpeg", ".csv", ".xlsx",
    ".log", ".txt", ".html", ".json", ".docx",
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
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# 纯文本路径扫描仅对通用 shell 类工具生效，避免 read_file 等工具读到文档中
# 提到的既有文件造成误报
_TEXT_SCAN_TOOLS = {"execute", "bash"}

# Markdown → PDF 的渲染器：weasyprint 的 **CLI**（/usr/local/bin/weasyprint）。
# 为什么用 CLI 而不是 import：weasyprint 装在系统 python(/usr/bin/python3) 里，
# 而 Web 服务跑在 shiyu conda 环境(3.12)，跨解释器只能走子进程。优点是零新增
# 依赖、不动共享环境；代价是每次转换多一个进程（毫秒级，报告场景可忽略）。
# 可用性用 `pdf_engine_path()` 探测，探测不到就优雅降级为「只出 md+html」。
_PDF_ENGINE_CANDIDATES = (
    "/usr/local/bin/weasyprint",
    "/usr/bin/weasyprint",
)

# 产物 kind 分类：前端据此区分「主报告」与辅助产物（图表/数据/日志等）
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


def pdf_engine_path() -> str | None:
    """返回可用的 Markdown→PDF 渲染器路径，没有则 ``None``。

    探测顺序：``CC_PDF_ENGINE`` 环境变量 → 内置候选路径 → ``PATH`` 里的
    ``weasyprint``。探测结果**不缓存**（一次 ``os.access`` 成本极低，而缓存会
    让「装完引擎不重启进程就不生效」变成新的排查陷阱）。
    """
    import shutil

    override = os.environ.get("CC_PDF_ENGINE")
    if override:
        return override if Path(override).is_file() and os.access(override, os.X_OK) else None
    for cand in _PDF_ENGINE_CANDIDATES:
        if Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return shutil.which("weasyprint")


# 将项目根目录加入 sys.path 方便跨包导入
sys.path.insert(0, str(PROJECT_ROOT)) if str(PROJECT_ROOT) not in sys.path else None


def ensure_skill_path() -> Path:
    """把 ``skills/_shared`` 置入 sys.path（幂等）。

    ``skills/_shared/cc_*.py`` 用的是**顶层裸导入**（``from cc_paths import paths``），
    因此 web 层要复用它们（cc_env / cc_db / cc_stats / cc_dict）必须先注入该目录。
    返回该目录路径。
    """
    shared = str(SKILL_SHARED_DIR)
    if shared not in sys.path:
        sys.path.insert(0, shared)
    return SKILL_SHARED_DIR


def current_project_root() -> Path:
    """PROJECT_ROOT 的运行期取值（测试可通过 monkeypatch server.PROJECT_ROOT 覆盖）。"""
    from core import app_runtime

    return app_runtime.resolve("PROJECT_ROOT", PROJECT_ROOT)


def current_download_roots() -> list[Path]:
    """DOWNLOAD_ROOTS 的运行期取值（测试可覆盖，用于隔离真实项目目录）。"""
    from core import app_runtime

    return app_runtime.resolve("DOWNLOAD_ROOTS", DOWNLOAD_ROOTS)


def current_skill_report_dir() -> Path:
    """技能产物目录的运行期取值（测试可覆盖）。"""
    from core import app_runtime

    return app_runtime.resolve("SKILL_REPORT_DIR", SKILL_REPORT_DIR)
