# -*- coding: utf-8 -*-
"""
动态 Prompt 生成器
==================
根据 SchemaRegistry 中注册的表结构，为 Text2SQL、db-fetch 等子Agent
动态生成包含该租户专属表结构的 System Prompt。

设计原则：
  - Text2SQL prompt 中不再硬编码表结构，改为从 SchemaRegistry 动态注入
  - 每个租户看到的是自己数据源的表结构
  - 支持热更新：Schema 变更后重新生成 prompt 即可生效
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.schema_registry import SchemaRegistry, get_schema_registry
from core.connector_base import TableSchema, ColumnInfo

logger = logging.getLogger("deepagent_plc.prompt_generator")

# ── prompt 模板目录 ──
_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


class DynamicPromptGenerator:
    """
    动态 Prompt 生成器。

    使用方式：
        gen = DynamicPromptGenerator(schema_registry)
        prompt = gen.generate_text2sql_prompt("enterprise_a")
        # 将 prompt 注入到 text2sql 子Agent 的 system_prompt 中
    """

    def __init__(self, schema_registry: SchemaRegistry | None = None) -> None:
        self._schema_registry = schema_registry or get_schema_registry()
        # 缓存: tenant_id → full_prompt
        self._prompt_cache: dict[str, str] = {}

    # ── 公开接口 ──

    def generate_text2sql_schema_info(
        self,
        tenant_id: str = "default",
        table_names: list[str] | None = None,
    ) -> str:
        """
        为 Text2SQL 子Agent 生成表结构信息段落。

        格式与现有 text2sql.py 中的 SQL_SCHEMA_INFO 兼容，
        可直接替换原有的硬编码部分。

        Args:
            tenant_id: 租户 ID
            table_names: 表白名单，None=返回该租户全部表

        Returns:
            格式化的表结构信息字符串
        """
        schemas = self._schema_registry.get_tables_for_prompt(tenant_id, table_names)

        if not schemas:
            logger.warning("租户 %s 没有已注册的表结构，将使用空 schema", tenant_id)
            return "（当前无已注册的数据库表。请联系管理员配置数据源。）"

        sections: list[str] = []
        sections.append(f"=== 租户 {tenant_id} 的数据库表结构 ===\n")

        for schema in schemas:
            section = self._format_table_schema(schema)
            sections.append(section)
            sections.append("")

        return "\n".join(sections)

    def generate_db_fetch_schema_info(
        self,
        tenant_id: str = "default",
    ) -> str:
        """
        为 db-fetch 子Agent 生成表结构概览（精简版）。
        """
        schemas = self._schema_registry.get_tenant_schemas(tenant_id)
        if not schemas:
            return ""

        lines = ["## 当前可用的数据库表", ""]
        for schema in schemas:
            col_summary = ", ".join(
                f"{c.column_name}({c.data_type})"
                for c in schema.columns[:5]
            )
            more = f" ...共{len(schema.columns)}列" if len(schema.columns) > 5 else ""
            lines.append(
                f"- **{schema.table_name}**: {schema.business_description}  "
                f"({col_summary}{more})"
            )

        return "\n".join(lines)

    def generate_full_text2sql_prompt(
        self,
        tenant_id: str = "default",
        table_names: list[str] | None = None,
        base_prompt: str | None = None,
    ) -> str:
        """
        生成完整的 Text2SQL System Prompt（含表结构信息）。

        Args:
            tenant_id: 租户 ID
            table_names: 表白名单
            base_prompt: 基础 prompt 文本（不含表结构）。None=从 prompts/text2sql_prompt.md 加载
        """
        if base_prompt is None:
            prompt_file = _PROMPTS_DIR / "text2sql_prompt.md"
            if prompt_file.exists():
                base_prompt = prompt_file.read_text(encoding="utf-8")
            else:
                base_prompt = "你是一个 Text2SQL 转换器，将用户自然语言查询转换为 SQL 语句。"

        schema_info = self.generate_text2sql_schema_info(tenant_id, table_names)

        full_prompt = base_prompt + "\n\n" + schema_info

        # 追加 SQL 规范提示
        full_prompt += f"""
## SQL 编写规范
- 所有表名不需要加数据库名前缀（如 `testdb.production_cycles`），直接写 `production_cycles`
- 当前数据库: testdb（租户: {tenant_id}）
- 时间字段统一使用 'YYYY-MM-DD HH:MM:SS' 格式
- WHERE 条件中的日期过滤优先使用 DATE 类型字段（如 log_date, report_date）
- 对于大表查询，务必添加合理的 LIMIT（默认 LIMIT 1000）
"""

        return full_prompt

    def generate_capacity_analysis_prompt(
        self,
        tenant_id: str = "default",
        base_prompt: str | None = None,
    ) -> str:
        """生成产能分析的完整 prompt（含 OEE 表结构）。"""
        if base_prompt is None:
            prompt_file = _PROMPTS_DIR / "capacity_analysis_prompt.md"
            if prompt_file.exists():
                base_prompt = prompt_file.read_text(encoding="utf-8")
            else:
                base_prompt = "你是 OEE 产能效益分析专家。"

        oee_tables = [
            "oee_machine_config", "oee_daily_summary",
            "oee_production_records", "oee_downtime_events",
            "oee_quality_inspections",
        ]
        schema_info = self.generate_text2sql_schema_info(tenant_id, oee_tables)

        return base_prompt + "\n\n" + schema_info

    def invalidate_cache(self, tenant_id: str | None = None) -> None:
        """清除缓存（Schema 变更后调用）。"""
        if tenant_id:
            self._prompt_cache.pop(tenant_id, None)
        else:
            self._prompt_cache.clear()
        logger.info("Prompt 缓存已清除 | tenant=%s", tenant_id or "ALL")

    # ── 内部 ──

    def _format_table_schema(self, schema: TableSchema) -> str:
        """将单个 TableSchema 格式化为 prompt 可用的文本段落。"""
        lines = [f"### 表: {schema.table_name}"]
        if schema.business_description:
            lines.append(f"业务含义: {schema.business_description}")
        if schema.row_count_estimate:
            lines.append(f"预估行数: {schema.row_count_estimate:,}")

        lines.append("")
        lines.append("| 列名 | 类型 | 必填 | 主键 | 业务含义 |")
        lines.append("|------|------|------|------|----------|")
        for col in schema.columns:
            pk = "✓" if col.is_primary_key else ""
            nullable = "NOT NULL" if not col.nullable else ""
            meaning = col.business_meaning or ""
            if col.enum_values:
                meaning += f" (枚举值: {', '.join(col.enum_values[:10])})"
            lines.append(
                f"| `{col.column_name}` | {col.data_type} | {nullable} | {pk} | {meaning} |"
            )

        if schema.sample_data:
            lines.append("")
            lines.append("样例数据 (前3行):")
            lines.append("```json")
            lines.append(json.dumps(schema.sample_data[:3], ensure_ascii=False, indent=2))
            lines.append("```")

        if schema.join_relationships:
            lines.append("")
            lines.append("关联关系:")
            for j in schema.join_relationships:
                lines.append(
                    f"  - {j.left_table}.{j.left_column} "
                    f"{j.join_type} JOIN {j.right_table}.{j.right_column}"
                )

        return "\n".join(lines)


# ── 模块级单例 ──

_default_generator: DynamicPromptGenerator | None = None


def get_prompt_generator() -> DynamicPromptGenerator:
    """获取全局 DynamicPromptGenerator 单例。"""
    global _default_generator
    if _default_generator is None:
        _default_generator = DynamicPromptGenerator()
    return _default_generator
