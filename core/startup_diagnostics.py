# -*- coding: utf-8 -*-
"""core.startup_diagnostics —— 启动阶段的耗时台账与外部依赖探测。

职责：
  1. ``StartupReport``：记录启动各阶段的开始/结束/耗时，最后输出一张汇总表；
  2. ``run_startup_probes``：并发探测 MySQL（MES）、归档 MySQL、TDengine、Neo4j，
     逐步骤记录成功耗时/版本/数量，失败记录 **完整堆栈**，但不阻断启动；
  3. 配置漂移检查：``core.config_manager``（env+JSON）与技能层
     ``jac_db/jac_archive/jac_ts/jac_graph``（env-only）解析出的连接目标不一致时告警。

设计约束：探测失败只影响启动汇总的 ``DEGRADED`` 标记，服务仍按现有语义继续启动。
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.metadata
import logging
import os
import platform
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from core.logging_setup import get_logger, truncate

logger = get_logger("jac_s800.startup")

__all__ = [
    "StartupReport",
    "get_startup_report",
    "log_environment_versions",
    "log_config_summary",
    "run_startup_probes",
]


# ══════════════════════════════════════════════════════════════════════
# 启动阶段台账
# ══════════════════════════════════════════════════════════════════════
@dataclass
class PhaseRecord:
    name: str
    status: str
    elapsed_ms: float
    detail: str = ""


class StartupReport:
    """启动阶段记录器（进程内单例，由 ``get_startup_report`` 获取）。"""

    def __init__(self, env: str = "") -> None:
        self.env = env
        self.started = time.monotonic()
        self.records: list[PhaseRecord] = []
        self._finished = False

    @contextlib.contextmanager
    def phase(self, name: str):
        """记录一个阶段的开始/结束；异常记录堆栈后原样抛出。"""
        started = time.monotonic()
        logger.info("[startup] phase=%s 开始", name)
        try:
            yield
        except Exception:
            elapsed = (time.monotonic() - started) * 1000
            self.add(name, "FAILED", elapsed)
            logger.exception("[startup] phase=%s 失败 | elapsed_ms=%.1f", name, elapsed)
            raise
        else:
            elapsed = (time.monotonic() - started) * 1000
            self.add(name, "OK", elapsed)
            logger.info("[startup] phase=%s 完成 | elapsed_ms=%.1f", name, elapsed)

    def add(self, name: str, status: str, elapsed_ms: float, detail: str = "") -> None:
        self.records.append(
            PhaseRecord(name=name, status=status, elapsed_ms=elapsed_ms, detail=detail)
        )

    def mark(self, name: str, status: str, elapsed_ms: float, detail: str = "") -> None:
        """直接登记一个阶段（用于探测等非 with 场景）。"""
        self.add(name, status, elapsed_ms, detail)

    def update_last(self, status: str | None = None, detail: str | None = None) -> None:
        """修正最近一个阶段的状态/说明（如 phase 内探测结果为 DEGRADED）。"""
        if not self.records:
            return
        record = self.records[-1]
        if status:
            record.status = status
        if detail is not None:
            record.detail = detail

    def finish(self) -> dict[str, Any]:
        """输出启动汇总表（幂等），返回结构化结果。"""
        if self._finished:
            return self.as_dict()
        self._finished = True
        total_ms = (time.monotonic() - self.started) * 1000
        degraded = any(r.status in ("FAILED", "DEGRADED") for r in self.records)
        status = "DEGRADED" if degraded else "OK"
        lines = [
            "================ STARTUP SUMMARY ================",
            f"env={self.env or '-'} pid={os.getpid()} total={total_ms / 1000:.2f}s status={status}",
            f"{'phase':<24} {'status':<10} elapsed",
        ]
        for record in self.records:
            detail = f"  ({record.detail})" if record.detail else ""
            lines.append(
                f"{record.name:<24} {record.status:<10} {record.elapsed_ms / 1000:.2f}s{detail}"
            )
        lines.append("=================================================")
        logger.info("\n".join(lines))
        return self.as_dict()

    def as_dict(self) -> dict[str, Any]:
        return {
            "env": self.env,
            "total_ms": round((time.monotonic() - self.started) * 1000, 1),
            "status": "DEGRADED"
            if any(r.status in ("FAILED", "DEGRADED") for r in self.records)
            else "OK",
            "phases": [
                {
                    "name": r.name,
                    "status": r.status,
                    "elapsed_ms": round(r.elapsed_ms, 1),
                    "detail": r.detail,
                }
                for r in self.records
            ],
        }


_REPORT: StartupReport | None = None


def get_startup_report(env: str | None = None) -> StartupReport:
    """获取（或初始化）进程级启动台账。"""
    global _REPORT
    if _REPORT is None:
        _REPORT = StartupReport(env or os.environ.get("JAC_ENV", ""))
    elif env and not _REPORT.env:
        _REPORT.env = env
    return _REPORT


# ══════════════════════════════════════════════════════════════════════
# 环境与依赖版本
# ══════════════════════════════════════════════════════════════════════
_PACKAGES = (
    "fastapi",
    "uvicorn",
    "starlette",
    "pydantic",
    "pymysql",
    "httpx",
    "neo4j",
    "apscheduler",
    "deepagents",
    "langchain",
    "langgraph",
)


def log_environment_versions() -> dict[str, str]:
    """记录 Python/OS/解释器/关键依赖版本（缺失项只记 WARNING）。"""
    import sys

    logger.info("[startup] 检查运行依赖")
    versions: dict[str, str] = {}
    missing: list[str] = []
    for package in _PACKAGES:
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            missing.append(package)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[startup] 读取依赖版本失败 | pkg=%s | %s: %s", package, type(exc).__name__, exc)
    if missing:
        logger.warning("[startup] 有 %d 个可选依赖缺失", len(missing))
    return versions


def log_config_summary() -> dict[str, Any]:
    """记录四类数据源的脱敏配置（不建连）。"""
    summary: dict[str, Any] = {}
    try:
        from core.config_manager import get_default_config_manager

        manager = get_default_config_manager()
        summary = manager.describe()
        logger.info("[startup] 数据源配置已加载")
    except Exception:  # noqa: BLE001 - 配置问题由 validate_environment 负责，这里只记录
        logger.exception("[startup] 数据源配置摘要读取失败")
    return summary


# ══════════════════════════════════════════════════════════════════════
# 单源探测
# ══════════════════════════════════════════════════════════════════════
def _probe_enabled() -> bool:
    raw = str(os.environ.get("JAC_STARTUP_PROBE", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off", "disabled")


def _probe_timeout() -> float:
    try:
        return max(1.0, float(os.environ.get("JAC_STARTUP_PROBE_TIMEOUT", "5")))
    except (TypeError, ValueError):
        return 5.0


def _probe_mysql(label: str, cfg: Any, timeout: float) -> dict[str, Any]:
    """MySQL/GaussDB 探测：连接 → 身份/版本 → 表数量 → 关闭。"""
    from core import db_driver

    dsn = cfg.dsn()
    started = time.monotonic()
    logger.info("[startup][probe] %s start", label)
    probe_cfg = replace(
        cfg,
        connect_timeout=max(1, min(int(getattr(cfg, "connect_timeout", 10) or 10), int(timeout))),
        read_timeout=max(1, min(int(getattr(cfg, "read_timeout", 60) or 60), int(timeout))),
    )
    conn = None
    try:
        conn = db_driver.connect(probe_cfg, autocommit=True)
        logger.info("[startup][probe] %s connected", label)
        namespace = cfg.schema or cfg.database
        with conn.cursor() as cur:
            cur.execute(db_driver.sql_identity(cfg.dialect))
            row = cur.fetchone() or {}
            cur.execute(db_driver.sql_count_tables(cfg.dialect), (namespace,))
            tables = int((cur.fetchone() or {}).get("n") or 0)
        elapsed = (time.monotonic() - started) * 1000
        logger.info("[startup][probe] %s ok elapsed_ms=%.1f", label, elapsed)
        return {
            "ok": True,
            "dsn": dsn,
            "dialect": cfg.dialect,
            "database": row.get("db"),
            "server_version": truncate(row.get("ver"), 200),
            "tables": tables,
            "elapsed_ms": round(elapsed, 1),
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("[startup][probe] %s failed type=%s elapsed_ms=%.1f",
                     label, type(exc).__name__, elapsed)
        return {
            "ok": False,
            "dsn": dsn,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": round(elapsed, 1),
        }
    finally:
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
                logger.debug("[startup][probe] %s 连接已关闭", label)


def _probe_tdengine(cfg: Any, timeout: float) -> dict[str, Any]:
    """TDengine REST 探测：版本 → STable 清单。"""
    dsn = cfg.dsn()
    started = time.monotonic()
    http_timeout = max(1.0, min(float(cfg.timeout_ms) / 1000.0, timeout))
    logger.info("[startup][probe] tdengine start")
    try:
        import httpx

        headers = {"Content-Type": "text/plain; charset=utf-8"}
        auth = None
        if cfg.token:
            headers["Authorization"] = f"Taosd {cfg.token}"
        else:
            auth = (cfg.user, cfg.password)

        with httpx.Client(timeout=http_timeout) as http:
            def _sql(query: str) -> dict[str, Any]:
                step = time.monotonic()
                resp = http.post(
                    cfg.url + "/rest/sql",
                    content=query.encode("utf-8"),
                    headers=headers,
                    auth=auth,
                )
                resp.raise_for_status()
                payload = resp.json()
                logger.debug("[startup][probe] tdengine query | status=%s", resp.status_code)
                if int(payload.get("code", 0) or 0) != 0:
                    raise RuntimeError(
                        f"TDengine code={payload.get('code')} desc={payload.get('desc')}"
                    )
                return payload

            ver = _sql("SELECT SERVER_VERSION() AS v")
            tables = _sql(f"SHOW {cfg.database}.STABLES")
            version = (ver.get("data") or [[None]])[0][0]
            stables = sorted(str(row[0]) for row in (tables.get("data") or []))
        elapsed = (time.monotonic() - started) * 1000
        logger.info("[startup][probe] tdengine ok elapsed_ms=%.1f", elapsed)
        return {
            "ok": True,
            "dsn": dsn,
            "server_version": truncate(version, 200),
            "database": cfg.database,
            "stables": stables,
            "elapsed_ms": round(elapsed, 1),
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("[startup][probe] tdengine failed type=%s elapsed_ms=%.1f",
                     type(exc).__name__, elapsed)
        return {
            "ok": False,
            "dsn": dsn,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": round(elapsed, 1),
        }


def _probe_neo4j(cfg: Any, timeout: float) -> dict[str, Any]:
    """Neo4j 探测：verify_connectivity → RETURN 1 → 节点/关系/label 数。"""
    dsn = cfg.dsn()
    started = time.monotonic()
    logger.info("[startup][probe] neo4j start")
    try:
        from core.config_manager import neo4j_driver

        driver = neo4j_driver()
        driver.verify_connectivity()
        logger.info(
            "[startup][probe] neo4j 连接成功 | elapsed_ms=%.1f",
            (time.monotonic() - started) * 1000,
        )
        with driver.session(database=cfg.database) as session:
            one = session.run("RETURN 1 AS ok").single()
            nodes = session.run("MATCH (n) RETURN count(n) AS c").single()["c"]
            rels = session.run("MATCH ()-[r]->() RETURN count(r) AS c").single()["c"]
            labels = sorted(
                str(r["label"]) for r in session.run("CALL db.labels() YIELD label RETURN label")
            )
        elapsed = (time.monotonic() - started) * 1000
        logger.info("[startup][probe] neo4j ok elapsed_ms=%.1f", elapsed)
        return {
            "ok": bool(one and one.get("ok") == 1),
            "dsn": dsn,
            "database": cfg.database,
            "nodes": int(nodes),
            "relationships": int(rels),
            "labels": labels,
            "elapsed_ms": round(elapsed, 1),
        }
    except Exception as exc:  # noqa: BLE001
        elapsed = (time.monotonic() - started) * 1000
        logger.error("[startup][probe] neo4j failed type=%s elapsed_ms=%.1f",
                     type(exc).__name__, elapsed)
        return {
            "ok": False,
            "dsn": dsn,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_ms": round(elapsed, 1),
        }


# ══════════════════════════════════════════════════════════════════════
# 配置漂移检查
# ══════════════════════════════════════════════════════════════════════
def _tuple_of(cfg: dict[str, Any] | Any, keys: tuple[str, ...]) -> tuple[Any, ...]:
    if isinstance(cfg, dict):
        return tuple(cfg.get(key) for key in keys)
    return tuple(getattr(cfg, key, None) for key in keys)


def _check_config_drift() -> None:
    """比较 core（env+JSON）与技能层（env-only）的连接目标，不一致时告警。"""
    try:
        from core.config_manager import (
            get_db_config,
            get_neo4j_config,
            get_tdengine_config,
        )

        checks: list[tuple[str, Any, Any, tuple[str, ...]]] = []

        # MES MySQL
        cfg = get_db_config("mysql")
        try:
            import jac_db  # type: ignore[import-not-found]

            checks.append(("mysql", cfg, jac_db.db_config(), ("dialect", "host", "port", "database")))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[startup] 技能层 jac_db 配置不可用（%s: %s）", type(exc).__name__, exc)

        # 归档 MySQL
        cfg_archive = get_db_config("archive_mysql")
        try:
            import jac_archive  # type: ignore[import-not-found]

            checks.append(
                ("archive_mysql", cfg_archive, jac_archive.archive_config(),
                 ("dialect", "host", "port", "database"))
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[startup] 技能层 jac_archive 配置不可用（%s: %s）", type(exc).__name__, exc)

        # TDengine
        cfg_td = get_tdengine_config()
        try:
            import jac_ts  # type: ignore[import-not-found]

            td_skill = jac_ts.td_config()
            td_skill["url"] = str(td_skill.get("url", "")).rstrip("/")
            checks.append(("tdengine", cfg_td, td_skill, ("url", "database")))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[startup] 技能层 jac_ts 配置不可用（%s: %s）", type(exc).__name__, exc)

        # Neo4j（技能层只看 env；未显式设置时视为与 core 一致）
        cfg_neo = get_neo4j_config()
        env_uri = os.environ.get("JAC_NEO4J_URI")
        if env_uri:
            checks.append(
                ("neo4j", cfg_neo, {"uri": env_uri, "database": os.environ.get("JAC_NEO4J_DATABASE", cfg_neo.database)},
                 ("uri", "database"))
            )

        for name, core_cfg, skill_cfg, keys in checks:
            core_values = _tuple_of(core_cfg, keys)
            skill_values = _tuple_of(skill_cfg, keys)
            if core_values != skill_values:
                logger.warning(
                    "[startup] 配置漂移 | source=%s core=%s skills=%s "
                    "（core 走 env+JSON，技能层走 env-only；请确认是否预期）",
                    name, core_values, skill_values,
                )
            else:
                logger.debug("[startup] 配置一致 | source=%s values=%s", name, core_values)
    except Exception:  # noqa: BLE001 - 诊断逻辑绝不影响启动
        logger.exception("[startup] 配置漂移检查失败")


# ══════════════════════════════════════════════════════════════════════
# 汇总探测
# ══════════════════════════════════════════════════════════════════════
def run_startup_probes() -> dict[str, Any]:
    """并发探测四个数据源；永不抛异常，返回结构化结果。

    Returns::

        {"ok": bool, "skipped": bool, "checks": {...}, "elapsed_ms": float}
    """
    if not _probe_enabled():
        logger.info("[startup][probe] 启动探测已关闭（JAC_STARTUP_PROBE=0）")
        return {"ok": True, "skipped": True, "checks": {}, "elapsed_ms": 0.0}

    started = time.monotonic()
    timeout = _probe_timeout()

    try:
        from core.config_manager import (
            get_db_config,
            get_neo4j_config,
            get_tdengine_config,
        )
    except Exception:  # noqa: BLE001
        logger.exception("[startup][probe] 无法读取数据源配置，跳过探测")
        return {"ok": False, "skipped": True, "checks": {}, "elapsed_ms": 0.0}

    # 配置解析阶段单独计时（配置错误通常会在这里暴露）
    config_started = time.monotonic()
    try:
        mysql_cfg = get_db_config("mysql")
        archive_cfg = get_db_config("archive_mysql")
        td_cfg = get_tdengine_config()
        neo_cfg = get_neo4j_config()
        logger.info(
            "[startup][probe] 配置解析完成 | elapsed_ms=%.1f",
            (time.monotonic() - config_started) * 1000,
        )
    except Exception:  # noqa: BLE001
        logger.exception("[startup][probe] 数据源配置解析失败")
        return {"ok": False, "skipped": False, "checks": {}, "elapsed_ms": 0.0}

    tasks: dict[str, Callable[[], dict[str, Any]]] = {
        "mysql": lambda: _probe_mysql("mysql", mysql_cfg, timeout),
        "archive_mysql": lambda: _probe_mysql("archive_mysql", archive_cfg, timeout),
        "tdengine": lambda: _probe_tdengine(td_cfg, timeout),
        "neo4j": lambda: _probe_neo4j(neo_cfg, timeout),
    }

    results: dict[str, dict[str, Any]] = {}
    pool = ThreadPoolExecutor(max_workers=len(tasks), thread_name_prefix="jac-probe")
    futures = {pool.submit(fn): name for name, fn in tasks.items()}
    done, not_done = wait(futures, timeout=timeout + 2.0)
    for future in done:
        name = futures[future]
        try:
            results[name] = future.result()
        except Exception as exc:  # noqa: BLE001
            logger.exception("[startup][probe] %s 探测线程异常", name)
            results[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    for future in not_done:
        name = futures[future]
        future.cancel()
        logger.error(
            "[startup][probe] %s 探测超时（>%.1fs），已标记 DEGRADED",
            name, timeout + 2.0,
        )
        results[name] = {"ok": False, "error": f"timeout(>{timeout + 2.0:.1f}s)"}
    # 不等待卡住的线程，避免拖住启动
    pool.shutdown(wait=False)

    _check_config_drift()

    elapsed = (time.monotonic() - started) * 1000
    ok_count = sum(1 for value in results.values() if value.get("ok"))
    failed = [name for name, value in results.items() if not value.get("ok")]
    if failed:
        logger.error(
            "[startup][probe] 汇总 | %d/%d OK, failed=%s elapsed_ms=%.1f",
            ok_count, len(results), failed, elapsed,
        )
    else:
        logger.info(
            "[startup][probe] 汇总 | %d/%d OK elapsed_ms=%.1f",
            ok_count, len(results), elapsed,
        )
    return {
        "ok": not failed,
        "skipped": False,
        "checks": results,
        "failed": failed,
        "elapsed_ms": round(elapsed, 1),
    }
