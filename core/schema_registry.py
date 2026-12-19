# -*- coding: utf-8 -*-
"""
Schema 注册中心
================
从 dict/ 目录加载表结构元数据，支持：
  - 从 JSON 元数据文件解析 TableSchema
  - 按租户/数据库名组织 Schema
  - 提供"自动发现 + 元数据标注"的统一入口
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.connector_base import ColumnInfo, TableSchema

logger = logging.getLogger("deepagent_plc.schema_registry")

# ── dict/ 目录路径 ──
_DICT_DIR = Path(__file__).resolve().parent.parent / "dict"


class SchemaRegistry:
    """
    Schema 注册中心。

    职责：
    1. 从 dict/*.json 文件加载预定义的表结构元数据
    2. 从数据库连接器自动发现表结构（discover_schema）
    3. 为每个租户维护其可见的表结构集合
    4. 提供统一的结构化 Schema 查询接口
    """

    def __init__(self, dict_dir: Path | None = None) -> None:
        self._dict_dir = dict_dir or _DICT_DIR
        # 租户 → 表名 → TableSchema 的映射
        self._tenant_schemas: dict[str, dict[str, TableSchema]] = {}
        # 数据库名 → 表名 → TableSchema（全局，无租户隔离时使用）
        self._global_schemas: dict[str, dict[str, TableSchema]] = {}

    # ── 加载 ──

    def load_from_dict_files(self, tenant_id: str = "default") -> list[TableSchema]:
        """
        从 dict/ 目录的 JSON 文件中加载所有已注册的表结构。

        Args:
            tenant_id: 将这些 schema 关联到的租户

        Returns:
            加载到的 TableSchema 列表
        """
        schemas: list[TableSchema] = []
        if not self._dict_dir.exists():
            logger.warning("dict 目录不存在: %s", self._dict_dir)
            return schemas

        for json_file in sorted(self._dict_dir.glob("*.json")):
            try:
                new_schemas = self._parse_metadata_file(json_file)
                schemas.extend(new_schemas)
            except Exception as e:
                logger.warning("解析元数据文件失败: %s error=%s", json_file.name, e)

        # 注册到租户
        if tenant_id not in self._tenant_schemas:
            self._tenant_schemas[tenant_id] = {}
        for s in schemas:
            self._tenant_schemas[tenant_id][s.table_name] = s
            # 同时注册到全局
            db_name = "testdb"  # 默认数据库（可从元数据中提取）
            if db_name not in self._global_schemas:
                self._global_schemas[db_name] = {}
            self._global_schemas[db_name][s.table_name] = s

        logger.info("从 dict 目录加载了 %d 个表结构 | tenant=%s files=%d",
                    len(schemas), tenant_id,
                    len(list(self._dict_dir.glob("*.json"))))
        return schemas

    def merge_discovered_schemas(
        self,
        tenant_id: str,
        discovered: list[TableSchema],
        db_name: str = "default",
    ) -> list[TableSchema]:
        """
        合并自动发现的 Schema（来自连接器的 discover_schema()）。

        对于已存在的表（从 dict 加载），保留人工标注的业务含义；
        对于新发现的表，使用自动发现的字段信息。

        Args:
            tenant_id: 租户 ID
            discovered: 连接器自动发现的表结构
            db_name: 数据库名称
        """
        if tenant_id not in self._tenant_schemas:
            self._tenant_schemas[tenant_id] = {}

        existing = self._tenant_schemas[tenant_id]
        new_tables: list[TableSchema] = []

        for schema in discovered:
            if schema.table_name in existing:
                # 保留已有的人工标注，但更新字段列表和行数
                old = existing[schema.table_name]
                old.columns = schema.columns
                old.row_count_estimate = schema.row_count_estimate
                old.sample_data = schema.sample_data or old.sample_data
            else:
                existing[schema.table_name] = schema
                new_tables.append(schema)

        if new_tables:
            logger.info("合并发现 %d 个新表 | tenant=%s tables=%s",
                        len(new_tables), tenant_id,
                        [t.table_name for t in new_tables])

        return new_tables

    # ── 查询 ──

    def get_tenant_schemas(self, tenant_id: str = "default") -> list[TableSchema]:
        """获取指定租户的所有表结构。"""
        tenant_schemas = self._tenant_schemas.get(tenant_id, {})
        return list(tenant_schemas.values())

    def get_table_schema(
        self,
        table_name: str,
        tenant_id: str = "default",
    ) -> TableSchema | None:
        """获取指定表的 Schema。"""
        tenant_schemas = self._tenant_schemas.get(tenant_id, {})
        return tenant_schemas.get(table_name)

    def get_tables_for_prompt(
        self,
        tenant_id: str = "default",
        table_names: list[str] | None = None,
    ) -> list[TableSchema]:
        """
        获取用于 Prompt 生成的表结构（过滤敏感表）。

        Args:
            tenant_id: 租户 ID
            table_names: 白名单（None=返回全部）
        """
        all_schemas = self.get_tenant_schemas(tenant_id)
        if table_names:
            return [s for s in all_schemas if s.table_name in table_names]
        return all_schemas

    def list_tenant_tables(self, tenant_id: str = "default") -> list[str]:
        """列出租户的所有表名。"""
        return list(self._tenant_schemas.get(tenant_id, {}).keys())

    def annotate_table(
        self,
        tenant_id: str,
        table_name: str,
        business_description: str = "",
        column_meanings: dict[str, str] | None = None,
    ) -> bool:
        """
        人工标注表的业务含义。

        Args:
            tenant_id: 租户 ID
            table_name: 表名
            business_description: 表的业务含义
            column_meanings: {列名: 业务含义} 映射

        Returns:
            True 成功，False 表不存在
        """
        schema = self.get_table_schema(table_name, tenant_id)
        if not schema:
            return False

        if business_description:
            schema.business_description = business_description

        if column_meanings:
            for col in schema.columns:
                if col.column_name in column_meanings:
                    col.business_meaning = column_meanings[col.column_name]

        return True

    # ── 内部 ──

    def _parse_metadata_file(self, filepath: Path) -> list[TableSchema]:
        """解析单个 JSON 元数据文件。"""
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)

        schemas: list[TableSchema] = []

        # 格式1: OEE 表元数据 {_meta, fields, sample_data}
        if "_meta" in data and "fields" in data:
            meta = data["_meta"]
            schema = self._parse_oee_style(data, meta)
            schemas.append(schema)

        # 格式2: 生产表元数据 {database_name, tables: [{table_name, columns, ...}]}
        elif "tables" in data:
            for table_info in data.get("tables", []):
                schema = self._parse_production_style(table_info)
                schemas.append(schema)

        return schemas

    def _parse_oee_style(self, data: dict, meta: dict) -> TableSchema:
        """解析 OEE 风格的元数据。"""
        columns: list[ColumnInfo] = []
        for f in data.get("fields", []):
            columns.append(ColumnInfo(
                column_name=f.get("name", ""),
                data_type=f.get("type", ""),
                nullable=f.get("nullable", True),
                is_primary_key=(f.get("key") == "PRI"),
                business_meaning=f.get("comment", ""),
            ))

        samples: list[dict] = []
        for row in data.get("sample_data", [])[:3]:
            if isinstance(row, dict):
                samples.append(row)

        return TableSchema(
            table_name=meta.get("table_name", ""),
            columns=columns,
            sample_data=samples,
            business_description=meta.get("table_comment", ""),
            row_count_estimate=data.get("_meta", {}).get("row_count_approx", 0),
        )

    def _parse_production_style(self, table_info: dict) -> TableSchema:
        """解析生产表风格的元数据。"""
        columns: list[ColumnInfo] = []
        for col_info in table_info.get("columns", []):
            columns.append(ColumnInfo(
                column_name=col_info.get("name", ""),
                data_type=col_info.get("type", ""),
                nullable=col_info.get("nullable", True),
                is_primary_key=(col_info.get("key") == "PRI"),
                business_meaning=col_info.get("comment", ""),
            ))

        # 样例数据
        samples: list[dict] = []
        for row in table_info.get("sample_data", [])[:3]:
            if isinstance(row, dict):
                samples.append(row)

        # 枚举值映射（从 event_type_categories 等提取）
        enum_map: dict[str, list[str]] = {}
        categories = table_info.get("event_type_categories", {})
        for col_name, cat_map in categories.items():
            if isinstance(cat_map, dict):
                enum_map[col_name] = list(cat_map.keys())

        # 给列附加枚举值
        for col in columns:
            if col.column_name in enum_map:
                col.enum_values = enum_map[col.column_name]

        return TableSchema(
            table_name=table_info.get("table_name", ""),
            columns=columns,
            sample_data=samples,
            business_description=table_info.get("table_comment", ""),
            row_count_estimate=int(table_info.get("row_count_estimate", "0").replace("约", "").replace("条", "").split("(")[0].strip() or "0"),
        )


# ── 模块级单例 ──

_default_registry: SchemaRegistry | None = None


def get_schema_registry() -> SchemaRegistry:
    """获取全局 SchemaRegistry 单例。"""
    global _default_registry
    if _default_registry is None:
        _default_registry = SchemaRegistry()
        # 启动时自动从 dict/ 加载
        _default_registry.load_from_dict_files()
    return _default_registry
