# -*- coding: utf-8 -*-
"""routes.system_routes — 系统级端点。

包含：/health、/notify/test、/monitor/downtime_alerts、/download、
/alarm_stats、/recommended_questions（P1-4 从 server.py 抽取，路由与行为不变）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pymysql
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from auth.jwt_handler import get_user_from_token
from core import app_runtime as _rt
from core.llm_runtime import LLM_MODEL, _llm_instance
from core.paths import (
    DOWNLOAD_ALLOWED_EXTS,
    DOWNLOAD_MIME_TYPES,
    DOWNLOAD_ROOTS,
    PROJECT_ROOT,
    SKILL_BASE_DIR,
    current_download_roots,
    current_project_root,
)
from core.usage_runtime import (
    QuotaExceededError,
    _check_quota_or_raise,
    _finalize_usage_tracking,
    record_model_response,
    start_request_tracking,
)

router = APIRouter(tags=["系统与工具"])
logger = logging.getLogger("deepagent_plc")

# ── API 路由 ──

@router.get("/health")
async def health_check():
    """健康检查"""
    logger.debug("GET /health")
    return {
        "status": "ok",
        "service": "DeepAgent PLC",
        "model": LLM_MODEL,
        "version": "1.0.0",
    }


@router.post("/notify/test")
async def notify_test():
    """向所有已启用通知渠道（短信/邮件/Webhook）发送测试消息，验证配置连通性。"""
    from tools.notify_service import test_channels

    results = test_channels()
    return {"status": "ok", "channels": results}


@router.get("/monitor/downtime_alerts")
async def get_downtime_alerts(date: str | None = None, customer: str | None = None):
    """查询停线风险告警产物（只读）。

    Args:
        date: 业务日期 YYYYMMDD，默认今天。
        customer: 客户标识或中文关键词，不传则返回所有已注册客户。
    """
    import re as _re
    from tools.aps_registry import APS_REGISTRY, normalize_customer

    date_str = (date or datetime.now().strftime("%Y%m%d")).strip()
    if not _re.fullmatch(r"\d{8}", date_str):
        raise HTTPException(status_code=400, detail="date 必须为 YYYYMMDD 格式")

    if customer:
        cust_key = normalize_customer(customer)
        if not cust_key:
            raise HTTPException(status_code=404, detail=f"未知客户: {customer}")
        customers = [cust_key]
    else:
        customers = list(APS_REGISTRY.keys())

    # aps_contract 经 core.skill_bridge 获取（P1-5：后端不再注入 skills 路径）
    from core.skill_bridge import aps_contract as _contract

    alerts: dict[str, Any] = {}
    for cust in customers:
        phys = _contract.physical_path(_contract.STAGE_MONITOR, cust, date_str)
        if os.path.exists(phys):
            with open(phys, "r", encoding="utf-8") as f:
                alerts[cust] = json.load(f)
    return {"status": "ok", "date": date_str, "alerts": alerts,
            "hint": "重大停机确认后可人工触发动态重排: run_aps_stage('reschedule', customer, start, end)"}


@router.get("/download")
async def download_report(filename: str, inline: int = 0, token: str | None = None):
    """Download a report/artifact file by name. 多根白名单 + 两种形态 + 中文编码兼容。

    聊天门户产物体系扩展：
      - 后缀白名单见 DOWNLOAD_ALLOWED_EXTS（md/pdf/png/csv/xlsx/log/txt/html/json 等）；
      - inline=1 时以 inline 方式返回（浏览器内预览：图片/文本/PDF）；
      - token 为可选 JWT（供 <a>/iframe 等无法携带 Authorization header 的场景校验）。

    支持两种 filename 形态：
      1. 子路径（推荐，新链接形态）：相对项目根、白名单目录内的路径，
         如 'log/output/x.pdf'（URL 编码后 %2F）；
      2. basename（旧链接兼容）：如 'x.pdf'，按白名单根顺序（data/ → log/output/）
         递归查找。
    兼容 URL 一次/二次编码（浏览器可能对 % 再编码）。
    """
    # ── 解码候选：原始、一次解码、二次解码（兼容浏览器对 % 的二次编码）──
    decoded: list[str] = []
    seen: set[str] = set()
    for cand in (filename, unquote(filename), unquote(unquote(filename))):
        if cand and cand not in seen:
            decoded.append(cand)
            seen.add(cand)

    roots = [r.resolve() for r in current_download_roots()]
    project_root = current_project_root().resolve()
    file_path: Path | None = None

    # ── 1) 子路径形态：相对项目根解析后必须落在某白名单根内（防穿越）──
    for cand in decoded:
        p_raw = Path(cand)
        if not p_raw.parts or p_raw.is_absolute() or ".." in p_raw.parts:
            continue
        if any(part.startswith(".") for part in p_raw.parts):
            continue
        candidate = (project_root / p_raw).resolve()
        if any(candidate.is_relative_to(root) for root in roots) and candidate.is_file():
            file_path = candidate
            break

    # ── 2) basename 兜底：按白名单根顺序递归 glob（向后兼容旧归档链接）──
    if file_path is None:
        import fnmatch
        for cand in decoded:
            base = Path(cand).name
            if not base or base.startswith("."):
                continue
            for root in roots:
                for p in root.rglob("*"):
                    if p.is_file() and fnmatch.fnmatch(p.name, base):
                        file_path = p.resolve()
                        break
                if file_path is not None:
                    break
            if file_path is not None:
                break

    if file_path is None or not file_path.exists():
        raise HTTPException(status_code=404, detail=f"File not found: {filename}")

    # ── 可选 token 鉴权（<a>/iframe 场景；不传则保持旧行为，兼容历史链接）──
    if token is not None and not get_user_from_token(token):
        raise HTTPException(status_code=401, detail="Token 无效或已过期")

    suffix = file_path.suffix.lower()
    if suffix not in DOWNLOAD_ALLOWED_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型: {suffix or '(无后缀)'}，仅允许 {', '.join(sorted(DOWNLOAD_ALLOWED_EXTS))}",
        )

    media_type = DOWNLOAD_MIME_TYPES.get(suffix, "application/octet-stream")
    if inline:
        # 预览模式：浏览器内联展示（图片/文本/PDF）
        return FileResponse(
            path=file_path,
            media_type=media_type,
            headers={"Content-Disposition": f'inline; filename="{file_path.name}"'},
        )
    return FileResponse(
        path=file_path,
        media_type=media_type,
        filename=file_path.name,
    )


# ── 每日报警统计响应模型 ──

class DailyAlarmStatsItem(BaseModel):
    report_date: str = Field(..., description="统计日期 YYYY-MM-DD")
    total_events: int = Field(0, description="异常事件总数")
    error_events: int = Field(0, description="ERROR 级别事件数")
    alarm_signals: int = Field(0, description="独立报警信号数")
    error_pct: float = Field(0.0, description="ERROR 占比 (%)")
    alarm_pct: float = Field(0.0, description="独立报警占比 (%)")


class DailyAlarmStatsResponse(BaseModel):
    success: bool = Field(True, description="请求是否成功")
    data: list[DailyAlarmStatsItem] = Field(default_factory=list, description="统计数据列表")
    message: str = Field("", description="附加消息")


@router.get("/alarm_stats", response_model=DailyAlarmStatsResponse)
async def get_alarm_stats(
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
):
    """
    查询每日报警统计信息。

    支持三种查询模式：
    - 单日查询:  ?date=2026-03-06
    - 范围查询:  ?start_date=2026-02-01&end_date=2026-03-31
    - 全部查询:  不传任何参数则返回所有日期的统计数据

    返回 daily_alarm_stats 表中的六大指标：
    - total_events:  异常事件总数
    - error_events:  ERROR 级别事件数
    - alarm_signals: 独立报警信号数
    - error_pct:     ERROR 占比 (%)
    - alarm_pct:     独立报警占比 (%)
    """
    # DB config（统一由 core.config_manager 管理）
    from core.config_manager import get_connection as _get_conn

    # 参数校验：date 与 start_date/end_date 互斥
    if date and (start_date or end_date):
        raise HTTPException(
            status_code=400,
            detail="参数 'date' 与 'start_date'/'end_date' 不能同时使用。请使用单日查询或范围查询之一。",
        )

    # 日期格式简单校验
    date_re = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    for key, val in [("date", date), ("start_date", start_date), ("end_date", end_date)]:
        if val and not date_re.match(val):
            raise HTTPException(
                status_code=400,
                detail=f"参数 '{key}' 格式错误，应为 YYYY-MM-DD，实际值: {val}",
            )

    try:
        conn = _get_conn()
        cur = conn.cursor()

        sql = "SELECT report_date, total_events, error_events, alarm_signals, error_pct, alarm_pct FROM daily_alarm_stats"
        params: tuple = ()

        if date:
            sql += " WHERE report_date = %s"
            params = (date,)
        elif start_date and end_date:
            sql += " WHERE report_date BETWEEN %s AND %s"
            params = (start_date, end_date)
        elif start_date:
            sql += " WHERE report_date >= %s"
            params = (start_date,)
        elif end_date:
            sql += " WHERE report_date <= %s"
            params = (end_date,)

        sql += " ORDER BY report_date ASC"

        logger.info("[alarm_stats] 查询 | sql=%s params=%s", sql, params)
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        conn.close()

        data = [
            DailyAlarmStatsItem(
                report_date=str(r[0]),
                total_events=int(r[1]),
                error_events=int(r[2]),
                alarm_signals=int(r[3]),
                error_pct=float(r[4]) if r[4] is not None else 0.0,
                alarm_pct=float(r[5]) if r[5] is not None else 0.0,
            )
            for r in rows
        ]

        logger.info("[alarm_stats] 返回 %d 条记录", len(data))
        message = f"共 {len(data)} 条记录"
        if date and not data:
            message = f"日期 {date} 无报警统计数据"

        return DailyAlarmStatsResponse(success=True, data=data, message=message)

    except pymysql.Error as e:
        logger.exception("[alarm_stats] 数据库查询失败")
        raise HTTPException(status_code=500, detail=f"数据库查询失败: {str(e)}")


# ── 推荐问题 请求/响应模型 ──

class RecommendedQuestionsRequest(BaseModel):
    type: str = Field(
        default="root_cause_analysis",
        description="分析类型：root_cause_analysis（根因分析）、capacity_analysis（产能OEE分析）",
        examples=["root_cause_analysis", "capacity_analysis"],
    )
    count: int = Field(
        default=5,
        ge=1,
        le=10,
        description="返回的推荐问题数量，1-10 条",
    )


class RecommendedQuestionsItem(BaseModel):
    question: str = Field(..., description="推荐问题文本")
    category: str = Field(..., description="该问题所属的子类别")


class RecommendedQuestionsResponse(BaseModel):
    success: bool = Field(True, description="请求是否成功")
    type: str = Field(..., description="分析类型")
    questions: list[RecommendedQuestionsItem] = Field(default_factory=list, description="推荐问题列表")
    message: str = Field("", description="附加消息")


# ── 各分析类型的推荐问题 Prompt 模板 ──

_RECOMMENDED_QUESTIONS_PROMPTS: dict[str, str] = {
    "root_cause_analysis": """你是一个工业PLC产线报警根因分析系统的推荐问题生成器。
