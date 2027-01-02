# -*- coding: utf-8 -*-
"""江淮涂装车间工艺质量分析 Agent —— 服务装配入口（组合根）。

与 ``changcheng_project/server.py`` 同构的「瘦身版组合根」：本文件**只做装配**，
不写业务逻辑。按阶段装配：

    P0  ✅ core.paths / config_manager / app_runtime / app_lifecycle / db_schema
    P1  ✅ tools/gen_dictionary.py（离线生成 dict/*.json 与 conf/*.json）
    P2  ✅ skills/_shared/*（12 个公共模块：三库取数 + 统计 + 报告 + 自测）
    P3  ✅ core.llm_runtime / skill_bridge、prompts、subagents、tools.server_tools、
           routes.system_routes / chat_routes、create_deep_agent 装配
    P4  ⬜ 三库访问层细化 + 时序/图谱/质量/点位技能
    P5  ⬜ 分析技能（SPC / 异常 / 根因 / 良率）
    P6  ⬜ 业务技能（OEE 就绪度 / 预测维护 / 追溯 / 供应商）
    P7  ⬜ tests/（用已验证的地面真值断言）+ start_monitor.sh + 文档

**导入顺序是硬约束**：必须先 ``from core.paths import ...``。它完成
① PATH 注入（技能脚本里的裸 ``python`` 依赖）；
② ``sys.path`` 注入（``skills/_shared/jac_*.py`` 的跨包裸导入依赖）。

Agent 装配失败**不阻断服务启动**：``create_deep_agent`` 包在 try/except 里，
失败时 ``app_runtime`` 不绑定 ``agent``，``routes.chat_routes._agent()`` 会返回
503。这样 ``/health``、``/meta``、``/dict/{name}`` 等非对话接口在没有 LLM 密钥
的环境里依然可用，便于灰度与排障。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time


# ── 0. 启动参数 → 环境加载（必须早于任何 core.* 导入）──
# 配置在哪、连哪个库、用哪个模型全部由「环境」(test/prod) 决定，而环境可能来自
# 命令行 --env。所以「解析参数 → 加载 .env.{env} → 导入 core」是硬顺序：
# 任何一步提前/推后都会让某些模块读到上一个环境的配置。
def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析启动参数（命令行优先，其次同名 ``JAC_*`` 环境变量）。"""
    parser = argparse.ArgumentParser(
        prog="server.py",
        description="江淮涂装车间工艺质量分析 Agent 服务",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--env", "-e", metavar="ENV", default=None,
        help="运行环境：test（测试/演示）或 prod（生产）；也可用 JAC_ENV。",
    )
    parser.add_argument("--host", default=None,
                        help="监听地址（默认取 JAC_HOST，否则 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None,
                        help="监听端口（默认取 JAC_PORT，否则 8012）")
    parser.add_argument("--reload", action="store_true", default=None,
                        help="开发热重载（等价 JAC_RELOAD=1），仅测试环境建议开启")
    parser.add_argument("--log-level", default=None, metavar="LEVEL",
                        help="日志级别 DEBUG/INFO/WARNING/ERROR（默认取 JAC_LOG_LEVEL）")
    parser.add_argument("--check-config", action="store_true",
                        help="只校验当前环境配置并打印结果后退出：0=通过，2=不通过")
    return parser.parse_args(argv)


# 被当作模块导入时（pytest、uvicorn "server:app"）没有命令行参数，
# 环境由 JAC_ENV 或 .env 决定 —— uvicorn reload 的子进程正是走这条路径。
_CLI = _parse_args() if __name__ == "__main__" else argparse.Namespace(
    env=None, host=None, port=None, reload=None, log_level=None, check_config=False,
)

