# -*- coding: utf-8 -*-
"""API-001：分页、过滤与错误包络；NYI-001：未交付能力单列。"""
from __future__ import annotations

import math
from typing import Any

from ..context import CaseContext
from ..models import NOT_DELIVERED, SKIP, CaseSpec, Outcome
from .common import as_int, envelope_ok, error_shape


def _rows(resp: Any) -> list[dict[str, Any]]:
    return [x for x in (resp.data if isinstance(resp.data, list) else []) if isinstance(x, dict)]


def _row_id(row: dict[str, Any]) -> str:
    return str(row.get("alarmId") or row.get("id") or row.get("alarm_id") or "")


def run(ctx: CaseContext) -> Outcome:
    _, token = ctx.any_token()
    first = ctx.http.request(
        "GET", "/api/v1/alarm/list", query={"page": 1, "page_size": 5}, token=token
    )
    if not envelope_ok(ctx, first, "报警分页接口"):
        return ctx.outcome
    meta = (first.envelope or {}).get("meta") or {}
    data = _rows(first)
    total = as_int(meta.get("total"))
    page = as_int(meta.get("page"))
    size = as_int(meta.get("page_size"))
    pages = as_int(meta.get("pages"))
    ctx.check(
        "分页元信息自洽",
        page == 1 and size == 5 and total is not None and total >= len(data)
        and pages == (math.ceil(total / size) if total and size else 0),
        expected=f"page=1, page_size=5, pages=ceil(total/5)",
        actual=f"page={page}, page_size={size}, total={total}, pages={pages}, rows={len(data)}",
        severity=2,
    )
    ids = [_row_id(r) for r in data if _row_id(r)]
    ctx.check(
        "单页内记录不重复",
        len(ids) == len(set(ids)),
        expected="本页 ID 无重复",
        actual=f"{len(ids)} 条，唯一 {len(set(ids))} 条",
        severity=3,
    )
    if total is not None and total > 5:
        second = ctx.http.request(
            "GET", "/api/v1/alarm/list", query={"page": 2, "page_size": 5}, token=token
        )
        if envelope_ok(ctx, second, "报警分页第二页"):
            meta2 = (second.envelope or {}).get("meta") or {}
            total2 = as_int(meta2.get("total"))
            ids2 = [_row_id(r) for r in _rows(second) if _row_id(r)]
            if total2 != total:
                ctx.info("跨页唯一性", f"并发写入导致 total 从 {total} 变为 {total2}，未判定")
            else:
                overlap = set(ids) & set(ids2)
                ctx.check(
                    "跨页记录不重复",
                    not overlap,
                    expected="第 1、2 页 ID 无交集",
                    actual=f"交集 {len(overlap)} 条",
                    severity=3,
                )
                ctx.check(
                    "第二页仍返回数据",
                    bool(ids2),
                    expected="非空",
                    actual=f"{len(ids2)} 条",
                    severity=3,
                )
    else:
        ctx.info("跨页唯一性", "总数不超过一页，未执行第二页检查")

    bad = ctx.http.request(
        "GET", "/api/v1/alarm/list", query={"page": 1, "page_size": 0}, token=token
    )
    error_shape(ctx, bad, "page_size=0 参数校验", http=400, code=40001, severity=3)

    ctx.outcome.evidence["pagination"] = {
        "total": total, "pages": pages, "firstPageRows": len(data), "pageSize": size,
    }
    return ctx.outcome


def run_nyi(ctx: CaseContext) -> Outcome:
    _, token = ctx.any_token()
    resp = ctx.http.request("GET", "/api/v1/spc/limits", token=token)
    if resp.status == 501 and resp.code == 50101:
        ctx.not_delivered(
            "已知未交付接口",
            "HTTP 501 / code 50101",
            detail="该能力未交付，不计为通过",
        )
        ctx.outcome.verdict_override = NOT_DELIVERED
        ctx.outcome.notes.append("控制限查询接口当前未交付；不计入功能通过率")
        return ctx.outcome
    if resp.status == 200 and resp.code == 0:
        ctx.info("已知未交付接口", "接口已返回成功，用例需要更新为正式功能用例")
        ctx.outcome.verdict_override = SKIP
        ctx.outcome.notes.append("接口已交付，NYI 用例不适用")
        return ctx.outcome
    ctx.check(
        "未交付接口响应形态",
        False,
        expected="HTTP 501 且 code=50101",
        actual=f"HTTP {resp.status}，code={resp.code}",
        severity=2,
    )
    return ctx.outcome


