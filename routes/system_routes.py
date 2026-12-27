# -*- coding: utf-8 -*-
"""routes.system_routes —— 系统接口：健康检查、元信息、字典、技能、下载。

``/health`` 是运维与冒烟测试的唯一入口，因此它**必须永不 500**：任何子检查
（数据库连通、字典指纹、技能索引）失败都降级成字段里的 ``ok: false``，而不是
让整个请求挂掉。

两级健康检查：

    GET /health          轻量，进程内即可回答（不连数据库），< 5ms
    GET /health?deep=1   深度，真实 ping MySQL / TDengine / Neo4j，约 0.3–1s
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from core import app_runtime
from core.build_info import build_info
from core.paths import PROJECT_ROOT, ensure_skill_path

logger = logging.getLogger("jac_s800.system")
router = APIRouter(tags=["system"])

APP_VERSION = "1.0.0"
SERVICE_NAME = "江淮涂装车间工艺质量分析 Agent"

#: 上一次 /health 的总体状态（只在状态变化时写日志，避免 5s 轮询刷屏）
_LAST_HEALTH_STATUS: str | None = None


def _safe_relative(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


# ============================================================
# /health
# ============================================================
@router.get("/health")
def health(deep: int = Query(0, description="1 = 额外 ping 三个数据源")):
    """服务健康状态。永不抛异常，所有子检查失败都降级为字段。"""
    agent = app_runtime.resolve("agent")
    try:
        build = build_info(str(app_runtime.resolve("APP_VERSION", APP_VERSION)))
    except Exception:  # noqa: BLE001 —— 指纹失败不能让 /health 挂掉
        build = {}
    payload: dict[str, Any] = {
        "status": "ok",
        "service": SERVICE_NAME,
        "version": app_runtime.resolve("APP_VERSION", APP_VERSION),
        "build": build,
        "agent_ready": agent is not None,
        "port": app_runtime.resolve("PORT", None),
        "runtime_symbols": app_runtime.snapshot(),
        "checks": {},
    }

    # ⓪ 运行环境与配置来源：排障时第一眼要确认「连的到底是哪套库」
    try:
        from core import config_env

        sources = config_env.describe_sources()
        payload["env"] = config_env.current_env()
        payload["config"] = {
            "profile_dir": _safe_relative(Path(sources["profile_dir"])),
            "profile_active": sources["profile_active"],
            # 只回相对路径，不回内容：/health 是开放接口，口令不能从这里泄漏
            "dotenv": [_safe_relative(Path(p)) for p in sources["dotenv_files"]],
            "files": {
                name: _safe_relative(Path(info["profile"] if info["profile_active"] else info["base"]))
                for name, info in sources["config_files"].items()
            },
        }
        payload["checks"]["config_env"] = {"ok": True, "env": payload["env"]}
    except Exception as e:  # noqa: BLE001
        payload["checks"]["config_env"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        logger.debug("health 子检查失败 | config_env", exc_info=True)

    # ⓪之二 启动期建库结果（此前只绑定不暴露，失败只能翻日志）
    try:
        db_init = app_runtime.resolve("db_init_result", None)
        if isinstance(db_init, dict):
            payload["checks"]["db_init"] = {
                "ok": bool(db_init.get("ok")),
                "database": db_init.get("database"),
                "tables": len(db_init.get("tables") or []),
                "failed": list((db_init.get("failed") or {}).keys()),
                "hooks": db_init.get("hooks") or {},
            }
    except Exception:  # noqa: BLE001
        logger.debug("health 子检查失败 | db_init", exc_info=True)

    # ⓪之三 启动探测结果（MySQL/TDengine/Neo4j 的脱敏状态）
    try:
        probes = app_runtime.resolve("startup_probes", None)
        if isinstance(probes, dict):
            checks = probes.get("checks") or {}
            payload["checks"]["startup_probes"] = {
                "ok": bool(probes.get("ok")),
                "skipped": bool(probes.get("skipped")),
                "failed": list(probes.get("failed") or []),
                "sources": {
                    name: {"ok": bool(info.get("ok")), "error": info.get("error")}
                    for name, info in checks.items()
                },
            }
    except Exception:  # noqa: BLE001
        logger.debug("health 子检查失败 | startup_probes", exc_info=True)

    # ① LLM 配置（不联网）
    try:
        from core import llm_runtime

        info = llm_runtime.describe()
        payload["llm"] = info
        payload["checks"]["llm_key"] = {"ok": info["api_key_configured"], "model": info["model"]}
    except Exception as e:  # noqa: BLE001
        payload["checks"]["llm_key"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ② 字典指纹（读盘，~5ms）
    try:
        ensure_skill_path()
        import jac_dict  # type: ignore

        verify = jac_dict.verify_all()
        bad = {k: v["status"] for k, v in verify.items() if v.get("status") != "ok"}
        payload["dictionaries"] = verify
        payload["checks"]["dictionaries"] = {"ok": not bad, "bad": bad}
    except Exception as e:  # noqa: BLE001
        payload["checks"]["dictionaries"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ③ 技能索引（读盘）
    try:
        from core import skill_bridge

        skills = skill_bridge.skill_index()
        payload["skills"] = [s.as_dict() for s in skills]
        payload["checks"]["skills"] = {
            "ok": all(not s.frontmatter_error for s in skills),
            "n": len(skills),
            "bad": [s.name for s in skills if s.frontmatter_error],
        }
    except Exception as e:  # noqa: BLE001
        payload["checks"]["skills"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ③之二 子 Agent 清单（读运行期符号，无 IO）
    # 降级项（提示词缺失/过短/name 重复）在这里显式暴露：否则只会表现成
    # "主 Agent 从来不派单"，没有任何报错可查。
    try:
        names = app_runtime.resolve("SUBAGENT_NAMES", []) or []
        errs = app_runtime.resolve("SUBAGENT_LOAD_ERRORS", []) or []
        payload["subagents"] = {"names": list(names), "n": len(names), "errors": list(errs)}
        payload["checks"]["subagents"] = {"ok": not errs, "n": len(names), "bad": list(errs)}
    except Exception as e:  # noqa: BLE001
        payload["checks"]["subagents"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ③之三 /api/v1 路由树自检（纯内存遍历，无 IO）
    # 目的：重构或拆分模块时若误删了前端依赖的端点，这里立刻变红，
    # 而不是等到前端某个页面白屏才发现。
    try:
        from routes.api_v1 import stats as api_v1_stats

        info = api_v1_stats()
        payload["api_v1"] = info
        payload["checks"]["api_v1"] = {
            "ok": not info.get("missing"),
            "n_endpoints": info["n_endpoints"],
            "n_required": info["n_required"],
            "missing": info.get("missing", []),
        }
    except Exception as e:  # noqa: BLE001
        payload["checks"]["api_v1"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ④ 数据源连通（仅 deep=1，慢）
    if deep:
        try:
            from core import config_manager

            pings = config_manager.ping_all()
            payload["stores"] = pings
            payload["checks"]["stores"] = {
                "ok": all(bool(v.get("ok")) for v in pings.values() if isinstance(v, dict)),
            }
        except Exception as e:  # noqa: BLE001
            payload["checks"]["stores"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    if not payload["agent_ready"]:
        payload["status"] = "degraded"
    if any(c.get("ok") is False for c in payload["checks"].values()):
        payload["status"] = "degraded" if payload["agent_ready"] else "unhealthy"

    global _LAST_HEALTH_STATUS
    if payload["status"] != _LAST_HEALTH_STATUS:
        failed = [
            name for name, check in payload["checks"].items()
            if isinstance(check, dict) and check.get("ok") is False
        ]
        logger.info(
            "健康状态变化 | %s -> %s | agent_ready=%s failed=%s deep=%s",
            _LAST_HEALTH_STATUS or "-", payload["status"],
            payload["agent_ready"], failed, bool(deep),
        )
        _LAST_HEALTH_STATUS = payload["status"]

    return JSONResponse(payload)


def _neo4j_meta() -> dict[str, Any]:
    """车门拧紧图谱规模：优先读 Neo4j，不可用时退回逻辑图谱快照。"""
    try:
        from skills._shared import jac_graph  # noqa: PLC0415

        stats = jac_graph.stats()
        labels = stats.get("labels") or {}
        rels = stats.get("relationships") or {}
        return {
            "labels": len(labels), "nodes": sum(int(v or 0) for v in labels.values()),
            "relationships": sum(int(v or 0) for v in rels.values()),
            "namespace": "Tightening*", "source": "neo4j",
        }
    except Exception:  # noqa: BLE001 - /meta 不因 Neo4j 不可用而失败
        try:
            from services import knowledge  # noqa: PLC0415

            stats = knowledge.stats()
            return {
                "labels": 8, "nodes": int(stats.get("节点合计") or 0),
                "relationships": int(stats.get("关系合计") or 0),
                "namespace": "Tightening*", "source": "logical-snapshot",
            }
        except Exception:  # noqa: BLE001
            return {"labels": 8, "nodes": 0, "relationships": 0,
                    "namespace": "Tightening*", "source": "unavailable"}


# ============================================================
# /meta —— 数据元信息手册的结构化版本
# ============================================================
@router.get("/meta")
def meta():
    """服务与数据资产的元信息（字典规模、点位清单、技能清单、口径铁律）。"""
    out: dict[str, Any] = {
        "service": SERVICE_NAME,
        "version": app_runtime.resolve("APP_VERSION", APP_VERSION),
        "docs": ["docs/数据元信息手册.md", "docs/元数据字典速查.md"],
        "stores": {
            "mysql": {"database": "jac_paint_mes", "tables": 24, "main_table": "mes_paint_param_result"},
            "tdengine": {"database": "paint_ts", "supertables": 5, "metric_columns": 8},
            "neo4j": _neo4j_meta(),
        },
        "red_lines": [
            "设备测点在 TDengine 宽表（测点是列名），涂装参数结果只在 MySQL —— 两者不可相加",
            "规格限只来自 conf/jac_spec_limits.json，禁止用 ±3σ 反推",
            "永不输出 OEE 整数值，只给三因子就绪度",
            "TDengine ``st_equip_metric`` 一行为一台设备一个时刻，``rowCount`` ≠ 测点读数",
            "良率分母是 79 个生产日，不是 92 个日历日",
            "mes_paint_curve_feature 只保留约 20% 的 OK 曲线，不能算 NOK 率",
            "涂装缺陷码 10 个：D-PRT / D-ORO / D-SAG / D-COL / D-CRA / D-PIN / D-BLM / D-ADH / D-GLS / D-SEAL",
            "相关系数 |r| < 0.5 时不给方向结论",
            "快照表（supplier_profile / equipment_health）按业务键取最新 snapshot_date",
            "追溯召回数量 ≠ 异常规模",
        ],
    }
    try:
        ensure_skill_path()
        import jac_dict  # type: ignore

        out["dictionaries"] = jac_dict.verify_all()
        out["points"] = {
            "n": len(jac_dict.point_ids()),
            "processes": jac_dict.processes(),
            "ids": jac_dict.point_ids(),
        }
    except Exception as e:  # noqa: BLE001
        out["dictionaries_error"] = f"{type(e).__name__}: {e}"
    try:
        from core import skill_bridge

        out["skills"] = skill_bridge.list_skills()
    except Exception as e:  # noqa: BLE001
        out["skills_error"] = f"{type(e).__name__}: {e}"
    return JSONResponse(out)


# ============================================================
# /dict/{name} —— 直接读字典文件
# ============================================================
@router.get("/dict/{name}")
def get_dict(name: str):
    """返回 ``dict/<name>.json`` 或 ``conf/<name>.json`` 的内容。

    name 只允许字母数字、下划线与连字符，杜绝路径穿越。
    """
    if not name.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(status_code=400, detail="字典名只允许字母数字与 _-")
    try:
        ensure_skill_path()
        import jac_dict  # type: ignore

        key = {"spec": "spec"}.get(name, name)
        if key not in jac_dict.DICTS:
            raise HTTPException(
                status_code=404,
                detail=f"未知字典 {name!r}；可用：{sorted(jac_dict.DICTS)}",
            )
        return JSONResponse({"ok": True, "name": key, "data": jac_dict.load(key)})
    except HTTPException:
        raise
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}") from e


# ============================================================
# /skills —— 技能清单
# ============================================================
@router.get("/skills")
def skills():
    """技能清单（名称、描述、脚本入口、frontmatter 校验状态）。"""
    from core import skill_bridge

    return JSONResponse({"ok": True, "skills": skill_bridge.list_skills()})


# ============================================================
# /download —— 白名单目录内文件下载
# ============================================================
@router.get("/download")
def download_removed():
    """旧的文件路径下载入口已移除；所有文件必须通过服务端 ID 下载。"""
    raise HTTPException(
        status_code=410,
        detail="按路径下载已移除，请使用文件/附件/报告 ID 下载",
    )