# ── 0.1 日志必须在读 .env 之前就绪：否则 dotenv/配置文件的早期错误无处可查 ──
# 这里先用 shell 环境里的 JAC_LOG_LEVEL（缺省 INFO）建一个控制台+文件 logger，
# bootstrap_environment() 之后再按 .env.{env} 的级别重新配置一次。
from core.logging_setup import (  # noqa: E402
    get_logger,
    install_asyncio_exception_handler,
    install_excepthooks,
    setup_logging,
)
from core.startup_diagnostics import (  # noqa: E402
    get_startup_report,
    log_config_summary,
    log_environment_versions,
)

_EARLY_LOG_STATE = setup_logging("api")
install_excepthooks()
_STARTUP = get_startup_report(os.environ.get("JAC_ENV"))
logger = get_logger("jac_s800")
logger.info("[startup] 服务进程启动")

from core.config_env import (  # noqa: E402
    bootstrap_environment,
    config_path,
    validate_environment,
)

with _STARTUP.phase("args/env"):
    try:
        _ENV_INFO = bootstrap_environment(_CLI.env)
    except ValueError as _exc:  # 未知环境名
        logger.exception("[startup] 环境名解析失败")
        sys.stderr.write(f"[FATAL] {_exc}\n")
        raise SystemExit(2) from _exc

# 命令行参数写回环境变量：uvicorn reload 会 fork 出新进程重新 import 本文件，
# 只有环境变量能穿过这个边界（子进程的 sys.argv 不再是本文件的参数）。
if _CLI.host:
    os.environ["JAC_HOST"] = _CLI.host
if _CLI.port:
    os.environ["JAC_PORT"] = str(_CLI.port)
if _CLI.log_level:
    os.environ["JAC_LOG_LEVEL"] = _CLI.log_level
if _CLI.reload:
    os.environ["JAC_RELOAD"] = "1"

_STARTUP.env = _ENV_INFO["env"]

# ── 1. 路径注入必须最先执行 ──
from core.paths import (  # noqa: E402
    DOWNLOAD_ROOTS,
    LOG_DIR,
    LOGS_DIR,
    OUTPUT_DIR,
    PROJECT_ROOT,
    REPORT_DIR,
    UPLOAD_DIR,
)

# 环境已加载：按最终 JAC_LOG_LEVEL 重新配置日志（移除早期 handler，保留统一格式）
_LOG_STATE = setup_logging(
    "api",
    level=os.environ.get("JAC_LOG_LEVEL", "INFO"),
    access=True,
)
logger.info("[startup] 日志配置完成 | level=%s", logging.getLevelName(_LOG_STATE.level))

# 构建指纹：镜像里的 skills/prompts 是否与部署包 MANIFEST 一致，看这一行/health.build
from core.build_info import build_info  # noqa: E402

_BUILD = build_info()
logger.info("[startup] 配置与构建信息已加载")

# 路径阶段（导入已在上面完成，这里记录结果与关键目录）
_STARTUP.mark("paths", "OK", 0.0)
logger.info("[startup] 运行路径已就绪")


# ── 1.1 配置校验（prod fail-fast）──
# test 环境的缺字段只记 warning（本地少个库也能起服务排查），
# prod 环境的占位符/空口令/残留 JAC_NOW 直接拒绝启动 —— 否则会「起来了但连错库」。
with _STARTUP.phase("config validate"):
    _VALIDATION = validate_environment(_ENV_INFO["env"])

if _CLI.check_config:
    print(json.dumps(
        {
            "env": _VALIDATION["env"],
            "ok": _VALIDATION["ok"],
            "errors": _VALIDATION["errors"],
            "warnings": _VALIDATION["warnings"],
            "sources": _VALIDATION["sources"],
        },
        ensure_ascii=False, indent=2,
    ))
    raise SystemExit(0 if _VALIDATION["ok"] else 2)

if not _VALIDATION["ok"]:
    logger.error("[startup] 环境 %s 配置校验失败，拒绝启动：", _VALIDATION["env"])
    for _err in _VALIDATION["errors"]:
        logger.error("[startup]   - %s", _err)
    logger.error("[startup] （演练时可设 JAC_ALLOW_PLACEHOLDER=1 放行占位符检查）")
    raise SystemExit(2)