API_CASE = CaseSpec(
    id="API-001",
    name="分页、唯一性与参数校验",
    module="报警中心",
    l1="查询接口",
    l2="分页与错误语义",
    point="分页元信息、跨页唯一性、非法 page_size",
    test_content="核对分页计算、页面不重复，以及越界参数返回统一 40001",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=("/api/v1/alarm/list",),
    read_only=True,
    max_requests=10,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="查询接口分页元信息与参数校验符合统一包络",
    priority="中",
    run=run,
)

NYI_CASE = CaseSpec(
    id="NYI-001",
    name="控制限查询未交付状态核对",
    module="SPC 质量分析",
    l1="控制限",
    l2="能力面",
    point="已知返回 501 的接口不计为通过",
    test_content="确认未交付接口返回 501/50101，并在报告中单列",
    section="6.1.3",
    profiles=("readonly",),
    endpoints=("/api/v1/spc/limits",),
    read_only=True,
    max_requests=3,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="未交付能力必须单列，不得计为通过",
    priority="中",
    run=run_nyi,
)


_SMOKE_ENDPOINTS = (
    "/api/v1/overview/kpi",
    "/api/v1/alarm/list",
    "/api/v1/iqc/stats",
)


def run_smoke(ctx: CaseContext) -> Outcome:
    """API-002：核心只读接口统一包络与可用性冒烟检查。"""
    _, token = ctx.any_token()
    configured = ctx.config.section("cases").get("smoke_endpoints")
    if isinstance(configured, list) and configured:
        paths = tuple(str(x) for x in configured if str(x) in _SMOKE_ENDPOINTS)
        if len(paths) != len(configured):
            ctx.check(
                "只读冒烟端点白名单",
                False,
                expected="仅允许预审的核心只读接口",
                actual="、".join(str(x) for x in configured),
                severity=2,
            )
            return ctx.outcome
    else:
        paths = _SMOKE_ENDPOINTS[:3]
    if not paths:
        raise Blocked("cases.smoke_endpoints 为空")
    results: list[dict[str, Any]] = []
    for path in paths:
        query = {"page": 1, "page_size": 5} if path == "/api/v1/alarm/list" else None
        resp = ctx.http.request("GET", path, query=query, token=token)
        ok = envelope_ok(ctx, resp, f"核心只读接口 {path}", severity=2)
        if ok:
            ctx.check(
                f"{path} 响应数据非空",
                resp.data is not None,
                expected="data 字段存在",
                actual=type(resp.data).__name__,
                severity=3,
            )
        results.append({"path": path, "status": resp.status, "ok": bool(ok)})
    ctx.outcome.evidence["smoke"] = results
    return ctx.outcome


API_SMOKE_CASE = CaseSpec(
    id="API-002",
    name="核心只读接口冒烟与统一包络",
    module="核心接口",
    l1="只读接口",
    l2="统一响应包络",
    point="核心只读端点返回 HTTP 200/code=0/meta.trace_id 且 data 非空",
    test_content="按预审白名单逐一请求核心只读接口，核对统一包络、追踪号和非空数据",
    section="4.1、6.1",
    profiles=("readonly",),
    endpoints=_SMOKE_ENDPOINTS,
    read_only=True,
    max_requests=10,
    category="functional",
    t04_section="6.1",
    c02_item="2.1",
    standard_requirement="核心只读接口保持统一响应包络和可用性",
    priority="中",
    run=run_smoke,
)
