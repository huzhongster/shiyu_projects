# -*- coding: utf-8 -*-
"""
admin/ — 管理后台
=================
提供数据源管理、租户管理、监控等管理 API。
"""

from .datasource_routes import router as datasource_router

__all__ = ["datasource_router"]