for _warn in _VALIDATION["warnings"]:
    logger.warning("[startup] 配置提示 | %s", _warn)
logger.info(
    "[startup] 配置校验通过 | env=%s errors=0 warnings=%d sources=%s",
    _VALIDATION["env"], len(_VALIDATION["warnings"]), _VALIDATION["sources"],
)
log_config_summary()
try:
    from core import audit_log as _audit_log
    from services.auth_settings import get_config as _get_auth_cfg
    _audit_log.snapshot_security_config(_get_auth_cfg())
except Exception:
    pass

# 认证安全配置 fail-fast：生产缺密钥时不能等到第一个登录请求才报错。
if (os.environ.get("JAC_ENV") or "").strip().lower() in ("prod", "production"):
    from services.auth_settings import auth_secret as _auth_secret
    _auth_secret()
    from core.audit_log import _key as _audit_hmac_key
    _audit_hmac_key()

# ── 2. 第三方与框架依赖 ──
_deps_started = time.monotonic()
from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402

# ── 3. 本项目模块 ──
from core import app_runtime  # noqa: E402
from core.app_lifecycle import register_lifecycle  # noqa: E402
from routes import system_routes  # noqa: E402

_STARTUP.mark("deps import", "OK", (time.monotonic() - _deps_started) * 1000)
log_environment_versions()

APP_VERSION = "1.0.0"
SERVICE_NAME = "江淮涂装车间工艺质量分析 Agent"
_HOST = os.environ.get("JAC_HOST", "0.0.0.0")
_PORT = int(os.environ.get("JAC_PORT", "8012"))

# ── 4. 运行期符号绑定（替代 sys.modules["server"] 反查）──
app_runtime.bind_many(
    {
        "PROJECT_ROOT": PROJECT_ROOT,
        "LOGS_DIR": LOGS_DIR,
        "DOWNLOAD_ROOTS": DOWNLOAD_ROOTS,
        "LOG_DIR": LOG_DIR,
        "OUTPUT_DIR": OUTPUT_DIR,
        "REPORT_DIR": REPORT_DIR,
        "UPLOAD_DIR": UPLOAD_DIR,
        "APP_VERSION": APP_VERSION,
        "SERVICE_NAME": SERVICE_NAME,
        "PORT": _PORT,
        "startup_report": _STARTUP,
        "logging_state": _LOG_STATE,
    }
)

# ── 5. FastAPI 应用 ──
_app_started = time.monotonic()
app = FastAPI(
    title=SERVICE_NAME,
    description=(
        "江淮涂装车间工艺质量 multi-agent 对话服务。"
        "提供 SSE 流式对话、三库取数（MySQL MES / TDengine 时序 / Neo4j 追溯图谱）、"
        "SPC 能力指数、全链路追溯与报告落盘能力；不含前端页面。"
    ),
    version=APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# 访问令牌鉴权：必须注册在 CORS 之前（先注册者在内层、后注册者在外层），
# 这样 CORS 包住鉴权中间件，401 响应也会带上 CORS 头。
from core.resource_middleware import resource_middleware  # noqa: E402
from core.auth_middleware import auth_middleware  # noqa: E402
from services.warning_context import warning_domain_middleware  # noqa: E402

# 先注册者在内层：resource 在 auth 之后执行，可读取已认证用户。
app.middleware("http")(resource_middleware)
app.middleware("http")(auth_middleware)
app.middleware("http")(warning_domain_middleware)

_cors_origins = [
    o.strip().rstrip("/")
    for o in os.environ.get("JAC_CORS_ORIGINS", "").split(",")
    if o.strip()
]
if "*" in _cors_origins:
    logger.warning("JAC_CORS_ORIGINS 不允许通配符携带 Cookie，已忽略 *")
    _cors_origins = [o for o in _cors_origins if o != "*"]
app.state.cors_origins = _cors_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=bool(_cors_origins),
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Accept", "Accept-Language", "Content-Type", "Content-Disposition",
        "X-JAC-Device", "X-JAC-Timestamp", "X-JAC-Nonce",
        "X-JAC-Signature", "X-JAC-Body-SHA256", "X-JAC-User-Active",
    ],
    # 会话导出是附件下载，前端要从 Content-Disposition 里取中文文件名；
    # 跨域下不显式 expose 这个头，浏览器读到的就是 null。
    expose_headers=["Content-Disposition", "Content-Length", "X-Trace-Id", "X-Query-Ms", "X-Server-Time"],
)

