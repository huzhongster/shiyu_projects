# -*- coding: utf-8 -*-
"""``/api/v1/downtime`` —— 停机智能分析与改善建议。

六个接口，共用 :mod:`services.downtime_insight_service` 与
:mod:`services.advice_engine` 的同一份取数与口径：

``GET /api/v1/downtime/board``
    一屏聚合：KPI（含累计/并集双口径）、计划/非计划分类、时长分桶、
    Pareto（按码/大类/工位/时段/性质/严重度）、工位表、重复故障、趋势、门禁。

``GET /api/v1/downtime/events``
    报警明细分页（可按 `kind` / `severity` / `group` / `code` 过滤）。

``GET /api/v1/downtime/advice``
    改善建议清单（8 条规则现算 + 账本状态合并）。

``GET /api/v1/downtime/advice/history``
    建议的流转历史（谁在什么时候把它从「待处理」推到「已完成」）。

``POST /api/v1/downtime/advice/{advice_id}/status``
``POST /api/v1/downtime/advice/{advice_id}/review``
    改建议状态 / 写评审结论。非法状态跳转返回 ``40001`` 并给出允许的下一状态。

**两个必须同时给的数**：``unplannedSeconds`` 是逐条事件累加（Pareto 需要逐条
归因），``mergedUnplannedSeconds`` 是区间并集（与 OEE 页对齐）。同一工位同时段
的并行报警会让前者比后者大约 25%，两个都给、页面都标，避免用户看到两页不一致。

**计划/非计划是声明口径**：库里没有这个字段，分类写在
``conf/downtime_classification.json``，响应里带 ``caliber.classification.disclaimer``，
页面必须原样展示。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Path, Query

from services import advice_engine
from services import downtime_insight_service as downtime

from ._params import pick_span
from .envelope import ok, ok_page

router = APIRouter(prefix="/downtime", tags=["downtime"])

_ANCHOR_DESC = (
    "时间锚点：`auto` = 取业务数据最新时刻（演示数据冻结时的正确选择）；"
    "`now` = 用数据库当前时间。"
)
_WINDOW_DESC = "相对锚点的回溯窗口，如 `-7d` / `-4w` / `-30d`；留空默认 30 天。"
_START_DESC = "起始时间，如 `2026-11-01` 或 `2026-11-01 08:00`。"
_STOP_DESC = "结束时间；留空表示到锚点为止。"
_STATION_DESC = "只看某个工位，如 `C0700A`；留空表示全线。"
_PARTS_DESC = (
    "只返回指定段落，逗号分隔："
    "`kpis,classification,buckets,pareto,stations,repeat,trend,events,gates`；默认全给。"
)


@router.get("/board", summary="停机智能分析看板（KPI/Pareto/工位/重复故障一次拿全）")
def board(
    start: str = Query("", description=_START_DESC),
    stop: str = Query("", description=_STOP_DESC),
    window: str = Query("", description=_WINDOW_DESC),
    station: str = Query("", description=_STATION_DESC),
    anchor: str = Query("auto", description=_ANCHOR_DESC),
    parts: str = Query("all", description=_PARTS_DESC),
    bust: bool = Query(False, description="为 true 时绕过 30s 缓存"),
) -> dict[str, Any]:
    payload = downtime.board(
        start=pick_span(start, window),
        stop=stop,
        station=station,
        anchor_mode=anchor,
        parts=parts,
        bust=bust,
    )
    return ok(
        payload,
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        scope=payload.get("scope", {}),
        cache_seconds=0 if bust else downtime.CACHE_SECONDS,
    )


@router.get("/events", summary="报警明细（分页，可按性质/严重度/大类/码过滤）")
def events(
    start: str = Query("", description=_START_DESC),
    stop: str = Query("", description=_STOP_DESC),
    window: str = Query("", description=_WINDOW_DESC),
    station: str = Query("", description=_STATION_DESC),
    group: str = Query("", description="报警大类：MAN / MAC / MAT / MET / ENV / MEA / PWR"),
    code: str = Query("", description="报警码，如 `MAC_CV_FAULT`"),
    kind: str = Query("", description="性质：`planned` 计划 / `unplanned` 非计划 / 留空全部"),
    severity: str = Query(
        "", description="严重度：`critical` / `high` / `mid` / `low` / `unknown`"
    ),
    anchor: str = Query("auto", description=_ANCHOR_DESC),
    page: int = Query(1, ge=1, description="页码，从 1 开始"),
    size: int = Query(50, ge=1, le=500, description="每页条数"),
) -> dict[str, Any]:
    payload = downtime.events(
        start=pick_span(start, window),
        stop=stop,
        station=station,
        group=group,
        code=code,
        kind=kind,
        severity=severity,
        page=page,
        size=size,
        anchor_mode=anchor,
    )
    return ok_page(
        payload.get("items") or [],
        total=payload.get("total"),
        page=payload.get("page"),
        size=payload.get("size"),
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        # 明细页复用 board 取数，降级信息必须一起透传，否则抽屉里的「部分失败」
        # 会被读成「这段时间真的只有这么多报警」。与 /plan/orders 保持同样的字段。
        degraded=payload.get("degraded") or [],
    )


@router.get("/advice", summary="改善建议（8 条规则现算 + 账本状态）")
def advice(
    start: str = Query("", description=_START_DESC),
    stop: str = Query("", description=_STOP_DESC),
    window: str = Query("", description=_WINDOW_DESC),
    station: str = Query("", description=_STATION_DESC),
    anchor: str = Query("auto", description=_ANCHOR_DESC),
    bust: bool = Query(False, description="为 true 时绕过 20s 缓存"),
) -> dict[str, Any]:
    payload = advice_engine.generate(
        start=pick_span(start, window),
        stop=stop,
        station=station,
        anchor_mode=anchor,
        bust=bust,
    )
    return ok(
        payload,
        anchor=payload.get("anchor", {}),
        window=payload.get("window", {}),
        scope=payload.get("scope", {}),
        cache_seconds=0 if bust else advice_engine.CACHE_SECONDS,
    )


@router.get("/advice/history", summary="建议流转历史（谁在什么时候改了什么）")
def advice_history(
    advice_id: str = Query("", description="只看某条建议；留空返回全部"),
    limit: int = Query(200, ge=1, le=5000, description="最多返回多少条"),
) -> dict[str, Any]:
    payload = advice_engine.history(advice_id=advice_id, limit=limit)
    return ok_page(
        payload.get("items") or [],
        total=payload.get("total"),
        page=1,
        size=len(payload.get("items") or []),
    )


@router.post("/advice/{advice_id}/status", summary="改建议状态（落盘 + 留痕）")
def advice_status(
    advice_id: str = Path(description="建议 id，来自 `GET /downtime/advice` 的 `items[].id`"),
    status: str = Body(..., embed=True, description="目标状态，见 `improvement_store.STATUSES`"),
    note: str = Body("", embed=True, description="结论 / 备注"),
    owner: str = Body("", embed=True, description="责任人"),
    actor: str = Body("", embed=True, description="操作人（写进历史）"),
    title: str = Body("", embed=True, description="建议标题（账本里存一份，便于离线查看）"),
) -> dict[str, Any]:
    result = advice_engine.update(
        advice_id, status=status, note=note, owner=owner, actor=actor, title=title
    )
    return ok(result)


@router.post("/advice/{advice_id}/review", summary="评审建议（状态 + 结论 + 责任人一次提交）")
def advice_review(
    advice_id: str = Path(description="建议 id"),
    status: str = Body(..., embed=True, description="目标状态"),
    note: str = Body("", embed=True, description="评审结论"),
    owner: str = Body("", embed=True, description="指定责任人"),
    actor: str = Body("", embed=True, description="操作人"),
    title: str = Body("", embed=True, description="建议标题"),
) -> dict[str, Any]:
    result = advice_engine.update(
        advice_id, status=status, note=note, owner=owner, actor=actor, title=title
    )
    return ok(result)
