# -*- coding: utf-8 -*-
"""routes.api_v1.overview_routes —— 总览 KPI（首页 7 张卡片）。

对应前端 ``src/views/Overview.vue``：``GET /api/v1/overview/kpi``。
数据全部来自 ``services.overview.kpi()``（MySQL ``mes_*`` + TDengine 实时汇总），
无任何写死的演示值。

前端硬约束（不要"优化"掉）：
  * ``okRate`` 是 0–100 的百分数（不是 0–1 小数）
  * ``spc.levels`` 的键是中文：``红灯`` / ``判异`` / ``预警``
  * ``cpkLow`` 无数据时必须是 ``{}``，不能是 ``null``（前端直接展开对象）
  * ``dailyTrend`` 必须按日期升序、非空（前端 ``x.date.slice(5)``）
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import Timer, drop_cache, new_trace_id, ok
from services import overview as overview_service

router = APIRouter(prefix="/overview", tags=["v1 · overview"])


@router.get("/kpi", summary="总览 KPI（车身数/涂装记录/合格率/缺陷/SPC/整改/健康度/Cpk）")
def overview_kpi(
    days: int = Query(0, ge=0, le=365, description="回溯天数，0 表示用默认窗口（21 天）"),
    start: str | None = Query(None, description="起始日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    line: str | None = Query(None, description="产线过滤，如 涂装-面漆线"),
    process: str | None = Query(None, description="工序过滤：前处理/电泳/中涂/面漆/..."),
    refresh: int = Query(0, ge=0, le=1, description="1 = 绕过 TTL 缓存重算"),
):
    drop_cache(refresh)
    with Timer() as t:
        data = overview_service.kpi(
            days=days, start=start, end=end, line=line, process=process
        )
    return ok(data, query_ms=t.ms, trace_id=new_trace_id())
