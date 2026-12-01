# -*- coding: utf-8 -*-
"""routes.api_v1.release_routes —— POC 验收资产（TC / AC / GT / 回归）。

真相一律以技能脚本为准，本模块只做**只读透出**，不重算：
  * ``/acceptance`` → ``run_skill("jac-release-eval", ["acceptance"])``
  * ``/gt``         → ``run_skill("jac-release-eval", ["gt"])``
  * ``/cases``      → ``run_skill("jac-release-eval", ["cases"])``
  * ``/regression`` → ``run_skill("jac-release-eval", ["regression"])``

**重要事实（不要"修"掉）**：``AC-11`` 的演示数据是 **7/8 闭环 = 87.5%**，
而目标 95%，``poc_acceptance_metric`` 却标了「达标」—— 数据自相矛盾。
``jac-release-eval`` 已按「预期 fail」断言，``/acceptance`` 必须如实返回
``AC-11: passed=false``，不许为了好看改成 true。
"""
from __future__ import annotations

from fastapi import APIRouter, Query

from routes.api_v1.envelope import nyi

router = APIRouter(prefix="/release", tags=["v1 · release"])


@router.get("/acceptance", summary="验收指标 AC-01~12（含实测值/目标值/达标判定）")
def release_acceptance(
    only_failed: int = Query(0, ge=0, le=1, description="1 = 只返回未达标项"),
):
    return nyi("GET /api/v1/release/acceptance", phase="C")


@router.get("/gt", summary="真值用例 GT-01~05（根因/四维/责任供应商/置信度）")
def release_gt(
    dim: str | None = Query(None, description="四维过滤：工况层/运维层/参数层/硬件层"),
    include_answer: int = Query(0, ge=0, le=1, description="1 且 X-Role=admin 时返回 truth_cause"),
):
    return nyi("GET /api/v1/release/gt", phase="C")


@router.get("/cases", summary="测试用例 TC-01~15（字段/优先级/期望/实测证据）")
def release_cases(
    priority: str | None = Query(None, description="P0 / P1 / P2"),
    domain: str | None = Query(None, description="数据接入 / 追溯 / 根因 / 供应商 / 维护 / 整改"),
):
    return nyi("GET /api/v1/release/cases", phase="C")


@router.get("/regression", summary="回归自检（16 技能 + 7 子 Agent + 共享库自测汇总）")
def release_regression(
    include_output: int = Query(0, ge=0, le=1, description="1 = 附带各技能原始输出（体积大）"),
    timeout: int = Query(180, ge=30, le=600, description="单个技能脚本超时秒数"),
):
    return nyi("GET /api/v1/release/regression", phase="C")
