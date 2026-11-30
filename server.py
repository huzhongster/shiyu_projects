# -*- coding: utf-8 -*-
"""长城压铸时序分析 Agent —— 服务装配入口。

与 deepagent_plc/server.py 同构（同为「瘦身版」组合根），按阶段装配：

    P0  ✅ core.paths / config_manager / app_runtime / app_lifecycle / db_schema
        ✅ db_archive、routes.system_routes（/health /download）
    P1  ✅ core.ts_source、core.samples、routes.ts_routes
    P2  ✅ quality_control/*、routes.quality_routes
    P3  ✅ core.attachments / artifacts、routes.conversation_routes / chat_portal_routes
    P4  ✅ core.llm_runtime / skill_bridge / usage_runtime、prompts、subagents、tools、
           routes.chat_routes + create_deep_agent 装配
    P5  ✅ ai_efficiency/*、routes.usage_routes / ai_efficiency_routes

导入顺序很重要：**必须先 ``from core.paths import ...``**，它完成 PATH 注入
（子进程技能脚本的裸 ``python`` 依赖）与 ``sys.path`` 注入（跨包裸导入依赖）。

Agent 装配失败**不阻断服务启动**：``create_deep_agent`` 包在 try/except 里，
失败时 ``app_runtime`` 不绑定 ``agent``，``routes.chat_routes`` 的 ``_agent()``
会返回 503「Agent 尚未初始化」。这样时序/质量/会话等非对话接口仍可提供服务，
也便于在没有 LLM 密钥的环境里跑冒烟测试。
"""
from __future__ import annotations

import logging
import os

# ── 0. 加载项目根 .env（存在则读，已存在的环境变量优先，不覆盖）──
# 放在最前面，因为 core.paths 会读 PY_BIN_DIR。start_monitor.sh 也会 source 一次，
# 这里兜底 `python server.py` 直跑的场景。无第三方依赖，语法只支持 KEY=VALUE 与 # 注释。
def _load_dotenv(path: str) -> None:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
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
    level=os.environ.get("CC_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)-5s | %(message)s",
)
logger = logging.getLogger("changcheng_plc")

# ── 2. 第三方与框架依赖 ──
from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

# ── 3. 本项目模块 ──
from core import app_runtime  # noqa: E402
from core.app_lifecycle import register_lifecycle  # noqa: E402
from routes import system_routes  # noqa: E402

APP_VERSION = "1.0.0"
SERVICE_NAME = "Changcheng Diecast Agent"

# ── 4. 运行期符号绑定（替代源项目的 sys.modules["server"] 反查）──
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
    }
)

# ── 5. FastAPI 应用 ──
app = FastAPI(
    title=SERVICE_NAME,
    description=(
        "长城压铸时序分析 multi-agent 对话服务。"
        "后端提供 SSE 流式对话、时序取数、CPK/CMK 能力指数与 SPC 分析能力；不含前端页面。"
    ),
    version=APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CC_CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request, exc: Exception):  # pragma: no cover
    """兜底异常处理：记录完整栈，对外只回类型与摘要（避免密钥/连接串外泄）。"""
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


# ── 6. Deep Agent 装配（P4）──
# 装配顺序：模型/中间件 → skills 后端 → checkpointer → create_deep_agent
# → app_runtime 绑定。所有跨模块共享的对象都经 app_runtime 传递，
# 避免路由层反向 import server（源项目用 sys.modules["server"] 反查，此处不用）。
import time  # noqa: E402

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402

from core.llm_runtime import (  # noqa: E402
    LLM_MODEL,
    _deepseek_text_middleware,
    _llm_instance,
)
from core.usage_runtime import (  # noqa: E402
    _finalize_usage_tracking,  # noqa: F401  （供调试/测试直接引用）
    _token_usage_middleware,
    record_model_response,  # noqa: F401
    snapshot_usage,
    start_request_tracking,  # noqa: F401
)
from core.usage_store import save_usage_record  # noqa: E402
from prompts.system_main import MAIN_SYSTEM_PROMPT  # noqa: E402
from subagents import ALL_SUBAGENTS  # noqa: E402
from tools.server_tools import CUSTOM_TOOLS  # noqa: E402


