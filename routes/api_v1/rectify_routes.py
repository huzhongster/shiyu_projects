# -*- coding: utf-8 -*-
"""routes.api_v1.rectify_routes —— 协同整改闭环（docx 1.5.1）。

**双源读取**（关键设计）：

    mes_rectify_order（jac_poc_mes，只读，历史 8 条）
      UNION ALL
    jac_rectify_ticket（jac_paint_agent，读写，运行期新建）

新工单号取两表 ``MAX(rw_no)`` +1（``SELECT ... FOR UPDATE`` 防并发重号，
或 UK 冲突重试）。**绝不写 mes_rectify_order** —— 演示数据重灌会带走运行期数据。

**路由声明顺序**：``/list`` ``/stats`` 必须在 ``/{rw}`` 之前。

前端 ``Rectify.vue`` 硬约束：
  * ``status`` 精确比较 ``已闭环``（其余一律视为未闭环）
  * ``kb`` 精确比较 ``是``
  * ``actual`` / ``verify`` 为 NULL 时前端展示字面量 ``\\N``；后端返回 ``null``，
    由前端补丁兼容
  * AC-11 的 ``passed`` 必须**算出来**（闭环率 < 95% → ``false``），不得写死
"""
from __future__ import annotations

from fastapi import APIRouter, Body, Query, Request

from routes.api_v1.envelope import (
    Timer,
    drop_cache,
    new_trace_id,
    ok,
    ok_page,
)
from routes.api_v1._leak_guard import actor_of, role_of
from services import rectify as rectify_service

router = APIRouter(prefix="/rectify", tags=["v1 · rectify"])


def _auto_chain(data: dict, action: str = "") -> dict:
    """整改写操作成功后自动上链（失败不影响业务）。"""
    try:
        rw = (data or {}).get("rw") or (data or {}).get("rw_no")
        if rw:
            from services.evidence import auto_submit
            auto_submit("rectify", rw, summary=f"整改工单 {rw} {action}" if action else None)
    except Exception:  # noqa: BLE001
        pass
    return data


