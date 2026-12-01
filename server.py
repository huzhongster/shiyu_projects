# -*- coding: utf-8 -*-
"""江淮尊界 S800 车门装配质量分析 Agent —— 服务装配入口（组合根）。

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

import logging
import os
import time


# ── 0. 加载项目根 .env（存在则读；已存在的环境变量优先，不覆盖）──
# 放在最前面，因为 core.paths 会读 PY_BIN_DIR，core.llm_runtime 会读 LLM_*。
# 只支持 KEY=VALUE 与 # 注释，无第三方依赖，兜底 `python server.py` 直跑的场景。
def _load_dotenv(path: str) -> None:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                if key.startswith("export "):
                    key = key[len("export "):].strip()
                val = val.strip()
                # 去掉行内注释（只在引号外的 " #" 才算注释）
                if " #" in val and not (val.startswith('"') or val.startswith("'")):
                    val = val.split(" #", 1)[0].rstrip()
                val = val.strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = val
    except FileNotFoundError:
        pass


_load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

# ── 1. 路径注入必须最先执行 ──
from core.paths import (  # noqa: E402
    DOWNLOAD_ROOTS,
    LOG_DIR,
    OUTPUT_DIR,
    PROJECT_ROOT,
    REPORT_DIR,
    UPLOAD_DIR,
)

logging.basicConfig(
    level=os.environ.get("JAC_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)-5s | %(name)s | %(message)s",
)
logger = logging.getLogger("jac_s800")

# ── 2. 第三方与框架依赖 ──
from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402

# ── 3. 本项目模块 ──
from core import app_runtime  # noqa: E402
from core.app_lifecycle import register_lifecycle  # noqa: E402
from routes import system_routes  # noqa: E402

APP_VERSION = "1.0.0"
SERVICE_NAME = "江淮尊界 S800 车门装配质量分析 Agent"
_HOST = os.environ.get("JAC_HOST", "0.0.0.0")
_PORT = int(os.environ.get("JAC_PORT", "8012"))

# ── 4. 运行期符号绑定（替代 sys.modules["server"] 反查）──
app_runtime.bind_many(
    {
        "PROJECT_ROOT": PROJECT_ROOT,
        "DOWNLOAD_ROOTS": DOWNLOAD_ROOTS,
        "LOG_DIR": LOG_DIR,
        "OUTPUT_DIR": OUTPUT_DIR,
        "REPORT_DIR": REPORT_DIR,
        "UPLOAD_DIR": UPLOAD_DIR,
        "APP_VERSION": APP_VERSION,
        "SERVICE_NAME": SERVICE_NAME,
        "PORT": _PORT,
    }
)

# ── 5. FastAPI 应用 ──
app = FastAPI(
    title=SERVICE_NAME,
    description=(
        "江淮尊界 S800 车门装配质量 multi-agent 对话服务。"
        "提供 SSE 流式对话、三库取数（MySQL MES / InfluxDB 时序 / Neo4j 追溯图谱）、"
        "SPC 能力指数、全链路追溯与报告落盘能力；不含前端页面。"
    ),
    version=APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o for o in os.environ.get("JAC_CORS_ORIGINS", "*").split(",") if o],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # 会话导出是附件下载，前端要从 Content-Disposition 里取中文文件名；
    # 跨域下不显式 expose 这个头，浏览器读到的就是 null。
    expose_headers=["Content-Disposition", "Content-Length", "X-Trace-Id", "X-Query-Ms"],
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
            # 顺序：技能目录注入 → content 去多模态 → 工具预算/重复熔断。
            # tool_budget_middleware 放在最后，保证它看到的是最终的工具列表。
            middleware=[skills_middleware, _deepseek_text_middleware, tool_budget_middleware],
            subagents=ALL_SUBAGENTS,
            checkpointer=InMemorySaver(),
        )
        # 自定义工具 10 个 + 内置（write_todos/ls/read_file/write_file/edit_file/
        # glob/grep/execute/task）9 个。日志里分开写，避免把 10 误读成"模型只有 10 个工具"。
        logger.info(
            "Deep Agent 创建成功 | elapsed=%.2fs model=%s type=%s subagents=%d "
            "custom_tools=%d builtin_tools=%d skills_root=%s prompt_version=%s",
            time.monotonic() - t0, LLM_MODEL, type(built).__name__,
            len(ALL_SUBAGENTS), len(CUSTOM_TOOLS), BUILTIN_TOOL_COUNT,
            PROJECT_ROOT / "skills", PROMPT_VERSION,
        )
        if SUBAGENT_LOAD_ERRORS:
            logger.warning("子 Agent 清单存在降级项 | %s", SUBAGENT_LOAD_ERRORS)
        return built
    except Exception:  # noqa: BLE001
        logger.exception("Deep Agent 创建失败，对话接口将返回 503（其余接口不受影响）")
        return None


agent = _build_agent()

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
app.include_router(system_routes.router)

from routes import chat_routes  # noqa: E402

app.include_router(chat_routes.router)

# /api/v1 业务接口树（17 个域 / 106 个端点，Phase A 全部 501 但契约已登记）。
# register_error_handlers 必须在 include_router 之后调用：它挂的是全局
# exception_handler，与路由先后无关，但放在这里能保证 ApiError 的处理器
# 晚于上方兜底 Exception 处理器注册（FastAPI 按 MRO 精确匹配，不会互相覆盖）。
from routes.api_v1 import register_error_handlers, router as api_v1_router  # noqa: E402

register_error_handlers(app)
app.include_router(api_v1_router)

_API_V1_ENDPOINTS = len([r for r in api_v1_router.routes if getattr(r, "methods", None)])
app_runtime.bind("API_V1_ENDPOINTS", _API_V1_ENDPOINTS)


# ── 8. 生命周期（建归档表）──
register_lifecycle(app)


if __name__ == "__main__":
    import uvicorn

    _reload = os.environ.get("JAC_RELOAD", "0") == "1"
    logger.info("启动 %s v%s | %s:%s reload=%s | custom_tools=%d builtin_tools=%d subagents=%d api_v1=%d",
                SERVICE_NAME, APP_VERSION, _HOST, _PORT, _reload,
                len(CUSTOM_TOOLS), BUILTIN_TOOL_COUNT, len(SUBAGENT_NAMES), _API_V1_ENDPOINTS)
    if _reload:
        # reload 模式必须传 import 字符串：uvicorn 在子进程里重新 import `server`，
        # 本文件的模块级装配（建表 + 建 agent + 挂路由）会再跑一遍。仅开发环境可用。
        uvicorn.run("server:app", host=_HOST, port=_PORT, reload=True)
    else:
        # 传 app **对象**而不是 "server:app"：后者会让 uvicorn 把本文件当成另一个模块
        # （`server`，而非 `__main__`）再 import 一次，导致建表、建 agent、挂路由全部
        # 重复执行（启动时间翻倍、日志重复、checkpointer 与连接池各多一份）。
        uvicorn.run(app, host=_HOST, port=_PORT)
