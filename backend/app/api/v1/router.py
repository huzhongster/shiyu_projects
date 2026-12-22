"""v1 路由聚合。"""
from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import alerts, auth, gates, launch, misc, project, tasks

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(project.router)
api_router.include_router(tasks.router)
api_router.include_router(gates.router)
api_router.include_router(launch.router)
api_router.include_router(alerts.router)
api_router.include_router(misc.router)

__all__ = ["api_router"]
