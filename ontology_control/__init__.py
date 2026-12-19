# -*- coding: utf-8 -*-
"""
本体知识层管理包
================
- ontology_models: 五张表结构与 init_ontology_tables() 幂等初始化
- ontology_repo:   实体/规则/关系/文档/任务 数据访问层（参数化 SQL + 白名单）
- ontology_service: 文档解析(.xls/.xlsx) / LLM 建模建议 / 确认入库 / 快照重建 / 溯源查询
"""

from ontology_control.ontology_models import init_ontology_tables  # noqa: F401

__all__ = ["init_ontology_tables"]
