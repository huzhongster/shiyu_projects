# -*- coding: utf-8 -*-
"""routes.api_v1.alarm_routes —— 统一报警中心。

**路由声明顺序很重要**：``/stats`` 必须写在 ``/{alarm_id}`` 之前，
否则 ``GET /api/v1/alarm/stats`` 会被 ``/{alarm_id}`` 吃掉（FastAPI 按声明
顺序匹配）。下面已按此顺序排列，新增静态路径也必须放在动态路径之前。

前端 ``AlarmCenter.vue`` 只调 ``/list``，但要求每条报警**内嵌完整的**
``rootCause`` / ``trace`` / ``action`` 三段（页面从不调 ``/{id}``）：
  * ``rootCause`` = ``{dim, certainty, supplier, cause, evidence}``
  * ``trace`` = ``{batch, chain[], equipment, affected, conclusion}``
  * ``action`` = ``{rw, dept, measure, result, closed}``
  * ``level`` 必须是 ``预警`` / ``红灯`` / ``判异`` 三档之一
  * ``trace`` 存在的前提是 ``rootCause`` 存在（前端无 guard），两者必须同现同缺
  * ``conclusion`` 属答案泄漏字段，由 ``_leak_guard`` 统一置 ``null``

**两个池，一个视图**（``pool`` 参数）：

    mes      历史剧本 ALM-S1..S5 + 事件 ALM-B001..B030（推导自
             poc_ground_truth / mes_spc_event，只读）—— **默认视图**
    inspect  运行期实例 jac_agent.jac_alarm_event（巡检产出，可确认/静默/派单/闭环）
    all      两池合并（显式传才走这个口径）

合并时同一 ``alarm_id`` 只出一条：时间/根因/追溯取剧本那份，处置状态取实例那份。
确认/派单对 ``mes`` 池的单号会自动 ``adopt_alarm`` 收养成实例再写 —— 只读推导行
本来没有可写的行，不收养就只能往空气里写。
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from routes.api_v1._leak_guard import answer_allowed, redact, redact_rows
from routes.api_v1.envelope import (
    Timer,
    drop_cache,
    new_trace_id,
    ok,
    ok_page,
)
from services import alarm as alarm_service
from services import inspect as inspect_service

router = APIRouter(prefix="/alarm", tags=["v1 · alarm"])


def _ensure_instance(alarm_id: str, operator: str | None) -> str:
    """确保报警在 ``jac_alarm_event`` 里有实例行，返回 ``alarm_id``。

    巡检产出的实例本来就在表里；``ALM-S*`` / ``ALM-B*`` 这类历史报警不在，
    就先从报警中心那份推导数据收养一份 —— 否则确认/派单无处可写。
    ``alarm_service.detail`` 对未知单号抛 404，所以“随便编个 id”不会凭空建行。
    """
    key = str(alarm_id or "").strip()
    if inspect_service.get_alarm(key) is None:
        inspect_service.adopt_alarm(
            alarm_service.detail(key), operator=operator or "质量工程师",
        )
    return key


# ── 静态路径（必须在 /{alarm_id} 之前）─────────────────────────
@router.get("/list", summary="报警列表（内嵌 rootCause / trace / action 三段）")
def alarm_list(
    request: Request,
    level: str | None = Query(None, description="预警 / 红灯 / 判异，可逗号分隔"),
    status: str | None = Query(None, description="待处理 / 已确认 / 已闭环"),
    point: str | None = Query(None, description="点位过滤，可逗号分隔"),
    source: str | None = Query(None, description="SPC判异 / 缺陷 / 预测维护"),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    keyword: str | None = Query(None, description="标题/点位/责任人模糊匹配"),
    pool: str = Query(
        "mes",
        description="mes = 剧本+事件池（默认） / inspect = 巡检实例池 / all = 两池合并",
    ),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    with Timer() as t:
        items, total = alarm_service.listing(
            level=level,
            status=status,
            point=point,
            source=source,
            start=start,
            end=end,
            days=days,
            keyword=keyword,
            pool=pool,
            page=page,
            page_size=page_size,
        )
    rows = redact_rows(items, allow=answer_allowed(request))
    return ok_page(
        rows,
        page=page,
        page_size=page_size,
        total=total,
        query_ms=t.ms,
        trace_id=new_trace_id(),
    )


@router.get("/stats", summary="报警统计（按等级/点位/来源/日趋势聚合）")
def alarm_stats(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    group_by: str = Query("level", description="level / point / source / day"),
    pool: str = Query("mes", description="mes / inspect / all，口径同 /list"),
):
    with Timer() as t:
        data = alarm_service.stats(
            days=days, start=start, end=end, group_by=group_by, pool=pool
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{alarm_id}", summary="报警详情（单条，结构同列表元素）")
def alarm_detail(
    alarm_id: str,
    request: Request,
    include_answer: int = Query(0, ge=0, le=1, description="1 且 X-Role=admin 时放行 conclusion"),
):
    with Timer() as t:
        row = alarm_service.detail(alarm_id)
    return ok(redact(row, allow=answer_allowed(request)), query_ms=t.ms, trace_id=new_trace_id())


@router.post("/{alarm_id}/ack", summary="确认/静默报警（写 jac_alarm_event）")
def alarm_ack(
    alarm_id: str,
    operator: str | None = Query(None, description="确认人"),
    note: str | None = Query(None, description="确认说明"),
    mute_hours: int = Query(0, ge=0, le=720, description="静默小时数，0 = 不静默"),
):
    """确认（``mute_hours=0``）或静默（``mute_hours>0``）。

    历史报警（``ALM-S*`` / ``ALM-B*``）先 ``adopt_alarm`` 收养成实例再写，
    否则对只读推导行确认等于写空气。
    """
    with Timer() as t:
        target = _ensure_instance(alarm_id, operator)
        if mute_hours and mute_hours > 0:
            data = inspect_service.mute_alarm(
                target, operator=operator or "质量工程师",
                minutes=int(mute_hours) * 60, note=note or "",
            )
        else:
            data = inspect_service.ack_alarm(
                target, operator=operator or "质量工程师", note=note or "",
            )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/{alarm_id}/dispatch", summary="报警派单（联动生成整改工单，写 jac_rectify_ticket）")
def alarm_dispatch(
    alarm_id: str,
    resp_dept: str | None = Query(None, description="责任部门，缺省按四维根因推断"),
    resp_person: str | None = Query(None),
    measure: str | None = Query(None, description="初始整改措施"),
    plan_finish: str | None = Query(None, description="计划完成时间 YYYY-MM-DD"),
    operator: str | None = Query(None),
):
    """派单：生成 ``jac_rectify_ticket``（同号重复派单不建第二张），并把报警置已派单。"""
    with Timer() as t:
        target = _ensure_instance(alarm_id, operator)
        data = inspect_service.dispatch_alarm(
            target,
            operator=operator or "质量工程师",
            dept=resp_dept or "质量部",
            person=resp_person or "",
            measure=measure or "",
            plan_finish=plan_finish,
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
