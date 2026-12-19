# -*- coding: utf-8 -*-
"""
SQL 权限检查器
==============
在执行 SQL 之前校验：
  - 表/Schema 级别的访问控制
  - 只读 SQL 校验（禁止 DROP/ALTER/DELETE/INSERT/UPDATE）
  - 危险函数检测（SLEEP/BENCHMARK/OUTFILE 等）
  - 租户级别的表白名单
"""

from __future__ import annotations

import re
import logging
from typing import Any

logger = logging.getLogger("deepagent_plc.sql_permission")


class SQLPermissionError(Exception):
    """SQL 权限校验失败异常。"""

    def __init__(self, message: str, sql_fragment: str = "") -> None:
        super().__init__(message)
        self.sql_fragment = sql_fragment


class SQLPermissionChecker:
    """
    SQL 执行权限校验器。

    默认策略：
      - 允许: SELECT, SHOW, DESCRIBE, EXPLAIN, WITH (CTE)
      - 拒绝: DROP, ALTER, DELETE, INSERT, UPDATE, TRUNCATE, CREATE, GRANT, REVOKE
      - 检测危险函数: SLEEP, BENCHMARK, OUTFILE, LOAD_FILE, INTO OUTFILE
      - 可选租户表白名单
    """

    # 只读允许的关键字
    ALLOWED_STATEMENT_PREFIXES = (
        "SELECT",
        "SHOW",
        "DESCRIBE",
        "DESC",
        "EXPLAIN",
        "WITH",
    )

    # 明确禁止的关键字
    FORBIDDEN_KEYWORDS = (
        "DROP",
        "ALTER",
        "DELETE",
        "INSERT",
        "UPDATE",
        "TRUNCATE",
        "CREATE",
        "GRANT",
        "REVOKE",
        "RENAME",
        "REPLACE",
    )

    # 危险函数（SQL 注入 / 拒绝服务）
    DANGEROUS_FUNCTIONS = (
        "SLEEP(",
        "BENCHMARK(",
        "INTO OUTFILE",
        "INTO DUMPFILE",
        "LOAD_FILE(",
    )

    # 注释注入模式
    INJECTION_PATTERNS = (
        re.compile(r"/\*.*\*/", re.DOTALL),  # 多行注释可能绕过检查
    )

    def __init__(
        self,
        allowed_tables: list[str] | None = None,
        tenant_id: str = "default",
    ) -> None:
        self._allowed_tables = set(allowed_tables) if allowed_tables else None
        self._tenant_id = tenant_id

    def set_allowed_tables(self, tables: list[str]) -> None:
        """设置允许查询的表白名单。None 表示允许所有表。"""
        self._allowed_tables = set(tables)

    def check_sql_access(
        self,
        sql: str,
        tenant_id: str | None = None,
        max_length: int = 10_000,
    ) -> str:
        """
        校验 SQL 语句是否可以执行。

        Args:
            sql: 待校验的 SQL 语句
            tenant_id: 租户 ID（用于日志）
            max_length: SQL 最大长度限制

        Returns:
            清洗后的 SQL（去除多余空白和注释）

        Raises:
            SQLPermissionError: 权限校验失败
        """
        tid = tenant_id or self._tenant_id
        sql = sql.strip()

        # 长度检查
        if len(sql) > max_length:
            raise SQLPermissionError(
                f"SQL 语句过长 ({len(sql)} > {max_length} 字符限制)",
                sql[:200],
            )

        # 清理注释（保留内联内容，但检测是否有注入尝试）
        cleaned = sql
        for pattern in self.INJECTION_PATTERNS:
            cleaned = pattern.sub("", cleaned).strip()

        if not cleaned:
            raise SQLPermissionError("SQL 语句为空（可能被注释完全屏蔽）")

        sql_upper = cleaned.upper().strip()

        # 检查是否以允许的关键字开头
        is_allowed = False
        for prefix in self.ALLOWED_STATEMENT_PREFIXES:
            if sql_upper.startswith(prefix):
                is_allowed = True
                break

        if not is_allowed:
            raise SQLPermissionError(
                f"不允许的 SQL 语句类型。只允许: {', '.join(self.ALLOWED_STATEMENT_PREFIXES)}",
                cleaned[:200],
            )

        # 检查是否包含禁止关键字（防止子查询/CTE 中包含危险操作）
        for keyword in self.FORBIDDEN_KEYWORDS:
            if re.search(rf"\b{keyword}\b", sql_upper):
                raise SQLPermissionError(
                    f"SQL 语句包含禁止的操作: {keyword}",
                    cleaned[:200],
                )

        # 检查危险函数
        for func in self.DANGEROUS_FUNCTIONS:
            if func.upper() in sql_upper:
                raise SQLPermissionError(
                    f"SQL 语句包含危险函数调用: {func}",
                    cleaned[:200],
                )

        # 表白名单检查
        if self._allowed_tables is not None:
            tables_in_query = self._extract_table_names(cleaned)
            if tables_in_query:
                forbidden = tables_in_query - self._allowed_tables
                if forbidden:
                    raise SQLPermissionError(
                        f"租户 {tid} 无权访问表: {', '.join(sorted(forbidden))}",
                        cleaned[:200],
                    )

        logger.debug("SQL 权限校验通过 | tenant=%s sql_prefix=%s",
                     tid, cleaned[:80].replace("\n", " "))

        return cleaned

    def _extract_table_names(self, sql: str) -> set[str]:
        """
        从 SQL 中提取表名（简单实现，不解析完整语法树）。

        匹配 FROM / JOIN 后的标识符。
        """
        tables: set[str] = set()
        sql_upper = sql.upper()

        # 匹配 FROM table_name 或 FROM `table_name`
        from_patterns = [
            r'(?:FROM|JOIN)\s+`?(\w+)`?',
        ]
        for pattern in from_patterns:
            for match in re.finditer(pattern, sql_upper):
                name = match.group(1).lower()
                if not self._is_sql_keyword(name):
                    tables.add(name)

        return tables

    @staticmethod
    def _is_sql_keyword(word: str) -> bool:
        """判断是否为 SQL 关键字（不是表名）。"""
        keywords = {
            "select", "from", "where", "join", "left", "right", "inner", "outer",
            "on", "and", "or", "not", "in", "is", "null", "as", "group", "by",
            "order", "having", "limit", "offset", "union", "all", "distinct",
            "between", "like", "case", "when", "then", "else", "end", "exists",
            "with", "recursive",
        }
        return word in keywords


# ── 模块级单例 ──

_default_checker: SQLPermissionChecker | None = None


def get_sql_permission_checker() -> SQLPermissionChecker:
    """获取全局 SQL 权限检查器。"""
    global _default_checker
    if _default_checker is None:
        _default_checker = SQLPermissionChecker()
    return _default_checker