用户即将使用根因分析功能，该功能可以：
- 分析指定日期的PLC产线报警日志
- 追踪故障事件的传导链条
- 识别报警根因并给出处理建议
- 生成结构化的根因分析报告（含时间线、根因结论、改进建议）

请生成 {count} 个用户可能会问的、与根因分析相关的自然语言问题。
问题应当覆盖以下场景：单日故障分析、多日趋势对比、特定设备/工站故障排查、报警频次分析。
每个问题应当自然、具体、可执行。

请严格按以下 JSON 数组格式返回，不要包含任何其他文字：
[{{"question": "问题文本", "category": "子类别"}}]""",

    "capacity_analysis": """你是一个工业OEE产能效益分析系统的推荐问题生成器。
用户即将使用产能效益分析功能，该功能基于 OEE 五张核心数据库表：
- oee_machine_config（设备配置）
- oee_daily_summary（每日OEE汇总）
- oee_production_records（生产记录）
- oee_downtime_events（停机事件）
- oee_quality_inspections（质量检验）

支持的分析维度包括：OEE概览、设备对比排名、趋势分析、六大损失分析、停机帕累托分析、
质量缺陷分布、班次效率对比、产能改善建议等。

请生成 {count} 个用户可能会问的、与OEE产能效益分析相关的自然语言问题。
问题应当覆盖不同分析维度和不同设备/时间范围。
每个问题应当自然、具体、可执行。

