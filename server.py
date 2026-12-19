# -*- coding: utf-8 -*-
"""deepagent_plc 服务入口（装配层，P1-4 瘦身）。

拆分明细（见 readme.md / DOCKER_DEPLOY.md）：
  core/paths.py             路径与产物白名单常量
  core/llm_runtime.py       LLM 配置、ChatOpenAI 实例、模型侧中间件
  core/artifacts.py         工具输出解析、产物收集、会话目录与提示词指令
  core/usage_runtime.py     token 用量采集、配额校验、AI 人效统计收尾
  core/request_context.py   权限上下文与请求级用户身份
  core/app_lifecycle.py     建表初始化 + 后台调度器生命周期
  core/app_runtime.py       运行期符号解析器（组合根共享槽位）
  tools/server_tools.py     12 个自定义工具 + CUSTOM_TOOLS
  tools/intent.py           意图识别
  prompts/system_main.py    主 Agent 系统提示词
  routes/system_routes.py   /health /notify /download /alarm_stats /recommended_questions
  routes/chat_routes.py     /chat /chat/stream /api/approve
  routes/conversation_routes.py  会话历史 CRUD
  routes/user_admin_routes.py    /api/users 兼容代理

本文件只做：装配 Agent、挂载路由、注册生命周期，并保留历史符号兼容导出，
供既有测试与外部脚本 ``import server`` 使用。
"""
from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any

# ── 路径与产物白名单（同时完成 PATH / sys.path 注入，须最先导入）──
from core.paths import (  # noqa: F401
    CONFIG_DIR,
    DOWNLOAD_ALLOWED_EXTS,
    DOWNLOAD_MIME_TYPES,
    DOWNLOAD_ROOTS,
    LOG_DIR,
    PROJECT_ROOT,
    SKILL_BASE_DIR,
    _ARTIFACT_KINDS,
    _TEXT_SCAN_TOOLS,
    _artifact_kind,
)

# ── 日志系统 ──
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("deepagent_plc")

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from urllib.parse import quote, unquote
from pydantic import BaseModel, Field
from langchain_core.messages import HumanMessage, AIMessage
from langchain_core.tools import tool

# ── HITL（Human-in-the-Loop）核心导入 ──
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import InMemorySaver

# ── deepagents 核心导入 ──
from deepagents import create_deep_agent
from deepagents.middleware.subagents import SubAgent
from deepagents.backends.local_shell import LocalShellBackend
from deepagents.middleware.skills import SkillsMiddleware

# ── 拆分模块（导入即完成装配；同时作为历史符号的兼容导出）──
from core.app_lifecycle import init_databases, register_lifecycle
from core.app_runtime import resolve as _resolve_runtime  # noqa: F401
from core.artifacts import (  # noqa: F401
    _REPORT_TOKEN_RE,
    _build_attachments_directive,
    _build_language_instruction,
    _build_workspace_directive,
    _cleanup_conversation_dirs,
    _collect_artifacts,
    _extract_report_file_paths,
    _is_safe_download_name,
    _normalize_tool_output,
    _parse_tool_output,
    _resolve_request_attachments,
    _resolve_tool_output_path,
)
from core.llm_runtime import (  # noqa: F401
    LLM_CONFIG,
    LLM_MODEL,
    _deepseek_text_middleware,
    _llm_instance,
    _load_llm_config,
)
from core.request_context import (  # noqa: F401
    _build_permission_context,
    _extract_user_id_from_request,
)
from core.usage_runtime import (  # noqa: F401
    QuotaExceededError,
    TokenUsageMiddleware,
    _check_quota_or_raise,
    _finalize_usage_tracking,
    _save_usage_record,
    _token_usage_middleware,
    _track_ai_efficiency,
    get_quota_manager,
    record_model_response,
    snapshot_usage,
    start_request_tracking,
)
from prompts.system_main import MAIN_SYSTEM_PROMPT
from tools.intent import detect_intent  # noqa: F401
from tools.server_tools import CUSTOM_TOOLS
from routes.chat_routes import (  # noqa: F401
    ApproveRequest,
    ChatHistoryItem,
    ChatRequest,
    ChatResponse,
    router as chat_router,
)
from routes.conversation_routes import router as conversation_router
from routes.system_routes import download_report, router as system_router  # noqa: F401
from routes.user_admin_routes import router as user_admin_router

