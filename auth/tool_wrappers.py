"""
安全工具包装器
==============
为 DeepAgent 的文件和 SQL 工具添加权限检查层。

用法（在 server.py 中）:
    from auth.tool_wrappers import wrap_tools_with_permission_check
    secure_tools = wrap_tools_with_permission_check(original_tools, checker, get_user_context)
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from .permission_checker import AssetPermissionChecker
from . import permission_models as pm

logger = logging.getLogger("deepagent_plc.tool_wrappers")

# 用户上下文获取函数类型：() -> dict with user_id, username, roles, ip_address
UserContextFn = Callable[[], dict[str, Any]]


def wrap_execute_sqls(
    original_func: Callable,
    checker: AssetPermissionChecker,
    get_user_ctx: UserContextFn,
) -> Callable:
    """
    包装 execute_sqls 工具，添加 SQL 表级权限检查。
    
    原始签名: execute_sqls(payload: str) -> str
    """

    def secure_execute_sqls(payload: str, *args, **kwargs) -> str:
        user = get_user_ctx()
        user_id = user.get("user_id", 0)
        username = user.get("username", "unknown")
        ip = user.get("ip_address", "")

        if not user_id:
            return json.dumps({"error": "未认证用户，无法执行SQL", "denied": True}, ensure_ascii=False)

        # 解析 SQL 语句
        sqls = _extract_sqls_from_payload(payload)

        # 逐条检查权限
        for sql in sqls:
            allowed, reason, asset_name = checker.check_sql_access(user_id, sql, "read")
            if not allowed:
                pm.audit_log(
                    user_id=user_id, username=username,
                    asset_type="database_table", asset_name=asset_name or "unknown",
                    action="DENIED", detail=f"SQL: {sql[:500]} | Reason: {reason}",
                    ip_address=ip,
                )
                logger.warning("SQL权限拒绝 | user=%s sql=%s reason=%s", username, sql[:100], reason)
                return json.dumps({"error": reason, "denied": True}, ensure_ascii=False)

        # 记录审计日志
        pm.audit_log(
            user_id=user_id, username=username,
            asset_type="database_table", asset_name=asset_name or "multiple_tables",
            action="READ", detail=f"SQLs: {len(sqls)} statements",
            ip_address=ip,
        )

        # 执行原始函数
        return original_func(payload, *args, **kwargs)

    secure_execute_sqls.__name__ = "secure_execute_sqls"
    secure_execute_sqls.__doc__ = original_func.__doc__
    return secure_execute_sqls


def wrap_read_file(
    original_func: Callable,
    checker: AssetPermissionChecker,
    get_user_ctx: UserContextFn,
) -> Callable:
    """包装 read_file 工具"""
    
    def secure_read_file(filePath: str, *args, **kwargs) -> str:
        user = get_user_ctx()
        user_id = user.get("user_id", 0)
        username = user.get("username", "unknown")
        ip = user.get("ip_address", "")

        if user_id:
            allowed, reason, asset_name = checker.check_file_access(user_id, filePath, "read")
            if not allowed:
                pm.audit_log(
                    user_id=user_id, username=username,
                    asset_type="file", asset_name=asset_name or filePath,
                    action="DENIED", detail=f"Read: {filePath} | Reason: {reason}",
                    ip_address=ip,
                )
                logger.warning("文件读取权限拒绝 | user=%s path=%s", username, filePath)
                return f"权限拒绝: {reason}"

            pm.audit_log(
                user_id=user_id, username=username,
                asset_type="file", asset_name=asset_name or filePath,
                action="READ", detail=f"Read: {filePath}",
                ip_address=ip,
            )

        return original_func(filePath, *args, **kwargs)

    secure_read_file.__name__ = "secure_read_file"
    return secure_read_file


def wrap_write_file(
    original_func: Callable,
    checker: AssetPermissionChecker,
    get_user_ctx: UserContextFn,
) -> Callable:
    """包装 write_file 工具"""

    def secure_write_file(filePath: str, content: str, *args, **kwargs) -> str:
        user = get_user_ctx()
        user_id = user.get("user_id", 0)
        username = user.get("username", "unknown")
        ip = user.get("ip_address", "")

        if user_id:
            allowed, reason, asset_name = checker.check_file_access(user_id, filePath, "write")
            if not allowed:
                pm.audit_log(
                    user_id=user_id, username=username,
                    asset_type="file", asset_name=asset_name or filePath,
                    action="DENIED", detail=f"Write: {filePath} | Reason: {reason}",
                    ip_address=ip,
                )
                logger.warning("文件写入权限拒绝 | user=%s path=%s", username, filePath)
                return f"权限拒绝: {reason}"

            pm.audit_log(
                user_id=user_id, username=username,
                asset_type="file", asset_name=asset_name or filePath,
                action="WRITE", detail=f"Write: {filePath}",
                ip_address=ip,
            )

        return original_func(filePath, content, *args, **kwargs)

    secure_write_file.__name__ = "secure_write_file"
    return secure_write_file


def wrap_edit_file(
    original_func: Callable,
    checker: AssetPermissionChecker,
    get_user_ctx: UserContextFn,
) -> Callable:
    """
    包装 edit_file 工具。
    edit_file 需要先读后写，因此检查 write 权限。
    """

    def secure_edit_file(filePath: str, oldString: str, newString: str, *args, **kwargs) -> str:
        user = get_user_ctx()
        user_id = user.get("user_id", 0)
        username = user.get("username", "unknown")
        ip = user.get("ip_address", "")

        if user_id:
            allowed, reason, asset_name = checker.check_file_access(user_id, filePath, "write")
            if not allowed:
                pm.audit_log(
                    user_id=user_id, username=username,
                    asset_type="file", asset_name=asset_name or filePath,
                    action="DENIED", detail=f"Edit: {filePath} | Reason: {reason}",
                    ip_address=ip,
                )
                logger.warning("文件编辑权限拒绝 | user=%s path=%s", username, filePath)
                return f"权限拒绝: {reason}"

            pm.audit_log(
                user_id=user_id, username=username,
                asset_type="file", asset_name=asset_name or filePath,
                action="WRITE", detail=f"Edit: {filePath}",
                ip_address=ip,
            )

        return original_func(filePath, oldString, newString, *args, **kwargs)

    secure_edit_file.__name__ = "secure_edit_file"
    return secure_edit_file


def wrap_create_directory(
    original_func: Callable,
    checker: AssetPermissionChecker,
    get_user_ctx: UserContextFn,
) -> Callable:
    """包装 create_directory 工具"""
    # 与 write_file 相同的权限逻辑
    return wrap_write_file(original_func, checker, get_user_ctx)


def _extract_sqls_from_payload(payload: str) -> list[str]:
    """
    从 execute_sqls 的 payload 中提取 SQL 语句列表。
    支持格式: {"sqls": ["SELECT ...", ...]} 或直接 SQL 字符串
    """
    try:
        data = json.loads(payload)
        if isinstance(data, dict) and "sqls" in data:
            sqls = data["sqls"]
            if isinstance(sqls, list):
                return [str(s) for s in sqls]
            return [str(sqls)]
        if isinstance(data, str):
            return [data]
    except (json.JSONDecodeError, TypeError):
        pass
    return [payload]
