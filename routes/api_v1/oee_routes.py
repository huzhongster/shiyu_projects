# -*- coding: utf-8 -*-
"""routes.api_v1.oee_routes —— 设备综合效率**就绪度**评估（不含 OEE 结论）。

## 为什么端点叫 ``readiness`` 而不是 ``oee``

演示数据**不足以算真 OEE**：缺计划停机、缺节拍标准工时、缺换型记录。
``skills/jac-oee-readiness`` 因此只输出三个**代理指标** + 缺口清单：

  * ``plan_vs_actual``      —— 计划产量 vs 实际下线（工单维度）
  * ``availability_proxy``  —— 用在线时长代理可用率
  * ``quality_proxy``       —— FTT/DPHU 代理质量率

并内置硬断言 ``OEE_FORBIDDEN = ("oee","oee_value","oee_pct","oee_percent","oee_total")``
—— **任何响应都不得出现这五个字段名**（避免对外承诺一个算不出来的指标）。
返回体里若出现，``/release/regression`` 会直接判失败。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import nyi

router = APIRouter(prefix="/oee", tags=["v1 · oee"])


@router.get("/readiness", summary="OEE 就绪度（三代理指标 + 缺口清单 + 就绪判定）")
def oee_readiness(
    start: str | None = Query(None, description="起始日期 YYYY-MM-DD"),
    end: str | None = Query(None, description="结束日期 YYYY-MM-DD"),
    days: int = Query(30, ge=1, le=365),
    line: str | None = Query(None, description="产线过滤"),
    refresh: int = Query(0, ge=0, le=1),
):
    return nyi("GET /api/v1/oee/readiness", phase="C")


@router.get("/plan-vs-actual", summary="计划 vs 实际产量（工单/班次/产线维度，含达成率）")
def oee_plan_vs_actual(
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
    group_by: str = Query("day", description="day / line / shift / order"),
):
    return nyi("GET /api/v1/oee/plan-vs-actual", phase="C")


@router.get("/availability", summary="可用率代理（在线时长/理论时长，按设备与产线）")
def oee_availability(
    equipment: str | None = Query(None, description="设备编码，缺省全部 26 台"),
    line: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    days: int = Query(30, ge=1, le=365),
):
    return nyi("GET /api/v1/oee/availability", phase="C")


@router.get("/gaps", summary="数据缺口清单（算 OEE 还缺哪些字段/表，附补齐建议）")
def oee_gaps(
    target: str = Query("full", description="full / availability / performance / quality"),
):
    return nyi("GET /api/v1/oee/gaps", phase="C")