def _build_agent():
    """构建 deep agent；失败返回 None（不阻断服务启动）。

    ``skills/`` 通过 ``SkillsMiddleware`` 渐进式披露：系统提示词里只出现技能的
    name + description，模型决定使用某技能时才加载该技能完整的 SKILL.md。
    ``virtual_mode=True`` 让后端把 ``/skills/...`` 虚拟路径映射到 ``PROJECT_ROOT``
    下的真实文件，同时规避 Windows 绝对路径不被 FilesystemBackend 接受的问题。
    """
    from deepagents import create_deep_agent
    from deepagents.backends.local_shell import LocalShellBackend
    from deepagents.middleware.skills import SkillsMiddleware

    try:
        _t0 = time.monotonic()
        backend = LocalShellBackend(
            root_dir=str(PROJECT_ROOT),
            virtual_mode=True,
            # 继承父进程 PATH，让子进程里裸 `python` 能解析到当前的 conda 解释器
            inherit_env=True,
        )
        skills_middleware = SkillsMiddleware(backend=backend, sources=["skills"])
        built = create_deep_agent(
            model=_llm_instance,
            tools=CUSTOM_TOOLS,
            system_prompt=MAIN_SYSTEM_PROMPT,
            backend=backend,
            middleware=[
                skills_middleware,
                _deepseek_text_middleware,
                _token_usage_middleware,
            ],
            subagents=ALL_SUBAGENTS,
            checkpointer=InMemorySaver(),
        )
        logger.info(
            "Deep Agent 创建成功 | elapsed=%.2fs model=%s type=%s subagents=%d tools=%d skills_root=%s",
            time.monotonic() - _t0, LLM_MODEL, type(built).__name__,
            len(ALL_SUBAGENTS), len(CUSTOM_TOOLS), PROJECT_ROOT / "skills",
        )
        return built
    except Exception:  # noqa: BLE001
        logger.exception("Deep Agent 创建失败，对话接口将返回 503（其余接口不受影响）")
        return None


agent = _build_agent()

app_runtime.bind_many(
    {
        "agent": agent,
        "LLM_MODEL": LLM_MODEL,
        # 用量统计链路：中间件采集 → snapshot 取值 → 落库（均经 app_runtime 解析，
        # 便于测试替换为假实现）
        "snapshot_usage": snapshot_usage,
        "_save_usage_record": save_usage_record,
        "record_model_response": record_model_response,
    }
)


# ── 7. 路由挂载 ──
app.include_router(system_routes.router)

from routes import ts_routes  # noqa: E402

app.include_router(ts_routes.router)

from routes import quality_routes  # noqa: E402

app.include_router(quality_routes.router)

from routes import conversation_routes  # noqa: E402

app.include_router(conversation_routes.router)

from routes import chat_portal_routes  # noqa: E402

app.include_router(chat_portal_routes.router)

# P4：对话（POST /chat、POST /chat/stream SSE）
from routes import chat_routes  # noqa: E402

app.include_router(chat_routes.router)

# P5：LLM 用量统计与 AI 人效价值分析
from routes import usage_routes  # noqa: E402

app.include_router(usage_routes.router)

from routes import ai_efficiency_routes  # noqa: E402

app.include_router(ai_efficiency_routes.router)

# P6：OEE 就绪度 / 停机 / 缺口矩阵（永不输出 OEE 整值）
from routes import oee_routes  # noqa: E402

app.include_router(oee_routes.router)

# ── 8. 生命周期（建表）──
register_lifecycle(app)


if __name__ == "__main__":
    import uvicorn

    _host = os.environ.get("CC_HOST", "0.0.0.0")
    _port = int(os.environ.get("CC_PORT", "8000"))
    _reload = os.environ.get("CC_RELOAD", "0") == "1"
    logger.info("启动 %s v%s | %s:%s reload=%s", SERVICE_NAME, APP_VERSION, _host, _port, _reload)
    if _reload:
        # reload 模式必须传 import 字符串，uvicorn 会在子进程里重新 import
        # ``server`` 模块——本文件的模块级装配（建表 + 建 agent + 挂路由）会再跑
        # 一遍。仅开发环境可接受，生产请勿开 reload。
        uvicorn.run("server:app", host=_host, port=_port, reload=True)
    else:
        # 传 app **对象**而不是 "server:app"：后者会让 uvicorn 把本文件当成另一个
        # 模块（``__main__`` 之外的 ``server``）再 import 一次，导致 agent 构造、
        # 数据库初始化、路由挂载全部重复执行一遍（启动时间翻倍、日志重复）。
        uvicorn.run(app, host=_host, port=_port)
