# -*- coding: utf-8 -*-
"""``/api/v1/inspect`` —— 例行化巡检中心（计划 / 执行台账 / 告警闭环 / 通知）。

三块业务对三个页面，共用一套 ``inspect_task → inspect_run → inspect_alarm`` 的
SQLite 台账（见 :mod:`services.inspect_service`）：

======================  =======================================================
巡检计划与调度           ``/plans``（增删改、试跑）、``/scheduler``（注册表）
巡检执行台账             ``/runs``、``/runs/latest``、``/runs/{run_id}``
巡检告警闭环             ``/alarms``、``/alarms/stats``、``/alarms/{id}/ack|mute|
                        dispatch|close``、``/alarms/{id}/actions``
======================  =======================================================

``/overview`` 是三个页面共用的头部 KPI，``/notify/*`` 是通知通道的自检。

**路由顺序有讲究**：``/alarms/stats`` 必须注册在 ``/alarms/{alarm_id}`` **之前**、
``/runs/latest`` 在 ``/runs/{run_id}`` 之前，否则 ``stats`` 会被当成一个 alarm_id
（jac 那边踩过这个坑，见 ``Inspect.vue`` 的失败重试逻辑）。

**写操作全部返回改完之后的完整对象**，而不是 ``{"ok": true}``：页面拿返回值直接
``Object.assign`` 到行上，不用再发一次 GET，也不用担心「乐观更新」跟数据库不一致。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Path, Query

from services import inspect_service as inspect
from services import notify_service

from .envelope import ok, ok_page

router = APIRouter(prefix="/inspect", tags=["inspect"])

_KIND_DESC = "巡检种类：`spc` / `cpk` / `plan` / `downtime` / `alarm_repeat` / `spec_gap`"
_TASK_DESC = "计划编号，如 `INS-DT-10M`（来自 `GET /inspect/plans` 的 `taskId`）"
_ALARM_DESC = "告警编号，如 `ALM-DOWNTIME-1a2b3c4d5e`"
_OPERATOR_DESC = "操作人（写进 `inspect_action` 留痕，便于追溯）"


def _reload() -> dict[str, Any]:
    """计划改完立刻重挂 job，别等 60 秒对账。"""
    try:
        from core import scheduler

        return scheduler.reload_jobs()
    except Exception as exc:  # noqa: BLE001 - 调度器不可用不该让写接口失败
        return {"error": f"{type(exc).__name__}: {exc}"}


# ================================================================== 总览
@router.get("/overview", summary="巡检中心总览（KPI / 24h 执行 / 趋势 / 下次执行）")
def overview() -> dict[str, Any]:
    payload = inspect.overview()
    return ok(
        payload,
        scheduler=payload.get("scheduler", {}),
        generated_at=payload.get("generatedAt"),
    )


@router.get("/scheduler", summary="调度器注册表（是否在跑 / 每个计划的下次执行时间）")
def scheduler_status() -> dict[str, Any]:
    from core import scheduler

    payload = scheduler.status()
    return ok(payload, running=payload.get("running"), timezone=payload.get("timezone"))


# ================================================================== 计划
@router.get("/plans", summary="巡检计划清单（含 cron 合法性 / 下次执行 / 上次结果）")
def plans(
    kind: str = Query("", description=_KIND_DESC),
    enabled_only: bool = Query(False, description="只看启用的计划"),
) -> dict[str, Any]:
    payload = inspect.list_plans(kind=kind, enabled_only=enabled_only)
    return ok(
        payload,
        total=payload.get("total"),
        enabled=payload.get("enabled"),
        kinds=payload.get("kinds", []),
    )


@router.get("/plans/{task_id}", summary="单个巡检计划")
def plan_detail(task_id: str = Path(description=_TASK_DESC)) -> dict[str, Any]:
    return ok(inspect.get_plan(task_id))


@router.patch("/plans/{task_id}", summary="改计划（cron / 启停 / 参数 / 名称）")
def plan_update(
    task_id: str = Path(description=_TASK_DESC),
    cron: str | None = Body(None, embed=True, description="5 段 cron，写库前真解析，非法返回 40001"),
    enabled: bool | None = Body(None, embed=True, description="是否启用"),
    params: dict[str, Any] | None = Body(None, embed=True, description="扫描参数（整份替换）"),
    name: str | None = Body(None, embed=True, description="计划名称"),
    operator: str = Body("", embed=True, description=_OPERATOR_DESC),
) -> dict[str, Any]:
    payload = inspect.update_plan(task_id, cron=cron, enabled=enabled, params=params, name=name)
    if operator:
        inspect._log_action(  # noqa: SLF001 - 同包内台账写入
            "plan_update",
            task_id=task_id,
            operator=operator,
            note="修改巡检计划",
            meta={"cron": payload.get("cron"), "enabled": payload.get("enabled")},
        )
    return ok(payload, scheduler=_reload())


@router.post("/plans/{task_id}/run", summary="立即试跑一条计划（同槽位重复调用返回 skipped）")
def plan_run(
    task_id: str = Path(description=_TASK_DESC),
    trigger: str = Query("manual", description="触发来源，写进 `inspect_run.trigger_kind`"),
    dry_run: bool = Query(False, description="只扫描不落库（页面「预览命中」用）"),
    notify: bool = Query(True, description="是否发通知；dry_run 时恒不发"),
) -> dict[str, Any]:
    payload = inspect.run_task(task_id, trigger=trigger, dry_run=dry_run, notify=notify)
    return ok(payload, status=payload.get("status"), hits=payload.get("hits"))


@router.post("/run-all", summary="立即跑所有启用的计划（一轮巡检）")
def run_all(
    kinds: str = Query("", description="只跑这几类，逗号分隔；留空全部"),
    trigger: str = Query("manual", description="触发来源"),
    dry_run: bool = Query(False, description="只扫描不落库"),
) -> dict[str, Any]:
    payload = inspect.run_all(kinds=kinds, trigger=trigger, dry_run=dry_run)
    return ok(
        payload,
        total=payload.get("total"),
        ok_count=payload.get("ok"),
        failed=payload.get("failed"),
        skipped=payload.get("skipped"),
        dry=payload.get("dry"),
    )


# ================================================================== 执行台账
@router.get("/runs", summary="巡检执行台账（分页，可按计划/种类/状态过滤）")
def runs(
    task_id: str = Query("", description="只看某条计划"),
    kind: str = Query("", description=_KIND_DESC),
    status: str = Query("", description="执行状态：`ok` / `failed` / `skipped` / `running`"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=200, description="每页条数"),
) -> dict[str, Any]:
    payload = inspect.list_runs(task_id=task_id, kind=kind, status=status, page=page, page_size=page_size)
    return ok_page(
        payload.get("items") or [],
        total=payload.get("total"),
        page=payload.get("page"),
        size=payload.get("size"),
        pages=payload.get("pages"),
        statuses=payload.get("statuses", []),
    )


@router.get("/runs/latest", summary="每条计划最近一次执行（计划页右侧「上次结果」列）")
def runs_latest() -> dict[str, Any]:
    payload = inspect.latest_runs()
    return ok(payload, total=payload.get("total"))


@router.get("/runs/{run_id}", summary="单次执行详情（含本轮命中的告警）")
def run_detail(run_id: str = Path(description="运行编号，如 `RUN-1a2b3c4d5e6f`")) -> dict[str, Any]:
    return ok(inspect.get_run(run_id))


# ================================================================== 告警闭环
@router.get("/alarms", summary="告警台账（分页，按等级排序，可按种类/状态/对象/关键字过滤）")
def alarms(
    kind: str = Query("", description=_KIND_DESC),
    level: str = Query("", description="等级：`红灯` / `判异` / `预警`"),
    status: str = Query("", description="状态：`待处理` / `已确认` / `已静默` / `已派单` / `已闭环`"),
    subject: str = Query("", description="只看某个对象（工位号 / 工单号 / 参数名）"),
    keyword: str = Query("", description="在标题/详情/编号里模糊匹配"),
    task_id: str = Query("", description="只看某条计划产生的告警"),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    page_size: int = Query(20, ge=1, le=200, description="每页条数"),
) -> dict[str, Any]:
    payload = inspect.list_alarms(
        kind=kind,
        level=level,
        status=status,
        subject=subject,
        keyword=keyword,
        task_id=task_id,
        page=page,
        page_size=page_size,
    )
    return ok_page(
        payload.get("items") or [],
        total=payload.get("total"),
        page=payload.get("page"),
        size=payload.get("size"),
        pages=payload.get("pages"),
        stats=payload.get("stats", {}),
    )


# 注意：这条必须注册在 /alarms/{alarm_id} 之前。
@router.get("/alarms/stats", summary="告警汇总（按状态 / 等级 / 种类）")
def alarm_stats() -> dict[str, Any]:
    payload = inspect.alarm_stats()
    return ok(payload, total=payload.get("total"), pending=payload.get("pending"))


@router.get("/alarms/{alarm_id}", summary="单条告警详情（含流转记录）")
def alarm_detail(alarm_id: str = Path(description=_ALARM_DESC)) -> dict[str, Any]:
    return ok(inspect.get_alarm(alarm_id))


@router.get("/alarms/{alarm_id}/actions", summary="告警流转记录（只增不改的留痕）")
def alarm_actions(
    alarm_id: str = Path(description=_ALARM_DESC),
    limit: int = Query(200, ge=1, le=1000, description="最多返回多少条"),
) -> dict[str, Any]:
    payload = inspect.list_actions(alarm_id, limit=limit)
    return ok(payload, total=payload.get("total"))


@router.post("/alarms/{alarm_id}/ack", summary="确认告警（待处理 → 已确认）")
def alarm_ack(
    alarm_id: str = Path(description=_ALARM_DESC),
    operator: str = Body("", embed=True, description=_OPERATOR_DESC),
    note: str = Body("", embed=True, description="确认说明"),
) -> dict[str, Any]:
    return ok(inspect.ack_alarm(alarm_id, operator=operator, note=note))


@router.post("/alarms/{alarm_id}/mute", summary="静默告警 N 分钟（0 表示立即失效）")
def alarm_mute(
    alarm_id: str = Path(description=_ALARM_DESC),
    minutes: int = Body(60, embed=True, description="静默分钟数，0 合法（立即失效），上限 43200"),
    operator: str = Body("", embed=True, description=_OPERATOR_DESC),
    note: str = Body("", embed=True, description="静默原因"),
) -> dict[str, Any]:
    return ok(inspect.mute_alarm(alarm_id, minutes=minutes, operator=operator, note=note))


@router.post("/alarms/{alarm_id}/dispatch", summary="派单整改（生成 RW-INS- 编号）")
def alarm_dispatch(
    alarm_id: str = Path(description=_ALARM_DESC),
    dept: str = Body("", embed=True, description="责任部门"),
    person: str = Body("", embed=True, description="责任人，**必填**"),
    measure: str = Body("", embed=True, description="整改措施"),
    plan_finish: str = Body("", embed=True, description="计划完成时间，如 `2026-12-01 18:00`"),
    operator: str = Body("", embed=True, description=_OPERATOR_DESC),
    note: str = Body("", embed=True, description="备注"),
) -> dict[str, Any]:
    return ok(
        inspect.dispatch_alarm(
            alarm_id,
            dept=dept,
            person=person,
            measure=measure,
            plan_finish=plan_finish,
            operator=operator,
            note=note,
        )
    )


@router.post("/alarms/{alarm_id}/close", summary="闭环告警（需给出结论）")
def alarm_close(
    alarm_id: str = Path(description=_ALARM_DESC),
    operator: str = Body("", embed=True, description=_OPERATOR_DESC),
    note: str = Body("", embed=True, description="闭环结论"),
) -> dict[str, Any]:
    return ok(inspect.close_alarm(alarm_id, operator=operator, note=note))


# ================================================================== 通知
@router.get("/notify/channels", summary="通知通道自检（邮件/短信/Webhook 是否可用及原因）")
def notify_channels() -> dict[str, Any]:
    payload = notify_service.describe_channels()
    return ok(payload, ready=payload.get("ready"), enabled=payload.get("enabled"))


@router.post("/notify/test", summary="发一条测试通知，验证凭据是否配通")
def notify_test(
    channel: str = Body("email", embed=True, description="`email` / `sms` / `webhook`"),
    to: str = Body("", embed=True, description="临时收件人；留空用配置里的名单"),
    note: str = Body("", embed=True, description="测试内容"),
) -> dict[str, Any]:
    payload = notify_service.send_test(channel=channel, to=to, note=note)
    return ok(payload, sent=payload.get("sent"), channel=payload.get("channel"))
