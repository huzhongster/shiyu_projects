"""
资产权限检查器
==============
核心权限校验逻辑，在工具调用前检查用户是否有权访问特定数据库表或文件路径。

设计原则：
1. 权限从 role_asset_permissions 表查询，合并用户所有角色的最高权限
2. 使用内存缓存（TTL 60秒）减少数据库查询
3. 数据库表匹配：精确匹配表名
4. 文件路径匹配：最长前缀匹配已注册的文件目录资产
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Optional

from . import permission_models as pm

logger = logging.getLogger("deepagent_plc.permission_checker")


class AssetPermissionChecker:
    """资产权限检查器"""

    def __init__(self, cache_ttl: int = 60):
        self._cache_ttl = cache_ttl
        # 缓存结构: {user_id: {"permissions": {...}, "roles": [...], "expires_at": timestamp}}
        self._cache: dict[int, dict[str, Any]] = {}
        # 文件资产缓存（全量，较少变化）: {"prefixes": [(path_length, path, asset_id), ...]}
        self._file_asset_cache: Optional[dict[str, Any]] = None
        self._file_asset_cache_expires: float = 0.0

    # ───────────────────────────────────────
    # 公开接口
    # ───────────────────────────────────────

    def check_sql_access(
        self, user_id: int, sql: str, access_level: str = "read"
    ) -> tuple[bool, Optional[str], Optional[str]]:
        """
        检查用户是否有权执行此 SQL。
        
        Args:
            user_id: 用户 ID
            sql: 要执行的 SQL 语句
            access_level: "read" | "write" | "admin"
        
        Returns:
            (是否允许, 拒绝原因(或None), 匹配到的资产标识(或None))
        """
        if not sql or not sql.strip():
            return True, None, None

        # admin 角色跳过检查
        roles = self._get_user_roles(user_id)
        if "admin" in roles:
            return True, None, None

        tables = self._extract_table_names(sql)
        if not tables:
            return True, None, None

        perms = self._get_user_permissions(user_id)
        for table in tables:
            if table not in perms:
                logger.warning("permission_checker: 表 %s 未注册为资产，默认拒绝", table)
                return False, f"无权访问数据库表: {table}", table
            if access_level == "read" and not perms[table]["read"]:
                return False, f"无权读取数据库表: {table}", table
            if access_level == "write" and not perms[table]["write"]:
                return False, f"无权写入数据库表: {table}", table
            if access_level == "admin" and not perms[table]["admin"]:
                return False, f"无权管理数据库表: {table}", table

        return True, None, tables[0] if tables else None

    def check_file_access(
        self, user_id: int, file_path: str, access_level: str = "read"
    ) -> tuple[bool, Optional[str], Optional[str]]:
        """
        检查用户是否有权访问此文件路径。
        
        Args:
            user_id: 用户 ID
            file_path: 文件路径
            access_level: "read" | "write" | "admin"
        
        Returns:
            (是否允许, 拒绝原因(或None), 匹配到的资产标识(或None))
        """
        if not file_path:
            return True, None, None

        # admin 角色跳过检查
        roles = self._get_user_roles(user_id)
        if "admin" in roles:
            return True, None, None

        # 匹配文件资产
        matched_asset_name, matched_identifier = self._match_file_asset(file_path)
        if matched_asset_name is None:
            # 未注册的路径：属于非敏感资产，默认允许
            return True, None, None

        perms = self._get_user_permissions(user_id)
        if matched_asset_name not in perms:
            return False, f"无权访问文件路径: {file_path} (资产: {matched_asset_name})", matched_asset_name

        p = perms[matched_asset_name]
        if access_level == "read" and not p["read"]:
            return False, f"无权读取文件: {file_path} (资产: {matched_asset_name})", matched_asset_name
        if access_level == "write" and not p["write"]:
            return False, f"无权写入文件: {file_path} (资产: {matched_asset_name})", matched_asset_name

        return True, None, matched_asset_name

    def get_user_roles(self, user_id: int) -> list[str]:
        """获取用户所有角色名"""
        return self._get_user_roles(user_id)

    def get_visible_tables(self, user_id: int, access_level: str = "read") -> list[str]:
        """获取用户可见的数据库表清单（用于注入子Agent prompt）"""
        roles = self._get_user_roles(user_id)
        if "admin" in roles:
            # admin 可访问所有已注册的数据库表
            return [a["asset_identifier"] for a in pm.list_assets("database_table")]
        perms = self._get_user_permissions(user_id)
        column = {"read": "can_read", "write": "can_write", "admin": "can_admin"}[access_level]
        return [name for name, p in perms.items() if p[access_level]]

    def invalidate_cache(self, user_id: int = 0):
        """清除缓存"""
        if user_id:
            self._cache.pop(user_id, None)
        else:
            self._cache.clear()
            self._file_asset_cache = None

    # ───────────────────────────────────────
    # 内部实现
    # ───────────────────────────────────────

    def _get_user_roles(self, user_id: int) -> list[str]:
        """获取用户角色（带缓存）"""
        self._refresh_user_cache(user_id)
        return self._cache.get(user_id, {}).get("roles", [])

    def _get_user_permissions(self, user_id: int) -> dict[str, dict[str, bool]]:
        """获取用户权限矩阵（带缓存）"""
        self._refresh_user_cache(user_id)
        return self._cache.get(user_id, {}).get("permissions", {})

    def _refresh_user_cache(self, user_id: int):
        """刷新用户缓存"""
        now = time.time()
        entry = self._cache.get(user_id)
        if entry and entry.get("expires_at", 0) > now:
            return
        try:
            roles = pm.get_user_roles(user_id)
            if not roles:
                # 回退到 users.role 字段（向后兼容）
                from . import models as user_db
                user = user_db.get_user_by_id(user_id)
                roles = [user["role"]] if user else ["viewer"]
            perms = pm.get_user_all_permissions(user_id)
            self._cache[user_id] = {
                "roles": roles,
                "permissions": perms,
                "expires_at": now + self._cache_ttl,
            }
        except Exception as e:
            logger.error("刷新用户权限缓存失败 user_id=%s error=%s", user_id, e)
            self._cache[user_id] = {
                "roles": ["viewer"],
                "permissions": {},
                "expires_at": now + 10,
            }

    def _match_file_asset(self, file_path: str) -> tuple[Optional[str], Optional[str]]:
        """
        匹配文件路径对应的资产标识（最长前缀匹配）。
        返回 (资产名称, 资产标识符) 或 (None, None)。
        """
        self._refresh_file_asset_cache()
        cache_data = self._file_asset_cache
        if not cache_data:
            return None, None

        norm_path = str(Path(file_path).resolve())
        prefixes = cache_data.get("prefixes", [])
        
        best_match: Optional[tuple[str, str]] = None
        best_len = 0
        for prefix_len, prefix_path, asset_name, asset_identifier in prefixes:
            if norm_path.startswith(prefix_path) and prefix_len > best_len:
                best_len = prefix_len
                best_match = (asset_name, asset_identifier)

        return best_match if best_match else (None, None)

    def _refresh_file_asset_cache(self):
        """刷新文件资产缓存（全量，60秒 TTL）"""
        now = time.time()
        if self._file_asset_cache and self._file_asset_cache_expires > now:
            return
        try:
            assets = pm.list_assets("file_directory")
            prefixes = []
            for a in assets:
                p = str(Path(a["asset_identifier"]).resolve())
                prefixes.append((len(p), p, a["name"], a["asset_identifier"]))
            # 按路径长度降序排列，便于最长前缀匹配
            prefixes.sort(key=lambda x: x[0], reverse=True)
            self._file_asset_cache = {"prefixes": prefixes}
            self._file_asset_cache_expires = now + self._cache_ttl
        except Exception as e:
            logger.error("刷新文件资产缓存失败 error=%s", e)

    @staticmethod
    def _extract_table_names(sql: str) -> list[str]:
        """从 SQL 中提取涉及的表名"""
        if not sql:
            return []
        # 匹配 FROM / JOIN / INTO / UPDATE / TABLE 后的表名
        # 支持 `table_name` 和 table_name 格式
        pattern = r'\b(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+`?(\w+)`?'
        tables = re.findall(pattern, sql, re.IGNORECASE)
        # 去重 + 过滤非表名（如子查询别名）
        seen = set()
        result = []
        skip_keywords = {"select", "where", "set", "values", "on", "as", "and", "or", "limit", "order", "group", "having"}
        for t in tables:
            tl = t.lower()
            if tl not in seen and tl not in skip_keywords:
                seen.add(tl)
                result.append(tl)
        return result


# 全局单例
_permission_checker: Optional[AssetPermissionChecker] = None


def get_permission_checker(cache_ttl: int = 60) -> AssetPermissionChecker:
    """获取（或创建）全局权限检查器单例"""
    global _permission_checker
    if _permission_checker is None:
        _permission_checker = AssetPermissionChecker(cache_ttl=cache_ttl)
    return _permission_checker
