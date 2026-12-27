# -*- coding: utf-8 -*-
"""jac_log —— 技能子进程的日志入口（薄封装）。

技能脚本由 ``core.skill_bridge`` 以子进程方式启动，父进程会注入：
    JAC_SKILL_LOG=1
    JAC_TRACE_ID / JAC_TASK_ID / JAC_RUN_ID
    JAC_LOG_DIR / JAC_LOG_LEVEL

本模块把技能侧日志统一接到 ``logs/skills-YYYYMMDD.log``，控制台只输出
WARNING+，保证 stdout 的 JSON 信封不被污染。
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

# 本文件位于 <项目根>/skills/_shared/jac_log.py
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

__all__ = ["setup_skill_logging", "get_logger"]

_SETUP_DONE = False


def _enabled() -> bool:
    return str(os.environ.get("JAC_SKILL_LOG", "0")).strip().lower() in (
        "1", "true", "yes", "on",
    )


def setup_skill_logging(service: str = "skills"):
    """初始化技能子进程日志；未开启时返回 ``None``（不改变默认行为）。"""
    global _SETUP_DONE
    if _SETUP_DONE:
        return None
    if not _enabled():
        return None

    from core.logging_setup import bind_context, get_logger, setup_logging

    state = setup_logging(
        service or "skills",
        level=os.environ.get("JAC_LOG_LEVEL", "INFO"),
        console_level="WARNING",
        access=False,
    )
    bind_context(
        trace_id=os.environ.get("JAC_TRACE_ID"),
        task_id=os.environ.get("JAC_TASK_ID"),
        run_id=os.environ.get("JAC_RUN_ID"),
    )
    _SETUP_DONE = True
    get_logger("jac_s800.skills").info(
        "[skill] 子进程日志已初始化 | pid=%d script=%s file=%s",
        os.getpid(), sys.argv[0], state.file_path or "-",
    )
    return state


def get_logger(name: str = "jac_s800.skills") -> logging.Logger:
    """获取技能侧 logger（命名沿用 ``jac_s800.*``，便于统一格式）。"""
    return logging.getLogger(name)