# ============================================================
# SubAgent 定义拆分到 subagents 目录
# ============================================================

from subagents import (
    CAPACITY_ANALYSIS_SUBAGENT,
    COMPLEX_QUERY_SUBAGENT,
    DB_FETCH_SUBAGENT,
    QUERY_COMPLEXITY_SUBAGENT,
    QUERY_REWRITER_SUBAGENT,
    TEXT2SQL_SUBAGENT,
    HEALTH_INSPECTION_SUBAGENT,
    DEVICE_REPORT_SUBAGENT,
    COMPARE_ANALYSIS_SUBAGENT,
    COMPLEX_ANALYSIS_SUBAGENT,
)

# ── 认证模块 ──
from auth.auth_routes import router as auth_router
from auth.permission_routes import router as permission_router
from auth.jwt_handler import get_user_from_token
from auth import get_permission_checker, get_tenant_context_from_token

# ── 所有子Agent ──
# 只保留真正需要「上下文隔离 + 多步推理」的数据管道类子Agent：
#   - query-rewriter            : 多轮对话改写（结合历史独立推理）
#   - query-complexity-classifier: 查询复杂度判定
#   - text2sql / complex-query-extractor : 自然语言 → SQL
#   - db-fetch                  : 执行 SQL 并导出 CSV
#   - capacity-analysis         : OEE 多步分析（SQL → CSV → Python 绘图 → PDF）
#   - health-inspection         : 设备健康巡检（5维扫描 → 判定 → 报告 → PDF）
#   - device-report             : 设备整体运行综合报告（多板块汇总 → PDF）
#   - compare-analysis          : 同比环比/多实体深度对比（对齐取数 → 对比 → PDF）
#   - complex-analysis          : 复杂算法分析（SQL拉数 → Python科学计算 → PDF）
# 单步确定性业务域（根因分析 / 安道拓 / 海力故障分析）已下沉为技能（skills/），
# 由主 Agent 读取对应 SKILL.md 后直接调用工具执行，无需独立子Agent。
ALL_SUBAGENTS = [
    QUERY_REWRITER_SUBAGENT,
    QUERY_COMPLEXITY_SUBAGENT,
    TEXT2SQL_SUBAGENT,
    COMPLEX_QUERY_SUBAGENT,
    DB_FETCH_SUBAGENT,
    CAPACITY_ANALYSIS_SUBAGENT,
    HEALTH_INSPECTION_SUBAGENT,
    DEVICE_REPORT_SUBAGENT,
    COMPARE_ANALYSIS_SUBAGENT,
    COMPLEX_ANALYSIS_SUBAGENT,
]

# 需要注入可用工具（execute_sqls / finalize_capacity_report 等）的多步分析子Agent
# 这些子Agent 会走「SQL 取数 → Python 脚本 → Markdown → PDF」链路。
for _sub in (
    CAPACITY_ANALYSIS_SUBAGENT,
    HEALTH_INSPECTION_SUBAGENT,
    DEVICE_REPORT_SUBAGENT,
    COMPARE_ANALYSIS_SUBAGENT,
    COMPLEX_ANALYSIS_SUBAGENT,
):
    _sub["tools"] = CUSTOM_TOOLS


# ============================================================
# 技能系统配置（渐进式披露）
# ============================================================

# SkillsMiddleware：自动加载 skills/ 目录下的 SKILL.md 文件
# 只在系统提示词中暴露技能的 name + description，执行时才加载完整 prompt
logger.info("初始化 SkillsMiddleware | sources=%s", SKILL_BASE_DIR)
# virtual_mode=True: 使用虚拟路径（/skills/...）映射到 root_dir 下的实际文件
# 避免 Windows 绝对路径不被 FilesystemBackend 支持的问题
_skills_fs_backend = LocalShellBackend(
    root_dir=str(PROJECT_ROOT),  # 改为 PROJECT_ROOT，shell cwd 进入 deepagent_plc/，相对路径 skills/... 可用
    virtual_mode=True,
    inherit_env=True,  # 继承父进程 PATH，conda 的 python 可用
)
_skills_middleware = SkillsMiddleware(
    backend=_skills_fs_backend,
    sources=["skills"],
)
logger.info("SkillsMiddleware 初始化完成 | root_dir=%s virtual_mode=True", PROJECT_ROOT)