请严格按以下 JSON 数组格式返回，不要包含任何其他文字：
[{{"question": "问题文本", "category": "子类别"}}]""",
}

# 包含别名映射，方便用户使用简称
_TYPE_ALIASES: dict[str, str] = {
    "oee": "capacity_analysis",
    "产能": "capacity_analysis",
    "根因": "root_cause_analysis",
    "报警": "root_cause_analysis",
}


@router.post("/recommended_questions", response_model=RecommendedQuestionsResponse)
async def get_recommended_questions(req: RecommendedQuestionsRequest, request: Request):
    """根据分析类型，由大模型生成推荐问题列表。

    支持的 type 值：
    - root_cause_analysis  根因分析（报警日志）
    - capacity_analysis    产能效益分析（OEE）

    也支持中文别名：oee/产能 → capacity_analysis，根因/报警 → root_cause_analysis。
    """
    import re as _re

    # 别名解析
    resolved_type = _TYPE_ALIASES.get(req.type.strip().lower(), req.type.strip())

    if resolved_type not in _RECOMMENDED_QUESTIONS_PROMPTS:
        valid_types = list(_RECOMMENDED_QUESTIONS_PROMPTS.keys())
        raise HTTPException(
            status_code=400,
            detail=f"不支持的分析类型 '{req.type}'。支持的类型: {valid_types}",
        )

    prompt_template = _RECOMMENDED_QUESTIONS_PROMPTS[resolved_type]
    system_prompt = prompt_template.format(count=req.count)

    # ── 提取用户上下文（用于用量计费归户）──
    _rq_user_context: dict[str, Any] = {}
    _rq_auth = request.headers.get("Authorization", "")
    if _rq_auth.startswith("Bearer "):
        _rq_user = get_user_from_token(_rq_auth[7:])
        if _rq_user:
            _rq_user_context = {
                "user_id": _rq_user.get("user_id"),
                "username": _rq_user.get("username"),
                "tenant_id": _rq_user.get("tenant_id"),
            }

    # ── 配额前置检查 ──
    try:
        _rt.resolve("_check_quota_or_raise", _check_quota_or_raise)(_rq_user_context.get("tenant_id"))
    except QuotaExceededError as _qe:
        raise HTTPException(
            status_code=429,
            detail={"error": "quota_exceeded", "message": str(_qe)},
        )

    # 该接口直连 LLM（不走 Agent 中间件管道），需手动启动用量追踪
    _usage_ctx = start_request_tracking(
        user_id=_rq_user_context.get("user_id"),
        username=_rq_user_context.get("username"),
        endpoint="/recommended_questions",
        model=_rt.resolve("LLM_MODEL", LLM_MODEL),
        intent=f"recommended_questions:{resolved_type}",
        tenant_id=_rq_user_context.get("tenant_id"),
    )

    logger.info("[recommended_questions] 请求 | type=%s resolved=%s count=%d",
                req.type, resolved_type, req.count)

    try:
        # 直接调用 LLM，不使用 Agent 管道，保证稳定可靠
        t0 = time.monotonic()
        response = await _rt.resolve("_llm_instance", _llm_instance).ainvoke([
            HumanMessage(content=system_prompt),
        ])
        elapsed = time.monotonic() - t0
        raw_text = (response.content or "").strip()
        # 手动记录该次模型调用的 token 用量（绕过了中间件管道）
        record_model_response(response)
        # ── 用量收尾：快照 → 配额入账 → 落库（明细+日聚合）──
        _rq_token_usage = await _finalize_usage_tracking(
            _usage_ctx, status="ok", elapsed_ms=elapsed * 1000,
        )

        logger.info("[recommended_questions] LLM 返回 | elapsed=%.2fs len=%d prefix=%s",
                    elapsed, len(raw_text), raw_text[:80])

        # 解析 JSON：尝试多种方式从 LLM 回复中提取 JSON 数组
        questions_data: list[dict] = []

        # 方式1：直接解析
        try:
            parsed = json.loads(raw_text)
            if isinstance(parsed, list):
                questions_data = parsed
        except json.JSONDecodeError:
            pass

        # 方式2：从 markdown 代码块中提取
        if not questions_data:
            m = _re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', raw_text)
            if m:
                try:
                    parsed = json.loads(m.group(1))
                    if isinstance(parsed, list):
                        questions_data = parsed
                except json.JSONDecodeError:
                    pass

        # 方式3：查找 JSON 数组
        if not questions_data:
            m = _re.search(r'\[\s*\{[\s\S]*?\}\s*\]', raw_text)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                    if isinstance(parsed, list):
                        questions_data = parsed
                except json.JSONDecodeError:
                    pass

        if not questions_data:
            logger.warning("[recommended_questions] 无法解析 LLM 返回的 JSON | raw=%s", raw_text[:300])
            return RecommendedQuestionsResponse(
                success=False,
                type=resolved_type,
                questions=[],
                message=f"大模型返回格式异常，无法解析推荐问题。原始返回: {raw_text[:200]}",
            )

        # 构造响应
        items = [
            RecommendedQuestionsItem(
                question=item.get("question", ""),
                category=item.get("category", "综合"),
            )
            for item in questions_data[: req.count]
            if item.get("question")
        ]

        logger.info("[recommended_questions] 成功 | type=%s count=%d elapsed=%.2fs",
                    resolved_type, len(items), elapsed)

        return RecommendedQuestionsResponse(
            success=True,
            type=resolved_type,
            questions=items,
            message=f"成功生成 {len(items)} 个推荐问题",
        )

    except Exception as e:
        logger.exception("[recommended_questions] 异常 | type=%s error=%s", req.type, e)
        try:
            await _finalize_usage_tracking(
                _usage_ctx, status="error", error_msg=str(e),
            )
        except Exception:  # noqa: BLE001
            pass
        raise HTTPException(status_code=500, detail=f"生成推荐问题失败: {str(e)}")

