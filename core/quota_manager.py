# -*- coding: utf-8 -*-
"""
配额管理器
===========
按租户/用户/功能维度的调用配额管理。

配额维度:
  - 每日 API 调用次数
  - 每日 SQL 查询次数
  - 每日 LLM Token 消耗
  - 并发请求数上限
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from threading import Lock
from typing import Any

logger = logging.getLogger("deepagent_plc.quota")


@dataclass
class QuotaUsage:
    """配额使用情况。"""
    daily_api_calls: int = 0
    daily_sql_queries: int = 0
    daily_tokens: int = 0
    concurrent_requests: int = 0
    last_reset_time: float = field(default_factory=time.time)


@dataclass
class QuotaLimits:
    """配额限制。"""
    max_daily_api_calls: int = 10_000
    max_daily_sql_queries: int = 1_000
    max_daily_tokens: int = 1_000_000
    max_concurrent_requests: int = 10
    # 额外配置
    sql_timeout_ms: int = 30_000
    max_sql_rows_per_query: int = 10_000


class QuotaExceededError(Exception):
    """配额超限异常。"""

    def __init__(self, dimension: str, current: int, limit_val: int, tenant_id: str = "") -> None:
        self.dimension = dimension
        self.current = current
        self.limit_val = limit_val
        self.tenant_id = tenant_id
        super().__init__(
            f"租户 {tenant_id} 的 {dimension} 配额已超限 "
            f"({current}/{limit_val})"
        )


class QuotaManager:
    """
    配额管理器。

    每个租户有独立的配额限制和使用追踪。
    每日 0 点自动重置计数器。
    """

    def __init__(self) -> None:
        # 租户 → 配额使用
        self._usage: dict[str, QuotaUsage] = defaultdict(QuotaUsage)
        # 租户 → 配额限制
        self._limits: dict[str, QuotaLimits] = defaultdict(QuotaLimits)
        self._lock = Lock()

    # ── 配额设置 ──

    def set_limits(self, tenant_id: str, limits: QuotaLimits) -> None:
        """设置租户的配额限制。"""
        with self._lock:
            self._limits[tenant_id] = limits
        logger.info("配额限制已更新 | tenant=%s api=%d sql=%d tokens=%d",
                    tenant_id, limits.max_daily_api_calls,
                    limits.max_daily_sql_queries, limits.max_daily_tokens)

    def get_limits(self, tenant_id: str) -> QuotaLimits:
        """获取租户的配额限制。"""
        with self._lock:
            return self._limits.get(tenant_id, QuotaLimits())

    def get_usage(self, tenant_id: str) -> QuotaUsage:
        """获取租户当前配额使用情况。"""
        self._check_daily_reset(tenant_id)
        with self._lock:
            return self._usage.get(tenant_id, QuotaUsage())

    # ── 配额检查 ──

    def check_api_call(self, tenant_id: str) -> None:
        """
        检查并记录一次 API 调用。

        Raises:
            QuotaExceededError: 超出配额
        """
        self._check_daily_reset(tenant_id)
        with self._lock:
            usage = self._usage[tenant_id]
            limits = self._limits.get(tenant_id, QuotaLimits())

            if usage.daily_api_calls >= limits.max_daily_api_calls:
                raise QuotaExceededError(
                    "每日 API 调用次数", usage.daily_api_calls,
                    limits.max_daily_api_calls, tenant_id,
                )
            usage.daily_api_calls += 1

    def check_sql_query(self, tenant_id: str, row_count: int = 0) -> None:
        """
        检查并记录一次 SQL 查询。

        Args:
            row_count: 预计返回行数（用于行数限制检查）

        Raises:
            QuotaExceededError: 超出配额
        """
        self._check_daily_reset(tenant_id)
        with self._lock:
            usage = self._usage[tenant_id]
            limits = self._limits.get(tenant_id, QuotaLimits())

            if usage.daily_sql_queries >= limits.max_daily_sql_queries:
                raise QuotaExceededError(
                    "每日 SQL 查询次数", usage.daily_sql_queries,
                    limits.max_daily_sql_queries, tenant_id,
                )

            if row_count > limits.max_sql_rows_per_query:
                raise QuotaExceededError(
                    "单次 SQL 返回行数", row_count,
                    limits.max_sql_rows_per_query, tenant_id,
                )

            usage.daily_sql_queries += 1

    def check_tokens(self, tenant_id: str, token_count: int) -> None:
        """
        检查并记录 Token 消耗。

        Raises:
            QuotaExceededError: 超出配额
        """
        self._check_daily_reset(tenant_id)
        with self._lock:
            usage = self._usage[tenant_id]
            limits = self._limits.get(tenant_id, QuotaLimits())

            if usage.daily_tokens + token_count > limits.max_daily_tokens:
                raise QuotaExceededError(
                    "每日 Token 消耗", usage.daily_tokens + token_count,
                    limits.max_daily_tokens, tenant_id,
                )
            usage.daily_tokens += token_count

    def check_concurrent(self, tenant_id: str) -> int:
        """
        检查并记录并发请求数。

        Returns:
            当前并发数（用于请求完成后释放）

        Raises:
            QuotaExceededError: 超出并发上限
        """
        with self._lock:
            usage = self._usage[tenant_id]
            limits = self._limits.get(tenant_id, QuotaLimits())

            if usage.concurrent_requests >= limits.max_concurrent_requests:
                raise QuotaExceededError(
                    "并发请求数", usage.concurrent_requests,
                    limits.max_concurrent_requests, tenant_id,
                )
            usage.concurrent_requests += 1
            return usage.concurrent_requests

    def release_concurrent(self, tenant_id: str) -> None:
        """释放一个并发槽位。"""
        with self._lock:
            usage = self._usage[tenant_id]
            if usage.concurrent_requests > 0:
                usage.concurrent_requests -= 1

    # ── 监控 ──

    def get_all_tenant_usage(self) -> dict[str, dict[str, Any]]:
        """获取所有租户的配额使用概览。"""
        result: dict[str, dict[str, Any]] = {}
        for tid, usage in self._usage.items():
            limits = self._limits.get(tid, QuotaLimits())
            result[tid] = {
                "daily_api_calls": f"{usage.daily_api_calls}/{limits.max_daily_api_calls}",
                "daily_sql_queries": f"{usage.daily_sql_queries}/{limits.max_daily_sql_queries}",
                "daily_tokens": f"{usage.daily_tokens}/{limits.max_daily_tokens}",
                "concurrent_requests": f"{usage.concurrent_requests}/{limits.max_concurrent_requests}",
                "last_reset": time.strftime(
                    "%Y-%m-%d %H:%M:%S", time.localtime(usage.last_reset_time)
                ),
            }
        return result

    # ── 内部 ──

    def _check_daily_reset(self, tenant_id: str) -> None:
        """检查是否需要每日重置。"""
        now = time.time()
        usage = self._usage.get(tenant_id)
        if usage:
            # 检查是否跨天
            if time.strftime("%Y%m%d", time.localtime(now)) != \
               time.strftime("%Y%m%d", time.localtime(usage.last_reset_time)):
                self._reset_tenant(tenant_id)

    def _reset_tenant(self, tenant_id: str) -> None:
        """重置租户的每日计数器。"""
        self._usage[tenant_id] = QuotaUsage()
        logger.info("配额计数器已重置 | tenant=%s", tenant_id)


# ── 模块级单例 ──

_default_quota_manager: QuotaManager | None = None


def get_quota_manager() -> QuotaManager:
    """获取全局 QuotaManager 单例。"""
    global _default_quota_manager
    if _default_quota_manager is None:
        _default_quota_manager = QuotaManager()
    return _default_quota_manager
