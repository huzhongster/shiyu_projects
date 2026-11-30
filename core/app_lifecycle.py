# -*- coding: utf-8 -*-
"""会话生命周期：启动探活、会话落盘、概览统计。

**不建数据库表**。会话历史直接以 JSONL 追加写入 ``conversation_history/``：
一行一条记录（user / assistant / tool / error），便于 ``tail``、``grep`` 直接
排查，也不会给只读的 MES 库引入任何写操作。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import api_errors, paths

LOGGER = logging.getLogger("mes.lifecycle")

__all__ = [
    "session_path",
    "append_record",
    "read_session",
    "list_sessions",
    "health_report",
    "startup_report",
]


def _safe(thread_id: str) -> str:
    cleaned = "".join(ch for ch in (thread_id or "") if ch.isalnum() or ch in "-_")[:80]
    return cleaned or "default"


def session_path(thread_id: str) -> Path:
    return paths.CONVERSATION_DIR / f"{_safe(thread_id)}.jsonl"


def append_record(thread_id: str, role: str, content: str, **extra: Any) -> None:
    """追加一条会话记录。写盘失败只记日志 —— 不能因为审计失败中断回答。"""
    record = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "thread_id": _safe(thread_id),
        "role": role,
        "content": content,
    }
    record.update(extra)
    try:
        paths.CONVERSATION_DIR.mkdir(parents=True, exist_ok=True)
        with session_path(thread_id).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        LOGGER.warning("会话记录写入失败 thread=%s", thread_id, exc_info=True)


def read_session(thread_id: str, limit: int = 200) -> list[dict[str, Any]]:
    path = session_path(thread_id)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    records: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def list_sessions(limit: int = 50) -> list[dict[str, Any]]:
    if not paths.CONVERSATION_DIR.is_dir():
        return []
    files = sorted(
        paths.CONVERSATION_DIR.glob("*.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    out = []
    for path in files:
        stat = path.stat()
        out.append(
            {
                "thread_id": path.stem,
                "records": sum(1 for _ in path.open(encoding="utf-8")),
                "bytes": stat.st_size,
                "updated_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            }
        )
    return out


def health_report(*, deep: bool = False) -> dict[str, Any]:
    """``/health`` 的内容。``deep=True`` 时额外探活 LLM 与数据库。"""
    from . import app_runtime, cache, config_manager, skill_bridge

    agent = app_runtime.resolve("agent")
    db_cfg = config_manager.get_db_config()
    report: dict[str, Any] = {
        "ok": True,
        "service": "mes-data-agent",
        "time": datetime.now().isoformat(timespec="seconds"),
        "uptime_s": int(time.monotonic() - app_runtime.resolve("started_at", time.monotonic())),
        "agent": {"ready": agent is not None},
        "llm": {
            "model": config_manager.get_llm_config().get("model"),
            "configured": bool(config_manager.get_llm_config().get("api_key")),
        },
        "db": db_cfg.masked(),
        "skills": len(skill_bridge.discover_skills()),
        "cache": cache.stats(),
    }
    if deep:
        from .llm_runtime import probe_llm

        report["llm"]["probe"] = probe_llm()
        report["db"]["probe"] = _probe_db()
        report["ok"] = bool(report["llm"]["probe"].get("ok")) and report["db"]["probe"].get("ok", True)
    return report


def _probe_db() -> dict[str, Any]:
    try:
        from subagents.core.sql_guard import run_readonly_sql  # type: ignore

        started = time.perf_counter()
        output = run_readonly_sql("SELECT TOP 1 name FROM sys.tables ORDER BY name")
        elapsed = int((time.perf_counter() - started) * 1000)
        ok = not output.startswith(("数据库", "无法", "未配置"))
        LOGGER.info(
            "数据库连通性探测 | ok=%s | latency_ms=%s | preview=%s",
            ok, elapsed, output.splitlines()[0][:120],
        )
        return {"ok": ok, "latency_ms": elapsed, "preview": output.splitlines()[0][:120]}
    except Exception as exc:  # noqa: BLE001
        LOGGER.exception("数据库连通性探测失败 | %s: %s", type(exc).__name__, exc)
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"[:200]}


def startup_report() -> dict[str, Any]:
    from . import skill_bridge

    skills = skill_bridge.discover_skills()
    return {
        "skills": len(skills),
        "executable_skills": sum(1 for s in skills if s.has_script),
        "project_root": str(paths.PROJECT_ROOT),
    }


def require_agent() -> Any:
    """路由层取代理；未装配时抛 503。"""
    from . import app_runtime

    agent = app_runtime.resolve("agent")
    if agent is None:
        raise api_errors.ApiError(
            api_errors.ErrorCode.AGENT_UNAVAILABLE,
            "对话代理未装配",
            hint=app_runtime.resolve("agent_error") or "检查 LLM_API_KEY 是否配置",
        )
    return agent


def iter_session_ids() -> Iterable[str]:
    if not paths.CONVERSATION_DIR.is_dir():
        return []
    return [p.stem for p in paths.CONVERSATION_DIR.glob("*.jsonl")]