# gzip：SPC 全量包约 2MB（56 点位 × 数千点），压缩后 ~200KB。
# minimum_size=1024 —— 小于 1KB 的响应压了反而更慢。
# add_middleware 的顺序是「后加者在外层」，本行在 CORS 之后 → gzip 包住 CORS，
# 这样 CORS 头也会随压缩响应一起发出，浏览器不会因缺头拦截。
app.add_middleware(GZipMiddleware, minimum_size=1024)


# ── 5.1 语言上下文（中英双语）──
# 用 ContextVar 而不是逐层透传 lang 参数：语言是请求级横切关注点，
# 服务层任意深度 ``get_current_lang()`` 都能拿到，不会因漏传导致某屏不切换。
from core.locale import (  # noqa: E402
    get_current_lang,
    parse_accept_language,
    reset_current_lang,
    set_current_lang,
)
from core.http_logging import access_log_middleware  # noqa: E402


@app.middleware("http")
async def _locale_middleware(request, call_next):
    """按 ``Accept-Language`` 设置请求级语言，并回显 ``Content-Language``。"""
    token = set_current_lang(parse_accept_language(request.headers.get("accept-language")))
    lang = get_current_lang()
    try:
        response = await call_next(request)
        if "content-language" not in response.headers:
            response.headers["Content-Language"] = lang
        return response
    finally:
        # 必须 reset：Starlette 的中间件栈复用一个 event loop，token 不还回去
        # 会让下一个请求继承上一个请求的语言。
        reset_current_lang(token)


# 访问日志必须最后注册（Starlette 后加者在外层）：这样 trace 上下文包住
# locale/业务/异常处理，耗时也覆盖完整请求链路。
app.middleware("http")(access_log_middleware)

_STARTUP.mark("app assembly", "OK", (time.monotonic() - _app_started) * 1000)
logger.info(
    "[startup] 应用装配完成 | middleware=auth,cors,gzip,locale,access exception_handlers=global "
    "cors_origins=%s",
    _cors_origins,
)

@app.exception_handler(Exception)
async def _unhandled_exception_handler(request, exc: Exception):  # pragma: no cover
    """兜底异常：记完整栈，对外只回类型与摘要（避免密码/连接串外泄）。"""
    logger.exception("未捕获异常 | %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": "internal_error",
            "detail": f"{type(exc).__name__}: {exc}",
            "path": request.url.path,
        },
    )


# ── 6. Deep Agent 装配（P3）──
# 装配顺序：模型 → skills 后端 → checkpointer → create_deep_agent → 绑定运行期符号。
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from core.llm_runtime import (  # noqa: E402
    LLM_MODEL,
    _deepseek_text_middleware,
    get_llm,
)
from core.tool_guard import tool_budget_middleware  # noqa: E402
from core.tool_logging import tool_logging_middleware  # noqa: E402
from prompts.system_main import MAIN_SYSTEM_PROMPT, PROMPT_VERSION  # noqa: E402
from tools.server_tools import CUSTOM_TOOLS, TOOL_NAMES  # noqa: E402

# ``subagents`` 的导入**必须**放在 try 内（原先在模块顶层）：
# 任一 ``subagents/prompts/*.md`` 缺失会抛 FileNotFoundError，顶层 import 炸掉意味着
# 连 ``/health`` 都起不来，运维看不到任何降级原因。现在 ``subagents/__init__`` 自己
# 也会逐个子 Agent 降级，两层保险。
try:  # pragma: no cover - 启动期
    from subagents import (  # noqa: E402
        SUBAGENT_LOAD_ERRORS,
        SUBAGENT_NAMES,
    )