# ============================================================
# 创建 Deep Agent
# ============================================================

logger.info("=" * 50)
logger.info("开始创建 Deep Agent | model=%s subagents=%s",
            LLM_MODEL, [s["name"] for s in ALL_SUBAGENTS])
logger.info("=" * 50)

try:
    t0 = time.monotonic()
    _checkpointer = InMemorySaver()
    logger.info("Checkpointer 已创建 (InMemorySaver)")
    agent = create_deep_agent(
        model=_llm_instance,
        tools=CUSTOM_TOOLS,
        system_prompt=MAIN_SYSTEM_PROMPT,
        backend=_skills_fs_backend,
        middleware=[_skills_middleware, _deepseek_text_middleware, _token_usage_middleware],
        subagents=ALL_SUBAGENTS,
        checkpointer=_checkpointer,
    )
    elapsed = time.monotonic() - t0
    logger.info("Deep Agent 创建成功 | elapsed=%.2fs model=%s type=%s checkpointer=InMemorySaver",
                elapsed, LLM_MODEL, type(agent).__name__)
except Exception:
    logger.exception("Deep Agent 创建失败")
    print(f"[ERROR] 请确保已正确配置 API Key 和模型")
    raise


# ============================================================
# FastAPI 应用
# ============================================================

logger.info("创建 FastAPI 应用")
app = FastAPI(
    title="DeepAgent PLC 产线智能分析系统",
    description=(
        "基于 langchain-ai/deepagents 的多Agent协作系统，"
        "专注于工业PLC产线日志的报警根因分析。"
        "支持意图识别 → 根因分析 的智能分析流程。"
    ),
    version="1.0.0",
)
logger.info("FastAPI 应用创建完成")

# ── CORS 跨域中间件（允许浏览器跨域请求）──
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
logger.info("CORS 中间件已启用")

# ── 注册认证路由 ──
app.include_router(auth_router)
app.include_router(permission_router)

# ── 注册管理后台路由 ──
from admin import datasource_router
app.include_router(datasource_router)
logger.info("管理后台 API 已注册")

# ── 注册设备文档管理路由 ──
from routes.document_routes import router as doc_router
from device_management import init_doc_db
app.include_router(doc_router)
logger.info("设备文档管理 API 已注册")

# ── 注册汽车座椅产线路由（拓扑查询 + InfluxDB 时序查询）──
from routes.seat_line_routes import router as seat_router
app.include_router(seat_router)
logger.info("汽车座椅产线 API 已注册")

# ── 注册延锋座椅发泡线路由（拓扑查询 + InfluxDB 时序查询 + 产线专项）──
from routes.foam_line_routes import router as foam_router
app.include_router(foam_router)
logger.info("延锋座椅发泡线 API 已注册")

# ── 注册设备指标阈值告警路由（规则增删查改 + 干跑评估 + 事件历史）──
from routes.threshold_routes import router as threshold_router
app.include_router(threshold_router)
logger.info("设备指标阈值告警 API 已注册")

# ── 注册质量指标路由（SPC 控制图 / CPK / CMK / 判异告警 / 能力看板）──
from routes.quality_routes import router as quality_router
app.include_router(quality_router)
logger.info("质量指标 API 已注册")

# ── 注册本体层路由（语义查询 + 影响传播 + JSON-LD 导出）──
from routes.ontology_routes import router as ontology_router
app.include_router(ontology_router)
logger.info("本体层 API 已注册")

# ── 注册本体知识管理路由（实体/规则/关系 CRUD + PFMEA 溯源 + 文档导入/LLM 建模）──
from routes.ontology_manage_routes import router as ontology_manage_router
app.include_router(ontology_manage_router)
logger.info("本体知识管理 API 已注册")

