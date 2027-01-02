# -*- coding: utf-8 -*-
"""core.paths —— 项目路径、下载/产物白名单的单一真相源。

与 changcheng_project/core/paths.py 同构，差异只在目录约定与命名前缀：

    changcheng_project        jac_mock_project
    ---------------------     --------------------------------------
    config/                   config/   （Web 服务运行时配置：LLM / 四数据源）
    conf/                     conf/     （技能层业务配置：阈值 / 规格限 / 产线 / 报警）
    dict/                     dict/     （点位/设备/时序/图谱/枚举字典，生成物）
    log/                      log/      （会话工作区 log/output/{thread_id}/）
    data/                     data/     （上传附件 data/uploads/{thread_id}/）
    skills/_shared/cc_*.py    skills/_shared/jac_*.py

**本模块不含任何重型依赖**，可在第三方库导入前安全加载，
同时完成 PATH 注入（子进程裸 ``python`` 可解析）与 ``sys.path`` 注入（跨包裸导入）。

导入顺序约束：``server.py`` 必须先 ``from core.paths import ...``，再导入其它模块。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ── 执行环境 PATH 注入 ──
# execute / bash 工具默认在非登录 shell(/bin/sh) 里跑，PATH 不含 conda，
# 导致 SKILL.md 里的裸 `python` 报 `python: not found`(exit 127)。
# 把解释器所在目录前置进 PATH，子进程继承 os.environ 后裸 `python` 即可用，
# SKILL.md 无需绑定环境名。迁移到别的解释器时只改 PY_BIN_DIR 环境变量。
_PY_BIN_DIR = os.environ.get("PY_BIN_DIR") or str(Path(sys.executable).resolve().parent)
if _PY_BIN_DIR and _PY_BIN_DIR not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _PY_BIN_DIR + os.pathsep + os.environ.get("PATH", "")

# ── 项目路径 ──
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_BASE_DIR = PROJECT_ROOT / "skills"
SKILL_SHARED_DIR = SKILL_BASE_DIR / "_shared"   # jac_*.py 公共库（无 SKILL.md，不是技能）
PROMPTS_DIR = PROJECT_ROOT / "prompts"
CONFIG_DIR = PROJECT_ROOT / "config"            # Web 服务运行时配置
CONF_DIR = PROJECT_ROOT / "conf"                # 技能层业务配置（阈值/规格限/产线/报警）
DICT_DIR = PROJECT_ROOT / "dict"                # 字典（由 tools/gen_dictionary.py 生成，只读）
def _runtime_path(env_name: str, default: Path) -> Path:
    raw = (os.environ.get(env_name) or "").strip()
    if not raw:
        return default
    p = Path(raw).expanduser()
    return p if p.is_absolute() else PROJECT_ROOT / p


# 生产环境把可写运行目录放到代码目录之外，应用代码本身保持只读。
DATA_DIR = _runtime_path("JAC_DATA_DIR", PROJECT_ROOT / "data")
UPLOAD_DIR = DATA_DIR / "uploads"               # 仅兼容旧数据迁移，不再用于新上传
LOG_DIR = _runtime_path("JAC_WORK_DIR", PROJECT_ROOT / "log")
OUTPUT_DIR = LOG_DIR / "output"
REPORT_DIR = LOG_DIR / "reports"

#: 统一日志目录（按服务+日期命名的 *.log 都写这里）。
#: 与 LOG_DIR 分离：LOG_DIR 继续承载报告/产物/supervisor 状态文件，
#: 避免“日志清理”误伤业务产物。JAC_LOG_DIR 可覆盖（相对路径按项目根解析）。
_logs_env = (os.environ.get("JAC_LOG_DIR") or "").strip()
LOGS_DIR = Path(_logs_env).expanduser() if _logs_env else PROJECT_ROOT / "logs"
if not LOGS_DIR.is_absolute():
    LOGS_DIR = PROJECT_ROOT / LOGS_DIR

for _d in (
    CONFIG_DIR, CONF_DIR, DICT_DIR, DATA_DIR, UPLOAD_DIR,
    LOG_DIR, OUTPUT_DIR, REPORT_DIR, LOGS_DIR,
):
    _d.mkdir(parents=True, exist_ok=True)

# ── 下载白名单目录（多根，按优先级排序） ──
# /download 端点与纯文本路径扫描只允许访问这些目录（含各自子目录）内的白名单后缀文件
DOWNLOAD_ROOTS: list[Path] = [
    REPORT_DIR,     # log/reports/（结构化报告主目录）
    OUTPUT_DIR,     # log/output/（分析脚本产物，按 thread_id 分目录）
    UPLOAD_DIR,     # data/uploads/（会话上传附件）
    DATA_DIR,       # data/（历史产物兼容）
]

# ── 下载/产物文件后缀白名单 ──
DOWNLOAD_ALLOWED_EXTS: set[str] = {
    ".md", ".pdf", ".png", ".jpg", ".jpeg", ".csv", ".xlsx",
    ".log", ".txt", ".html", ".json",
    # 问答附件预览（/download?path=...）：Word / 旧版 Excel / WebP / BMP
    ".docx", ".doc", ".xls", ".webp", ".bmp",
}

# 后缀 → Content-Type（/download 响应与 inline 预览使用）
DOWNLOAD_MIME_TYPES: dict[str, str] = {
    ".md": "text/markdown; charset=utf-8",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".csv": "text/csv; charset=utf-8",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}

# 纯文本路径扫描仅对通用 shell 类工具生效；read_file 等工具读到文档里提到的
# 既有文件不应算作「本轮产物」
_TEXT_SCAN_TOOLS = {"execute", "bash", "shell"}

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


# 把项目根加入 sys.path，方便跨包裸导入（幂等）
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def ensure_skill_path() -> Path:
    """把 ``skills/_shared`` 置入 sys.path（幂等）。

    ``skills/_shared/jac_*.py`` 用的是**顶层裸导入**（``from jac_paths import ...``），
    因此 web 层要复用它们（jac_env / jac_db / jac_ts / jac_dict）必须先注入该目录。
    """
    shared = str(SKILL_SHARED_DIR)
    if shared not in sys.path:
        sys.path.insert(0, shared)
    return SKILL_SHARED_DIR


def ensure_dict_path() -> Path:
    """把 ``dict/`` 置入 sys.path（部分脚本按文件名裸导入字典，幂等）。"""
    d = str(DICT_DIR)
    if d not in sys.path:
        sys.path.insert(0, d)
    return DICT_DIR


def current_project_root() -> Path:
    """PROJECT_ROOT 的运行期取值（测试可 monkeypatch）。"""
    from core import app_runtime

    return app_runtime.resolve("PROJECT_ROOT", PROJECT_ROOT)


def current_download_roots() -> list[Path]:
    """DOWNLOAD_ROOTS 的运行期取值（测试可覆盖，用于隔离真实项目目录）。"""
    from core import app_runtime

    return app_runtime.resolve("DOWNLOAD_ROOTS", DOWNLOAD_ROOTS)


def output_dir_for(thread_id: str) -> Path:
    """会话工作区目录 ``log/output/{thread_id}/``（自动创建）。

    thread_id 做轻量清洗：只保留字母数字与 ``-_``，避免路径穿越。
    """
    safe = "".join(ch for ch in (thread_id or "default") if ch.isalnum() or ch in "-_")
    target = OUTPUT_DIR / (safe or "default")
    target.mkdir(parents=True, exist_ok=True)
    return target
