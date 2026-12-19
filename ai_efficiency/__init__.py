# -*- coding: utf-8 -*-
"""AI 人效价值分析模块（数据域：人效）。

对外暴露：
  - ai_efficiency.models : 表结构与幂等初始化
  - ai_efficiency.repo   : 数据访问层（唯一接触 DB 的模块）

计算核心在 core/ai_efficiency.py；HTTP 接口在 routes/ai_efficiency_routes.py。
"""

from ai_efficiency.models import (
    ALL_TABLES,
    init_ai_efficiency_tables,
)

__all__ = ["ALL_TABLES", "init_ai_efficiency_tables"]