except Exception as _exc:  # noqa: BLE001
    logger.exception("subagents 包导入失败，子 Agent 全部禁用")
    SUBAGENT_LOAD_ERRORS = [f"subagents 导入失败: {type(_exc).__name__}: {_exc}"]
    SUBAGENT_NAMES = []

#: 模型实际可见的内置工具数（deepagents/langchain 注入，不含 ``CUSTOM_TOOLS``）：
#: ``write_todos / ls / read_file / write_file / edit_file / glob / grep / execute / task``。
#: 只用于启动日志，让 "custom_tools=10 builtin_tools=9" 不会被误读成"模型只有 10 个工具"。
BUILTIN_TOOL_COUNT = 9


def _build_agent():
    """构建 deep agent；失败返回 ``None``（不阻断服务启动）。

    ``skills/`` 通过 ``SkillsMiddleware`` 渐进式披露：系统提示词里只出现每个技能的
    ``name`` + ``description``，模型决定使用某技能时才加载完整 ``SKILL.md``。
    这比把 14 份技能文档一次性拼进提示词省一到两个数量级的 token。

    ``virtual_mode=True`` 让后端把 ``/skills/...`` 虚拟路径映射到 ``PROJECT_ROOT``
    下的真实文件，同时规避 FilesystemBackend 不接受绝对路径的问题。
    """
    from deepagents import create_deep_agent
    from deepagents.backends.local_shell import LocalShellBackend
    from deepagents.middleware.skills import SkillsMiddleware
    from subagents import ALL_SUBAGENTS

    try:
        t0 = time.monotonic()
        backend = LocalShellBackend(
            root_dir=str(PROJECT_ROOT),
            virtual_mode=True,
            # 继承父进程 PATH，让技能脚本里的裸 `python` 解析到当前 conda 解释器
            inherit_env=True,
        )
        skills_middleware = SkillsMiddleware(backend=backend, sources=["skills"])
        built = create_deep_agent(
            model=get_llm(),
            tools=CUSTOM_TOOLS,
            system_prompt=MAIN_SYSTEM_PROMPT,
            backend=backend,
            # 顺序：技能目录注入 → content 去多模态 → 工具预算/重复熔断 →
            # 工具调用日志。日志中间件放在最后，确保能看到预算拦截后的结果。
            middleware=[
                skills_middleware,
                _deepseek_text_middleware,
                tool_budget_middleware,
                tool_logging_middleware,
            ],
            subagents=ALL_SUBAGENTS,
            checkpointer=InMemorySaver(),
        )
        # 自定义工具 10 个 + 内置（write_todos/ls/read_file/write_file/edit_file/
        # glob/grep/execute/task）9 个。日志里分开写，避免把 10 误读成"模型只有 10 个工具"。
        logger.info("Agent runtime initialized | elapsed=%.2fs", time.monotonic() - t0)
        if SUBAGENT_LOAD_ERRORS:
            logger.warning("子 Agent 清单存在降级项 | %s", SUBAGENT_LOAD_ERRORS)
        return built
    except Exception:  # noqa: BLE001
        logger.exception("Deep Agent 创建失败，对话接口将返回 503（其余接口不受影响）")
        return None


_agent_started = time.monotonic()
agent = _build_agent()
_STARTUP.mark(
    "agent build",
    "OK" if agent is not None else "DEGRADED",
    (time.monotonic() - _agent_started) * 1000,
    "" if agent is not None else "agent=None（/chat* 将返回 503）",
)

app_runtime.bind_many(
    {
        "agent": agent,
        "LLM_MODEL": LLM_MODEL,
        "TOOL_NAMES": TOOL_NAMES,
        "SUBAGENT_NAMES": SUBAGENT_NAMES,
        "SUBAGENT_LOAD_ERRORS": SUBAGENT_LOAD_ERRORS,
        "PROMPT_VERSION": PROMPT_VERSION,
    }
)


