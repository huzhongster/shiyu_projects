# -*- coding: utf-8 -*-
"""路径常量与**必须最先发生**的副作用。

三件事必须在任何其它模块 import 之前完成：

1. 建立运行目录（log/、data/uploads 等），否则下游 `open()` 会因目录缺失失败；
2. 把当前解释器目录前插 ``PATH``，让技能脚本里的裸 ``python``/``python3``
   解析到同一个 conda 环境（skills 的 SKILL.md 里写的是 ``python3 ...``）；
3. 把仓库根前插 ``sys.path``，让 ``skills/_shared`` 与 ``subagents`` 可被
   ``import``。

禁止在本模块 import ``core.*`` 的其它模块 —— 它会被最先 import，任何反向
依赖都会造成循环。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

SKILL_BASE_DIR = PROJECT_ROOT / "skills"
SKILL_SHARED_DIR = SKILL_BASE_DIR / "_shared"
SUBAGENT_DIR = PROJECT_ROOT / "subagents"
PROMPTS_DIR = PROJECT_ROOT / "prompts"
CONFIG_DIR = PROJECT_ROOT / "config"
CONF_DIR = PROJECT_ROOT / "conf"
DICT_DIR = PROJECT_ROOT / "dict"
DB_SCHEMA_DIR = PROJECT_ROOT / "db_schema"
DATA_DIR = PROJECT_ROOT / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
#: 元技能（csv-export / analysis-codegen）的唯一落盘根；每批一个 `<stamp>-<tag>/` 子目录。
EXPORT_DIR = DATA_DIR / "exports"
TMP_DIR = PROJECT_ROOT / "tmp"
LOG_DIR = PROJECT_ROOT / "log"
OUTPUT_DIR = LOG_DIR / "output"
REPORT_DIR = LOG_DIR / "reports"
CONVERSATION_DIR = PROJECT_ROOT / "conversation_history"
DOCS_DIR = PROJECT_ROOT / "docs"
SECRETS_DIR = PROJECT_ROOT / ".secrets"

#: 唯一的事实来源：92 表 / 1869 列的 HTML 表结构文档。
SCHEMA_HTML = DOCS_DIR / "HSMES_FengMei_SH_MP表结构信息.html"

#: 允许通过 ``/download`` 下发的目录白名单（防路径穿越）。
#: 刻意不包含整个 DATA_DIR：其中还有 data/backup、data/store/service.sqlite3。
DOWNLOAD_ROOTS = [REPORT_DIR, OUTPUT_DIR, UPLOAD_DIR, EXPORT_DIR, TMP_DIR]


def _ensure_dirs() -> None:
    for path in (
        SKILL_BASE_DIR, SKILL_SHARED_DIR, SUBAGENT_DIR, PROMPTS_DIR,
        CONFIG_DIR, CONF_DIR, DICT_DIR, DB_SCHEMA_DIR, DATA_DIR, UPLOAD_DIR,
        EXPORT_DIR, TMP_DIR, LOG_DIR, OUTPUT_DIR, REPORT_DIR, CONVERSATION_DIR,
        SECRETS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)


def _ensure_path_entries() -> None:
    interpreter_dir = str(Path(sys.executable).resolve().parent)
    entries = os.environ.get("PATH", "").split(os.pathsep) if os.environ.get("PATH") else []
    if interpreter_dir not in entries:
        os.environ["PATH"] = os.pathsep.join([interpreter_dir, *entries])
    root = str(PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


_ensure_dirs()
_ensure_path_entries()


def output_dir_for(thread_id: str) -> Path:
    """为会话生成落盘目录；``thread_id`` 会被清洗以防路径穿越。"""
    safe = "".join(ch for ch in (thread_id or "default") if ch.isalnum() or ch in "-_")[:80]
    path = OUTPUT_DIR / (safe or "default")
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_downloadable(path: Path) -> bool:
    resolved = path.resolve()
    for root in DOWNLOAD_ROOTS:
        try:
            resolved.relative_to(root.resolve())
            return resolved.is_file()
        except ValueError:
            continue
    return False
