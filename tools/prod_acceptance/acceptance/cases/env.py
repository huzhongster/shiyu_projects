# -*- coding: utf-8 -*-
"""ENV-001：目标环境与 GaussDB 身份预检。"""
from __future__ import annotations

from ..context import CaseContext
from ..gauss import DbUnavailable
from ..models import CaseSpec, Outcome


def run(ctx: CaseContext) -> Outcome:
    resp = ctx.http.request("GET", "/health", query={"deep": 1})
    # /health 是独立结构，不使用统一业务包络
    body = resp.envelope or {}
    ctx.check(
        "健康检查 HTTP 状态",
        resp.status == 200 and bool(body.get("status")),
        expected="HTTP 200 且包含 status",
        actual=f"HTTP {resp.status}，status={body.get('status')}",
        severity=1,
    )
    ctx.check(
        "服务未处于 unhealthy",
        body.get("status") in ("ok", "degraded"),
        expected="ok 或 degraded",
        actual=str(body.get("status")),
        severity=1,
    )
    expected_env = ctx.config.target.expected_app_env
    ctx.check(
        "应用环境标识",
        str(body.get("env") or "") == expected_env,
        expected=expected_env,
        actual=str(body.get("env") or "缺失"),
        severity=1,
    )
    expected_version = ctx.config.target.expected_version
    if expected_version:
        ctx.check(
            "应用版本",
            str(body.get("version") or "") == expected_version,
            expected=expected_version,
            actual=str(body.get("version") or "缺失"),
            severity=2,
        )
    else:
        ctx.info("应用版本", str(body.get("version") or "未提供"))

    checks = body.get("checks") if isinstance(body.get("checks"), dict) else {}
    db_init = checks.get("db_init")
    if isinstance(db_init, dict):
        ctx.check(
            "启动期建库结果",
            bool(db_init.get("ok")),
            expected="ok=true",
            actual=f"ok={db_init.get('ok')}，failed={db_init.get('failed')}",
            severity=2,
        )
    stores = checks.get("stores")
    if isinstance(stores, dict):
        ctx.check(
            "深度探测数据源",
            bool(stores.get("ok")),
            expected="所有已配置数据源可达",
            actual=f"ok={stores.get('ok')}，failed={stores.get('failed')}",
            severity=2,
        )
    ctx.info(
        "智能体可用性",
        "可用" if body.get("agent_ready") else "不可用（不阻断基础接口）",
    )

    db_info: dict = {}
    if not ctx.db.configured:
        ctx.check(
            "GaussDB 核对连接",
            False,
            expected="配置只读 GaussDB 连接",
            actual="未配置",
            detail="无法确认目标为 GaussDB，也无法核对数据库结构",
            severity=2,
        )
    else:
        try:
            db_info = ctx.db.preflight()
        except DbUnavailable as exc:
            ctx.check(
                "GaussDB 只读预检",
                False,
                expected="连接成功并识别为 GaussDB",
                actual=str(exc),
                severity=2,
            )
        else:
            ctx.check(
                "数据库类型为 GaussDB",
                bool(db_info.get("isGaussDB")),
                expected="GaussDB（非 MySQL）",
                actual=(db_info.get("serverVersion") or "")[:120],
                severity=1,
            )
            s = ctx.db.settings
            assert s is not None
            ctx.check(
                "核对数据库名称",
                db_info.get("database") == s.database,
                expected=s.database,
                actual=str(db_info.get("database")),
                severity=2,
            )
            found = set(db_info.get("schemasFound") or [])
            ctx.check(
                "GaussDB schema 存在",
                {s.archive_schema, s.mes_schema}.issubset(found),
                expected=f"{s.archive_schema}、{s.mes_schema}",
                actual="、".join(sorted(found)) or "未发现",
                severity=2,
            )
            ctx.check(
                "数据库账号只读",
                bool(db_info.get("readOnlyAccount")),
                expected="对归档表无 INSERT/UPDATE/DELETE 权限",
                actual=(
                    "只读" if db_info.get("readOnlyAccount")
                    else f"存在写权限：{db_info.get('writablePrivileges')}"
                ),
                severity=2,
            )
            app_db = (db_init or {}).get("database") if isinstance(db_init, dict) else None
            if app_db:
                ctx.check(
                    "应用与核对使用同一数据库名",
                    str(app_db) == str(db_info.get("database")),
                    expected=str(app_db),
                    actual=str(db_info.get("database")),
                    detail="只读模式下只能比对数据库名，不能证明是同一实例",
                    severity=2,
                )
            else:
                ctx.info(
                    "应用数据库绑定",
                    "应用未暴露数据库名，只读模式下无法独立证明与核对连接是同一实例",
                )

    ctx.outcome.evidence.update(
        {
            "healthStatus": body.get("status"),
            "appVersion": body.get("version"),
            "appEnv": body.get("env"),
            "build": body.get("build") if isinstance(body.get("build"), dict) else None,
            "agentReady": body.get("agent_ready"),
            "db": {
                "isGaussDB": db_info.get("isGaussDB"),
                "serverVersion": db_info.get("serverVersion"),
                "database": db_info.get("database"),
                "schemas": db_info.get("schemasFound"),
                "readOnlyAccount": db_info.get("readOnlyAccount"),
            },
        }
    )
    return ctx.outcome


ENV_CASE = CaseSpec(
    id="ENV-001",
    name="生产目标与 GaussDB 环境预检",
    module="测试环境",
    l1="环境与部署",
    l2="生产环境确认",
    point="生产标识、GaussDB 类型、schema 与只读账号",
    test_content="确认真实目标为生产环境，数据库为 GaussDB M 兼容模式，应用与数据库标识一致，依赖可用",
    section="2、3",
    profiles=("readonly", "preprod-write"),
    endpoints=("/health",),
    read_only=True,
    max_requests=5,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="生产目标、应用环境与 GaussDB 配置一致且可核验",
    priority="高",
    run=run,
)