# ── 注册生产制造管理路由（工单/排程/人员/维保/ECN/物料流转）──
from routes.production_routes import router as production_router
app.include_router(production_router)
logger.info("生产制造管理 API 已注册")

# ── 注册供应链管理路由（预测/采购/供应商/交付风险/不良品帕累托）──
from routes.supply_routes import router as supply_router
app.include_router(supply_router)
logger.info("供应链管理 API 已注册")

# ── 注册追溯管理路由（ST90 序列号双向追溯）──
from routes.trace_routes import router as trace_router
app.include_router(trace_router)
logger.info("追溯管理 API 已注册")

# ── 注册 LLM 用量统计路由（日/周/月/自定义窗口统计 + 费用估算 + 配额水位）──
from routes.usage_routes import router as usage_router

# ── 聊天门户路由（会话状态 / 聊天附件上传与文件管理）──
from routes.chat_portal_routes import STATUS_INFO as _PORTAL_STATUS_INFO
from routes.chat_portal_routes import get_public_base_url
from routes.chat_portal_routes import router as chat_portal_router
app.include_router(usage_router)

# ── 注册聊天门户路由并回填状态信息（model/skills_count 由主服务提供，避免循环导入）──
app.include_router(chat_portal_router)
try:
    _PORTAL_STATUS_INFO.update(
        model=LLM_MODEL,
        version="1.0.0",
        skills_count=len(list(SKILL_BASE_DIR.glob("*/SKILL.md"))),
    )
except Exception as _portal_err:  # noqa: BLE001
    logger.warning("聊天门户状态信息回填失败 | error=%s", _portal_err)
logger.info("聊天门户 API 已注册 | /api/portal/status /api/chat/upload /api/chat/files")
logger.info("LLM 用量统计 API 已注册")

# ── 注册 AI 人效价值分析路由（人效总量/趋势/按意图/按技能/按用户 下钻 + 明细审计）──
from routes.ai_efficiency_routes import router as ai_efficiency_router
app.include_router(ai_efficiency_router)
logger.info("AI 人效价值分析 API 已注册 | /api/ai-efficiency/*")

# 初始化文档数据库表
init_doc_db()
logger.info("文档数据库表初始化完成")


# ── 注册 P1-4 拆分出的端点（系统 / 对话 / 会话历史 / 用户管理）──
app.include_router(system_router)
app.include_router(chat_router)
app.include_router(conversation_router)
app.include_router(user_admin_router)
logger.info("系统/对话/会话历史/用户管理 API 已注册 | /health /download /chat /chat/stream /conversations /api/users")


# ── 初始化数据库表（幂等；数据库未就绪时静默失败）──
init_databases()


# ── 生命周期：注册后台调度器（停线风险/指标阈值/质量 SPC/供应链/用量统计）──
register_lifecycle(app)

# ============================================================
# 启动入口
# ============================================================

if __name__ == "__main__":
    logger.info("=" * 60)
    logger.info("启动 DeepAgent PLC 产线智能分析系统")
    logger.info("  基于 langchain-ai/deepagents 框架")
    logger.info("=" * 60)
    logger.info("  模型: %s", LLM_MODEL)
    logger.info("  基础URL: %s", LLM_CONFIG.get("base_url"))
    logger.info("  技能目录: %s", SKILL_BASE_DIR)
    logger.info("  日志目录: %s", LOG_DIR)
    logger.info("  Skills: %s", SKILL_BASE_DIR)
    logger.info("  子Agent: %s", [s["name"] for s in ALL_SUBAGENTS])
    logger.info("  自定义工具: %s", [t.name for t in CUSTOM_TOOLS])
    logger.info("=" * 60)
    logger.info("  启动服务: http://localhost:8000")
    logger.info("  API文档:  http://localhost:8000/docs")
    logger.info("=" * 60)

    uvicorn.run(
        "server:app",
        host="0.0.0.0",
        port=8000,
        reload=False,  # Windows + Store版Python 下 reload=True 会因 multiprocessing 死锁崩溃
        log_level="info",
    )