# ── 静态路径（必须在 /{rw} 之前）──────────────────────────────
@router.get("/list", summary="整改工单列表（mes_rectify_order + jac_rectify_ticket 合并）")
def rectify_list(
    request: Request,
    status: str | None = Query(None, description="待分派 / 进行中 / 待验证 / 已闭环 / 已挂起"),
    source: str | None = Query(None, description="SPC判异 / 缺陷 / 预测维护"),
    dept: str | None = Query(None, description="责任部门"),
    person: str | None = Query(None, description="责任人"),
    kb: str | None = Query(None, description="是否回流知识库：是/否"),
    start: str | None = Query(None, description="建单起始日 YYYY-MM-DD"),
    end: str | None = Query(None, description="建单结束日 YYYY-MM-DD"),
    keyword: str | None = Query(None, description="工单号/问题描述模糊匹配"),
    data_source: str | None = Query(None, description="数据来源：mes / platform / overlay"),
    supplier_code: str | None = Query(None, description="供应商编码"),
    owner_type: str | None = Query(None, description="责任方：内部/供应商"),
    d8_stage: str | None = Query(None, description="8D 阶段 D1-D8"),
    link_type: str | None = Query(None, description="关联类型：alarm/supplier_alert/spc 等"),
    overdue: int | None = Query(None, ge=0, le=1, description="1=只看超期，0=只看未超期"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    refresh: int = Query(0, ge=0, le=1),
):
    drop_cache(refresh)
    role = role_of(request)
    with Timer() as t:
        items, total = rectify_service.listing(
            status=status,
            source=source,
            dept=dept,
            person=person,
            kb=kb,
            start=start,
            end=end,
            keyword=keyword,
            data_source=data_source,
            supplier_code=supplier_code,
            owner_type=owner_type,
            d8_stage=d8_stage,
            link_type=link_type,
            overdue=None if overdue is None else bool(overdue),
            page=page,
            page_size=page_size,
            role=role,
        )
    return ok_page(
        items,
        page=page,
        page_size=page_size,
        total=total,
        query_ms=t.ms,
        trace_id=new_trace_id(),
        extra_meta={"truncated": rectify_service.truncated()},
    )


@router.get("/stats", summary="闭环统计（含 AC-11 达标判定，passed 由计算得出）")
def rectify_stats(
    request: Request,
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(90, ge=1, le=3650),
    source: str | None = Query(None),
    dept: str | None = Query(None),
    status: str | None = Query(None),
    kb: str | None = Query(None),
    data_source: str | None = Query(None),
):
    with Timer() as t:
        data = rectify_service.stats(
            days=days, start=start, end=end, source=source, dept=dept,
            status=status, kb=kb, data_source=data_source, role=role_of(request),
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 写操作 ───────────────────────────────────────────────────
@router.post("", summary="新建整改工单（写 jac_rectify_ticket，工单号自动续接）")
def rectify_create(
    request: Request,
    source: str = Body("缺陷", embed=True, description="SPC判异 / 缺陷 / 预测维护"),
    problem_desc: str = Body(..., embed=True, description="问题描述"),
    resp_dept: str | None = Body(None, embed=True, description="责任部门"),
    resp_person: str | None = Body(None, embed=True, description="责任人"),
    measure: str | None = Body(None, embed=True, description="初始整改措施"),
    plan_finish: str | None = Body(None, embed=True, description="计划完成日期 YYYY-MM-DD"),
    link_type: str | None = Body(None, embed=True, description="alarm / spc / trace / equipment"),
    link_ref: str | None = Body(None, embed=True, description="关联对象 ID"),
    thread_id: str | None = Body(None, embed=True, description="来源对话 thread_id"),
    supplier_code: str | None = Body(None, embed=True, description="责任供应商编码"),
    owner_type: str | None = Body(None, embed=True, description="责任方：内部/供应商"),
    d8_stage: str | None = Body(None, embed=True, description="8D 阶段 D1-D8"),
    d8_due: str | None = Body(None, embed=True, description="8D 计划完成日 YYYY-MM-DD"),
):
    with Timer() as t:
        data = rectify_service.create(
            source=source,
            problem_desc=problem_desc,
            resp_dept=resp_dept,
            resp_person=resp_person,
            measure=measure,
            plan_finish=plan_finish,
            link_type=link_type,
            link_ref=link_ref,
            thread_id=thread_id,
            operator=actor_of(request),
            supplier_code=supplier_code,
            owner_type=owner_type,
            d8_stage=d8_stage,
            d8_due=d8_due,
        )
    _auto_chain(data, "新建")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


# ── 动态路径 ─────────────────────────────────────────────────
@router.get("/{rw_no}", summary="整改工单详情（含时间线 events[]、存证与知识回流状态）")
def rectify_detail(rw_no: str, request: Request):
    with Timer() as t:
        data = rectify_service.detail(rw_no, role=role_of(request))
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.patch("/{rw_no}", summary="更新整改工单（分派/改期/改措施，写 jac_rectify_event）")
def rectify_update(
    rw_no: str,
    request: Request,
    resp_dept: str | None = Body(None, embed=True),
    resp_person: str | None = Body(None, embed=True),
    measure: str | None = Body(None, embed=True),
    plan_finish: str | None = Body(None, embed=True),
    status: str | None = Body(None, embed=True, description="待处理 / 进行中 / 已闭环"),
    note: str | None = Body(None, embed=True),
    supplier_code: str | None = Body(None, embed=True, description="责任供应商编码"),
    owner_type: str | None = Body(None, embed=True, description="责任方：内部/供应商"),
    d8_stage: str | None = Body(None, embed=True, description="8D 阶段 D1-D8"),
    d8_due: str | None = Body(None, embed=True, description="8D 计划完成日 YYYY-MM-DD"),
    version: int | None = Body(None, embed=True, description="乐观锁版本号"),
):
    with Timer() as t:
        data = rectify_service.update(
            rw_no,
            resp_dept=resp_dept,
            resp_person=resp_person,
            measure=measure,
            plan_finish=plan_finish,
            status=status,
            operator=actor_of(request),
            note=note,
            supplier_code=supplier_code,
            owner_type=owner_type,
            d8_stage=d8_stage,
            d8_due=d8_due,
            version=version,
        )
    _auto_chain(data, "更新")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/{rw_no}/feedback", summary="整改反馈（提交措施与完成情况 → 进行中）")
def rectify_feedback(
    rw_no: str,
    request: Request,
    measure: str = Body(..., embed=True, description="实际整改措施"),
    actual_finish: str | None = Body(None, embed=True, description="实际完成日期 YYYY-MM-DD"),
    note: str | None = Body(None, embed=True),
):
    with Timer() as t:
        data = rectify_service.feedback(
            rw_no, measure=measure, actual_finish=actual_finish,
            operator=actor_of(request), note=note,
        )
    _auto_chain(data, "反馈")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/{rw_no}/verify", summary="效果验证（前后对比 Cpk/NOK 率 → 通过/不通过）")
def rectify_verify(
    rw_no: str,
    request: Request,
    result: str = Body("通过", embed=True, description="通过 / 不通过"),
    metric: str | None = Body(None, embed=True, description="验证指标，如 MQ-03.cpk"),
    before: float | None = Body(None, embed=True),
    after: float | None = Body(None, embed=True),
    verify_result: str | None = Body(None, embed=True, description="验证结论文字"),
):
    with Timer() as t:
        data = rectify_service.verify(
            rw_no,
            result=result,
            metric=metric,
            before=before,
            after=after,
            verify_result=verify_result,
            operator=actor_of(request),
        )
    _auto_chain(data, "验证")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())


@router.post("/{rw_no}/close", summary="关闭工单（写 actual_finish + feedback_kb，回流画像与知识库）")
def rectify_close(
    rw_no: str,
    request: Request,
    actual_finish: str | None = Body(None, embed=True, description="实际完成日期 YYYY-MM-DD"),
    verify_result: str | None = Body(None, embed=True),
    feedback_kb: str = Body("是", embed=True, description="是否回流知识库：是/否"),
):
    with Timer() as t:
        data = rectify_service.close(
            rw_no,
            actual_finish=actual_finish,
            verify_result=verify_result,
            feedback_kb=feedback_kb,
            operator=actor_of(request),
        )
    _auto_chain(data, "关闭")
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
