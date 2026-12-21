# -*- coding: utf-8 -*-
"""dao —— 归档库（``jac_paint_agent``）数据访问层。

分层约定：

    routes/api_v1/*_routes.py     只做参数解析 + 调 service + 出包
    services/*_service.py         业务编排（跨表 / 跨库 / 调技能脚本）
    dao/*.py                      单表 CRUD + 幂等 upsert（本层）
    skills/_shared/jac_*.py       MES / TDengine / Neo4j 只读取数与统计口径

**DAO 不写 SQL 之外的业务判断**：状态机、权限、口径校验都在 service 层，
这样 DAO 可以被 service 与后台任务（建表自检、数据回填）复用。

当前已落地：

    dao.base    连接 / 事务 / 白名单写守卫 / 分页 / upsert（Phase A）

后续按 ``db_schema/sql/*.sql`` 一一对应补齐：``archive_dao`` / ``usage_dao`` /
``quality_dao`` / ``ticket_dao`` / ``ops_dao`` / ``kb_dao``。
"""
from __future__ import annotations

from dao import base  # noqa: F401  （`from dao import base` 与 `import dao.base` 都可用）

__all__ = ["base"]