# ── 7. 路由挂载 ──
_routes_started = time.monotonic()
app.include_router(system_routes.router)

from routes import chat_routes  # noqa: E402

app.include_router(chat_routes.router)

# /api/v1 业务接口树（20 个域 / 153 个端点）。
# register_error_handlers 必须在 include_router 之后调用：它挂的是全局
# exception_handler，与路由先后无关，但放在这里能保证 ApiError 的处理器
# 晚于上方兜底 Exception 处理器注册（FastAPI 按 MRO 精确匹配，不会互相覆盖）。
from routes.api_v1 import (  # noqa: E402
    register_error_handlers,
    router as api_v1_router,
    stats as api_v1_stats,
)

register_error_handlers(app)
app.include_router(api_v1_router)

_API_V1_ENDPOINTS = len([r for r in api_v1_router.routes if getattr(r, "methods", None)])
app_runtime.bind("API_V1_ENDPOINTS", _API_V1_ENDPOINTS)
_route_stats = api_v1_stats()
logger.info("[startup] 路由注册完成")
if _route_stats.get("missing"):
    logger.warning("[startup] 必需端点缺失 | %s", _route_stats["missing"])
_API_V1_ENDPOINT_BASELINE = 302
if _API_V1_ENDPOINTS != _API_V1_ENDPOINT_BASELINE:
    logger.warning(
        "[startup] /api/v1 端点数与契约基线不一致 | actual=%d expected=%d",
        _API_V1_ENDPOINTS, _API_V1_ENDPOINT_BASELINE,
    )
_STARTUP.mark("routes", "OK", (time.monotonic() - _routes_started) * 1000)


# ── 8. 生命周期（建归档表）──
register_lifecycle(app)


if __name__ == "__main__":
    import uvicorn

    _reload = os.environ.get("JAC_RELOAD", "0") == "1"

    def _env_int(name: str, default: int, lo: int, hi: int) -> int:
        try:
            return min(hi, max(lo, int(os.environ.get(name, str(default)))))
        except ValueError:
            logger.warning("环境变量 %s 不是整数，使用默认值 %s", name, default)
            return int(default)

    _limit_concurrency = _env_int("JAC_SERVER_LIMIT_CONCURRENCY", 2048, 1, 4096)
    _timeout_keep_alive = _env_int("JAC_SERVER_TIMEOUT_KEEP_ALIVE", 30, 5, 300)
    _backlog = _env_int("JAC_SERVER_BACKLOG", 2048, 64, 65535)
    logger.info(
        "[startup] 服务开始监听 | limit_concurrency=%s timeout_keep_alive=%s backlog=%s",
        _limit_concurrency, _timeout_keep_alive, _backlog,
    )
    # log_config=None：阻止 uvicorn 用自带 dictConfig 覆盖我们的 root handler；
    # uvicorn 的 error 日志经 propagate 进入统一格式，access 由应用中间件接管。
    if _reload:
        # reload 模式必须传 import 字符串：uvicorn 在子进程里重新 import `server`，
        # 本文件的模块级装配（建表 + 建 agent + 挂路由）会再跑一遍。仅开发环境可用。
        uvicorn.run("server:app", host=_HOST, port=_PORT, reload=True, log_config=None,
                    limit_concurrency=_limit_concurrency,
                    timeout_keep_alive=_timeout_keep_alive, backlog=_backlog)
    else:
        # 传 app **对象**而不是 "server:app"：后者会让 uvicorn 把本文件当成另一个模块
        # （`server`，而非 `__main__`）再 import 一次，导致建表、建 agent、挂路由全部
        # 重复执行（启动时间翻倍、日志重复、checkpointer 与连接池各多一份）。
        uvicorn.run(app, host=_HOST, port=_PORT, log_config=None,
                    limit_concurrency=_limit_concurrency,
                    timeout_keep_alive=_timeout_keep_alive, backlog=_backlog)
