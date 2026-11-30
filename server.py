# -*- coding: utf-8 -*-
"""峰梅 MES 数据智能体 —— 服务装配入口（组合根）。

本文件**只做装配**，不含业务逻辑。装配顺序（导入顺序是硬约束）：

    P0  加载 .env → ``core.paths``（PATH / sys.path 注入、建目录）
    P1  FastAPI + CORS + GZip + 统一错误信封
    P2  挂载 ``/api/v1``（确定性接口，不依赖 LLM）与 ``/chat``（SSE）、系统接口
    P3  运行期符号绑定（``core.app_runtime``）
    P4  Deep Agent 装配（失败**不阻断启动**，只让 ``/chat`` 返回 503）

为什么 agent 装配失败也要起服务：现场最常见的故障就是"密钥没配"或"子代理某个
prompt 少了"。如果启动即崩，运维连 ``/health`` 都拿不到，只能翻日志。降级后
``GET /health`` 直接告诉你 ``llm.configured=false`` 与 ``agent.ready=false``。
"""
from __future__ import annotations

import logging
import os
import time

PROJECT_ROOT_GUESS = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv(path: str) -> None:
    """极简 .env 加载：只支持 ``KEY=VALUE`` 与 ``#`` 注释，已存在的变量优先。

    不引入第三方依赖，保证 ``python server.py`` 直跑时也能读到配置。
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key.startswith("export "):
                    key = key[len("export ") :].strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except FileNotFoundError:
        pass


_load_dotenv(os.path.join(PROJECT_ROOT_GUESS, ".env"))

# ── 1. 路径注入必须最先执行 ─────────────────────────────────────
from core.paths import (  # noqa: E402
    CONVERSATION_DIR,
    DOWNLOAD_ROOTS,
    LOG_DIR,
    OUTPUT_DIR,
    PROJECT_ROOT,
    REPORT_DIR,
    UPLOAD_DIR,
)

from core.config_manager import server_settings  # noqa: E402
from core.logging_setup import (  # noqa: E402
    RequestLoggingMiddleware,
    install_exception_hooks,
    setup_logging,
)

_SETTINGS = server_settings()
LOG_FILE = setup_logging(_SETTINGS["log_level"])
LOGGER = logging.getLogger("mes.server")
LOGGER.info(
    "进程启动 | pid=%s | cwd=%s | python=%s",
    os.getpid(),
    os.getcwd(),
    os.sys.executable,
)
LOGGER.info(
    "服务配置 | host=%s | port=%s | log_level=%s | cors=%s | reload=%s | log_file=%s",
    _SETTINGS["host"], _SETTINGS["port"], _SETTINGS["log_level"],
    _SETTINGS["cors_origins"], _SETTINGS["reload"], LOG_FILE or "console-only",
)
LOGGER.info(
    "路径配置 | root=%s | log=%s | upload=%s | output=%s | reports=%s | conversations=%s",
    PROJECT_ROOT, LOG_DIR, UPLOAD_DIR, OUTPUT_DIR, REPORT_DIR, CONVERSATION_DIR,
)

# ── 2. 第三方框架 ───────────────────────────────────────────────
from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

# ── 3. 本项目 ───────────────────────────────────────────────────
from core import app_runtime  # noqa: E402
from core.api_errors import ApiError  # noqa: E402
from core.sse_gzip import SSEAwareGZipMiddleware  # noqa: E402
from routes import ai_efficiency_routes, chat_routes, system_routes, usage_routes  # noqa: E402
from routes import oee_routes, quality_routes, ts_routes  # noqa: E402
from routes.api_v1 import API_V1_PREFIX, router as api_v1_router  # noqa: E402
from routes.api_v1.envelope import register_error_handlers  # noqa: E402

APP_VERSION = "0.1.0"
SERVICE_NAME = "峰梅 MES 数据智能体"
PORT = int(_SETTINGS["port"])

app_runtime.bind_many(
    {
        "PROJECT_ROOT": PROJECT_ROOT,
        "DOWNLOAD_ROOTS": DOWNLOAD_ROOTS,
        "LOG_DIR": LOG_DIR,
        "OUTPUT_DIR": OUTPUT_DIR,
        "REPORT_DIR": REPORT_DIR,
        "UPLOAD_DIR": UPLOAD_DIR,
        "CONVERSATION_DIR": CONVERSATION_DIR,
        "APP_VERSION": APP_VERSION,
        "SERVICE_NAME": SERVICE_NAME,
        "PORT": PORT,
        "started_at": time.monotonic(),
    }
)

app = FastAPI(
    title=SERVICE_NAME,
    description=(
        "峰梅集团 HSMES 电池 MES（153 表 / 2862 字段）的数据智能体服务。"
        "提供 SSE 流式对话（多子代理 + 技能）、只读 SQL 取数、数据字典检索、"
        "追溯/OEE/质量分析 SQL 生成、DDL 变更影响评估；不含前端页面。"
    ),
    version=APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

_cors = [item.strip() for item in str(_SETTINGS["cors_origins"]).split(",") if item.strip()]
_cors_wildcard = not _cors or _cors == ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors or ["*"],
    # 通配 origin 不能同时开 credentials（浏览器规范 + 任意站点可读风险）。
    # 生产要在 MES_CORS_ORIGINS 里列明确域名后才启用 cookie/凭据。
    allow_credentials=not _cors_wildcard,
    allow_methods=["*"],
    allow_headers=["*"],
    # 下载接口前端要从 Content-Disposition 里取中文文件名；跨域不 expose 就读到 null
    expose_headers=[
        "Content-Disposition", "Content-Length", "X-Trace-Id", "X-Request-Id",
    ],
)
# add_middleware 后加者在**外层**：gzip 包住 CORS，压缩响应也带 CORS 头。
#
# 用 SSEAwareGZipMiddleware 而不是原生 GZipMiddleware：原生实现对流式响应
# 从不 flush（GzipFile 内部还有一层 deflate 缓冲），几百字节的 SSE 帧会被攒到
# 流结束才一次性发出 —— 前端看到的就是「回答完毕才显示」。详见 core/sse_gzip.py。
app.add_middleware(SSEAwareGZipMiddleware, minimum_size=1024)
# 最后添加者在最外层：请求日志覆盖 CORS/GZip/SSE，且纯 ASGI 不会缓冲流
app.add_middleware(RequestLoggingMiddleware)

register_error_handlers(app)

app.include_router(system_routes.router)
app.include_router(chat_routes.router)
app.include_router(api_v1_router)
# 长城同名的两组接口：/api/usage/* 与 /api/ai-efficiency/*（返回 {success,data}）
app.include_router(usage_routes.router)
app.include_router(ai_efficiency_routes.router)
# 长城整段复用的三族接口：时序 / 质量中心 / OEE。
# 注意顺序：/api/ts 与 /api/quality 是**裸对象**，/api/v1/* 是信封，两者路径
# 不重叠，但 /api/ts/devices/{id}/points 之类带多层路径，注册在 api_v1 之后
# 更安全（先让带固定前缀的匹配完再说）。
app.include_router(ts_routes.router)
app.include_router(quality_routes.router)
app.include_router(oee_routes.router)
LOGGER.info(
    "路由注册完成 | routes=%d | system + chat + api_v1 + usage + ai-efficiency + ts + quality + oee",
    len(app.routes),
)


@app.get("/", include_in_schema=False)
def index() -> dict[str, object]:
    return {
        "service": SERVICE_NAME,
        "version": APP_VERSION,
        "api": API_V1_PREFIX,
        "docs": "/docs",
        "health": "/health",
        "chat": "POST /chat/stream (SSE)",
    }


# ── 4.1 把构建产物挂到 /app（有 dist 就挂，MES_SERVE_SPA=0 才关）───────
# 容器里由 Nginx 服务 ``frontend/dist``（见 docker/nginx.conf）；本机想直接看构建
# 结果（不装 nginx、也不开 Vite dev）时访问 ``http://127.0.0.1:8021/app/``。
#
# 默认「有 dist 就挂」，而不是「必须先设 MES_SERVE_SPA=1」：``/app`` 这条 URL 已经
# 发给使用方，一旦某个进程漏设环境变量，整站就退化成一行 404 JSON —— 「页面打不
# 开、接口也不通」这种最难自查的故障。现在只有显式 ``MES_SERVE_SPA=0`` 才跳过。
#
# 挂在 ``/app`` 而不是 ``/`` 的两点原因：``/`` 已经是元信息 JSON（监控在用）；
# Vite ``base='./'`` + hash 路由，子路径下资源与路由都不用改。
_DIST_DIR = os.path.join(PROJECT_ROOT_GUESS, "frontend", "dist")


class _SpaStaticFiles(StaticFiles):
    """静态托管 + 缓存策略。

    构建产物文件名带 hash，可以长缓存；但 ``index.html`` 一旦被浏览器缓存住，
    重新构建后它引用的 chunk 名已经不存在，用户看到的就是「外壳能开、页面打不
    开、接口也调不到」。所以 HTML 一律 ``no-cache``（每次回源校验，304 很便
    宜），带 hash 的 assets 才 immutable。
    """

    async def get_response(self, path, scope):  # type: ignore[override]
        response = await super().get_response(path, scope)
        if path.endswith(".html") or path in {"", "."}:
            response.headers["Cache-Control"] = "no-cache"
        else:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


if os.getenv("MES_SERVE_SPA", "1").strip().lower() not in {"0", "false", "no", "off"}:
    if os.path.isfile(os.path.join(_DIST_DIR, "index.html")):
        app.mount("/app", _SpaStaticFiles(directory=_DIST_DIR, html=True), name="spa")
        LOGGER.info("已挂载构建产物 | /app -> %s", _DIST_DIR)
    else:
        LOGGER.warning("找不到 %s，跳过静态挂载（先在 frontend 里 npm run build）", _DIST_DIR)


# ── 5. Deep Agent 装配 ──────────────────────────────────────────
def _build_agent() -> None:
    """装配主代理；失败时只记录原因，服务继续提供确定性接口。"""
    from core.agent_factory import AgentUnavailable, build_agent, agent_status

    started = time.monotonic()
    LOGGER.info("开始装配主代理 | 使用 skills/ 目录全部技能")
    try:
        agent = build_agent()
    except AgentUnavailable as exc:
        LOGGER.warning("代理未装配（服务降级运行）| %s", exc)
        app_runtime.bind("agent", None)
        app_runtime.bind("agent_error", str(exc))
        return
    except Exception as exc:  # noqa: BLE001 - 启动期兜底，不能让服务起不来
        LOGGER.exception("代理装配出现意外异常，服务降级运行")
        app_runtime.bind("agent", None)
        app_runtime.bind("agent_error", f"{type(exc).__name__}: {exc}")
        return
    app_runtime.bind("agent", agent)
    app_runtime.bind("agent_error", None)
    status = agent_status(agent)
    LOGGER.info(
        "代理装配完成 | %.2fs | %s | graph_nodes=%s",
        time.monotonic() - started,
        status.get("type"),
        status.get("graph_nodes"),
    )


@app.on_event("startup")
def _on_startup() -> None:
    from core import scheduler, skill_bridge
    from core.llm_runtime import describe_llm

    install_exception_hooks()
    skills = skill_bridge.discover_skills()
    for skill in skills:
        LOGGER.debug(
            "技能已加载 | name=%s | executable=%s | path=%s",
            getattr(skill, "name", "?"), getattr(skill, "has_script", False),
            getattr(skill, "path", ""),
        )
    LOGGER.info(
        "技能清单 | %s",
        ", ".join(str(getattr(skill, "name", "?")) for skill in skills) or "(空)",
    )
    LOGGER.info(
        "%s v%s 启动 | port=%s | 技能 %d 个（可执行 %d）| LLM %s",
        SERVICE_NAME,
        APP_VERSION,
        PORT,
        len(skills),
        sum(1 for skill in skills if skill.has_script),
        describe_llm(),
    )
    try:
        from core.config_manager import get_db_config
        from subagents.core import config as agent_db_config

        db_cfg = get_db_config()
        LOGGER.info(
            "数据库配置（主配置） | profile=%s(%s,known=%s) | server=%s | port=%s | database=%s | schema=%s | "
            "user=%s | password_source=%s | configured=%s | timeout=%ss | max_rows=%s",
            db_cfg.profile, db_cfg.profile_source or "(none)", db_cfg.profile_known,
            db_cfg.server, db_cfg.port, db_cfg.database, db_cfg.schema, db_cfg.user,
            db_cfg.password_source or "(none)", db_cfg.configured,
            db_cfg.timeout_s, db_cfg.max_rows,
        )
        if not db_cfg.profile_known:
            LOGGER.warning(
                "数据库标记位 profile=%s 不在 config/db_config.json 的 profiles 里，已回退顶层 server=%s；"
                "检查 MES_DB_PROFILE 是否拼错",
                db_cfg.profile, db_cfg.server,
            )
        LOGGER.info("SQL 执行配置（Agent） | %s", agent_db_config.describe_db())
    except Exception:  # noqa: BLE001 - 配置摘要失败不能影响启动
        LOGGER.exception("读取数据库配置摘要失败（继续启动）")

    # 服务侧 SQLite 账本（附件索引/用量/巡检）在启动阶段建表，避免首个请求才初始化
    try:
        from core import sqlite_store

        sqlite_store.init_schema()
        LOGGER.info("SQLite 服务库初始化完成 | path=%s", sqlite_store.DB_PATH)
    except Exception:  # noqa: BLE001 - 账本不可用不应阻断服务
        LOGGER.exception("SQLite 服务库初始化失败（相关功能将降级）")
    _build_agent()
    # 例行化巡检：后台按 cron 跑 6 类扫描。pytest 进程里 is_enabled() 恒为
    # False，不会起线程；企业侧要停调度器用 INSPECT_SCHEDULER=0。
    scheduler.start()
    LOGGER.info(
        "应用启动完成 | host=%s | port=%s | reload=%s | log=%s",
        _SETTINGS["host"], PORT, _SETTINGS["reload"], LOG_FILE or "console-only",
    )


@app.on_event("shutdown")
def _on_shutdown() -> None:
    from core import scheduler

    LOGGER.info("应用开始关闭 | 停止调度器与后台线程")
    scheduler.shutdown()
    LOGGER.info("应用已关闭 | 日志=%s", LOG_FILE or "console-only")


def create_app() -> FastAPI:
    """供测试与 ASGI 服务器复用的工厂。"""
    return app


def main() -> None:  # pragma: no cover - 入口
    import uvicorn

    LOGGER.info(
        "准备启动 Uvicorn | host=%s | port=%s | reload=%s | log_level=%s",
        _SETTINGS["host"], PORT, bool(_SETTINGS["reload"]), _SETTINGS["log_level"],
    )
    target = "server:app" if bool(_SETTINGS["reload"]) else app
    uvicorn.run(
        target,
        host=_SETTINGS["host"],
        port=PORT,
        reload=bool(_SETTINGS["reload"]),
        log_level=str(_SETTINGS["log_level"]).lower(),
        # 使用项目自己的 root handler，避免 uvicorn 重新配置 logging 覆盖文件 handler；
        # access log 关闭，由 RequestLoggingMiddleware 统一记录（含耗时/request_id）。
        log_config=None,
        access_log=False,
    )


__all__ = ["app", "create_app", "main", "SERVICE_NAME", "APP_VERSION", "ApiError"]


if __name__ == "__main__":  # pragma: no cover
    main()
