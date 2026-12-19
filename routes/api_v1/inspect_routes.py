# -*- coding: utf-8 -*-
"""routes.api_v1.inspect_routes —— 例行化巡检中心。

它把 ``services.inspect`` 的能力暴露成三层：

    计划层  GET  /inspect/plans                列表（含 nextRunAt）
            PATCH /inspect/plans/{task_id}     改 cron / 启停 / 阈值
            POST /inspect/plans/{task_id}/run  立即执行一次（不等 cron）
    批次层  GET  /inspect/runs                 执行台账（谁在什么时候跑了多久命中多少）
            POST /inspect/run-all              一键全跑（演示/补数用）
    实例层  GET  /inspect/alarms               告警实例（可筛选待处理）
            POST /inspect/alarms/{id}/ack      确认
            POST /inspect/alarms/{id}/mute     静默 N 分钟
            POST /inspect/alarms/{id}/dispatch 派单（生成整改工单）
            POST /inspect/alarms/{id}/close    闭环
    汇总    GET  /inspect/overview             首页卡片
            GET  /inspect/stats                计数分布
            GET  /inspect/scheduler            调度器是否在跑（排查"没自动跑"）

**路由声明顺序很重要**：``/overview``、``/plans``、``/runs``、``/alarms``、
``/stats``、``/scheduler`` 这些静态段必须在 ``/alarms/{alarm_id}`` 之前声明。

写接口一律走 POST + Query 参数（与既有 ``rectify_routes`` 保持一致），
前端 ``api/index.js`` 里用 ``httpPost(path, params)`` 直接拼 querystring。
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from routes.api_v1.envelope import (
    Timer,
    new_trace_id,
    ok,
    ok_page,
)
from routes.api_v1._leak_guard import actor_of
from services import inspect as inspect_service

router = APIRouter(prefix="/inspect", tags=["v1 · inspect"])


# ── 汇总 / 运行环境（静态段先声明）────────────────────────────
@router.get("/overview", summary="巡检总览（计划数/上次/下次/24h 命中/待处理）")
def inspect_overview():
    with Timer() as t:
        data = inspect_service.overview()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/stats", summary="告警实例计数（按状态/等级/类型）")
def inspect_stats():
    with Timer() as t:
        data = inspect_service.alarm_stats()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.get("/scheduler", summary="调度器运行状态（排查『没有自动跑』）")
def inspect_scheduler():
    from core import scheduler

    with Timer() as t:
        data = scheduler.status()
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 计划层 ───────────────────────────────────────────────────
@router.get("/plans", summary="巡检计划列表")
def inspect_plans(
    enabled_only: int = Query(0, ge=0, le=1, description="1 = 只看启用中的"),
):
    with Timer() as t:
        items = inspect_service.list_tasks(enabled_only=bool(enabled_only))
    return ok_page(items, page=1, page_size=len(items) or 1, total=len(items),
                   query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/plans/{task_id}", summary="修改巡检计划（cron / 启停 / 阈值）")
def inspect_plan_patch(
    task_id: str,
    cron: str | None = Query(None, description="5 段 cron，如 */5 * * * *"),
    enabled: int | None = Query(None, ge=0, le=1, description="1 启用 / 0 暂停"),
    params: str | None = Query(None, description="JSON 字符串，浅合并进原 params"),
):
    import json

    parsed = None
    if params:
        try:
            parsed = json.loads(params)
        except ValueError as exc:
            from core.api_errors import bad_param

            raise bad_param(f"params 不是合法 JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            from core.api_errors import bad_param

            raise bad_param("params 必须是 JSON 对象")

    with Timer() as t:
        data = inspect_service.update_task(
            task_id,
            cron=cron,
            enabled=None if enabled is None else bool(enabled),
            params=parsed,
        )
        # cron/启停改了要立刻反映到调度器，不等 60 秒对账
        try:
            from core import scheduler

            scheduler.reload_jobs()
        except Exception:  # noqa: BLE001 - 调度器未启用不算错误
            pass
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/plans/{task_id}/run", summary="立即执行一次巡检（不等 cron）")
def inspect_plan_run(task_id: str):
    with Timer() as t:
        data = inspect_service.run_task(task_id, trigger_mode="manual")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/run-all", summary="一键执行全部启用中的巡检计划")
def inspect_run_all(
    kinds: str | None = Query(None, description="逗号分隔的巡检类型，缺省全部"),
):
    wanted = [k.strip() for k in (kinds or "").split(",") if k.strip()]
    with Timer() as t:
        data = inspect_service.run_all(trigger_mode="manual", kinds=wanted or None)
    return ok({
        "tasks": data,
        "total": len(data),
        "ok": sum(1 for r in data if r.get("status") == "ok"),
        "failed": sum(1 for r in data if r.get("status") == "failed"),
        "newHits": sum(int(r.get("newHits") or 0) for r in data),
    }, query_ms=t.ms, trace_id=new_trace_id())


# ── 批次层 ───────────────────────────────────────────────────
@router.get("/runs", summary="巡检执行台账")
def inspect_runs(
    task_id: str | None = Query(None),
    kind: str | None = Query(None),
    status: str | None = Query(None, description="running / ok / failed / skipped"),
    exclude_task_ids: str | None = Query(
        None, description="逗号分隔；折叠高频例行计划（keep_failed 保留其失败批次）",
    ),
    keep_failed: bool = Query(False, description="折叠时仍显示被排除计划的 failed 批次"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        excluded = [x.strip() for x in (exclude_task_ids or "").split(",") if x.strip()]
        items, total = inspect_service.list_runs(
            task_id=task_id, kind=kind, status=status,
            exclude_task_ids=excluded, keep_failed=keep_failed,
            page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/runs/latest", summary="每个计划最近一次的批次（列表页角标）")
def inspect_runs_latest():
    with Timer() as t:
        data = {}
        for task in inspect_service.list_tasks():
            rows, _total = inspect_service.list_runs(task_id=task["taskId"], page_size=1)
            data[task["taskId"]] = rows[0] if rows else None
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 实例层 ───────────────────────────────────────────────────
@router.get("/alarms", summary="巡检告警实例列表")
def inspect_alarms(
    kind: str | None = Query(None, description="spc/cpk/equipment/rectify/supplier"),
    level: str | None = Query(None, description="红灯 / 判异 / 预警"),
    status: str | None = Query(None, description="待处理 / 已确认 / 已静默 / 已派单 / 已闭环"),
    subject: str | None = Query(None, description="点位号 / 设备号 / 工单号 / 供应商代码"),
    keyword: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
):
    with Timer() as t:
        items, total = inspect_service.list_alarms(
            kind=kind, level=level, status=status, subject=subject,
            keyword=keyword, page=page, page_size=page_size,
        )
    return ok_page(items, page=page, page_size=page_size, total=total,
                   query_ms=t.ms, trace_id=new_trace_id())


@router.get("/alarms/{alarm_id}", summary="巡检告警详情")
def inspect_alarm_detail(alarm_id: str):
    with Timer() as t:
        data = inspect_service.get_alarm(alarm_id)
    if data is None:
        from core.api_errors import not_found

        raise not_found(f"告警 {alarm_id} 不存在")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/alarms/{alarm_id}/ack", summary="确认告警")
def inspect_alarm_ack(
    alarm_id: str,
    request: Request,
    note: str = Query("", description="确认说明"),
):
    with Timer() as t:
        data = inspect_service.ack_alarm(alarm_id, operator=actor_of(request), note=note)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/alarms/{alarm_id}/mute", summary="静默告警 N 分钟")
def inspect_alarm_mute(
    alarm_id: str,
    request: Request,
    minutes: int = Query(60, ge=1, le=43200, description="静默分钟数"),
    note: str = Query(""),
):
    with Timer() as t:
        data = inspect_service.mute_alarm(
            alarm_id, operator=actor_of(request), minutes=minutes, note=note,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/alarms/{alarm_id}/close", summary="人工闭环告警")
def inspect_alarm_close(
    alarm_id: str,
    request: Request,
    note: str = Query(""),
):
    with Timer() as t:
        data = inspect_service.close_alarm(alarm_id, operator=actor_of(request), note=note)
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/alarms/{alarm_id}/dispatch", summary="派单（生成整改工单）")
def inspect_alarm_dispatch(
    alarm_id: str,
    request: Request,
    dept: str = Query("质量部", description="责任部门"),
    person: str = Query("", description="责任人"),
    measure: str = Query("", description="初始整改措施"),
    plan_finish: str | None = Query(None, description="计划完成时间 YYYY-MM-DD"),
):
    with Timer() as t:
        data = inspect_service.dispatch_alarm(
            alarm_id, operator=actor_of(request), dept=dept, person=person,
            measure=measure, plan_finish=plan_finish,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
