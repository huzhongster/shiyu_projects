# -*- coding: utf-8 -*-
"""``/api/v1`` 全部确定性接口（不经 LLM，可离线单元测试）。"""
from __future__ import annotations

from fastapi import APIRouter

from . import (
    analysis,
    catalog,
    conversations,
    dashboard,
    data,
    downtime,
    exports,
    inspect,
    live,
    plan,
    portal,
    quality,
    skills,
    tools,
    usage,
)

API_V1_PREFIX = "/api/v1"

router = APIRouter(prefix=API_V1_PREFIX)
router.include_router(catalog.router)
router.include_router(catalog.catalog_router)
router.include_router(tools.router)
router.include_router(data.router)
router.include_router(exports.router)
router.include_router(conversations.router)
router.include_router(portal.router)
router.include_router(quality.router)
router.include_router(usage.router)
router.include_router(usage.efficiency_router)
router.include_router(skills.router)
router.include_router(analysis.router)
router.include_router(dashboard.router)
router.include_router(live.router)
router.include_router(plan.router)
router.include_router(downtime.router)
router.include_router(inspect.router)

__all__ = ["router", "API_V1_PREFIX"]
