# -*- coding: utf-8 -*-
"""core.request_context — 权限上下文拼装与请求级用户身份解析。

原为 server.py 的 _build_permission_context / _extract_user_id_from_request
（P1-4 抽取），被 /chat、/chat/stream、/api/approve、会话与用户管理端点共用。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import Request

from auth import get_permission_checker
from auth.jwt_handler import get_user_from_token

logger = logging.getLogger("deepagent_plc")

# ============================================================
# 权限上下文注入辅助函数
# ============================================================

def _build_permission_context(user_context: dict[str, Any]) -> str | None:
    """
    根据用户上下文生成权限感知的消息前缀。
    
    如果用户已认证且有明确的角色，生成其可访问的资源清单；
    如果未认证或 admin 角色则返回 None（无需限制）。
    """
    if not user_context or not user_context.get("user_id"):
        return None
    
    roles = user_context.get("roles", [])
    if "admin" in roles:
        return None  # admin 无需权限上下文
    
    user_id = user_context["user_id"]
    try:
        checker = get_permission_checker()
        visible_tables = checker.get_visible_tables(user_id, "read")
        
        if not visible_tables:
            return (
                "[权限上下文] 当前用户无任何数据库表访问权限。"
                "如需执行 SQL 分析，请先联系管理员分配权限。"
            )
        
        lines = [
            "[权限上下文] 当前用户可访问的数据库表如下：",
            ", ".join(visible_tables),
            "执行 SQL 查询时请仅使用以上表，访问未授权表会被拒绝。",
        ]
        return "\n".join(lines)
    except Exception as e:
        logger.warning("生成权限上下文失败: %s", e)
        return None


def _extract_user_id_from_request(request: Request) -> int | None:
    """从请求的 Authorization header 中解析 JWT 并提取 user_id。

    Args:
        request: FastAPI Request 对象

    Returns:
        user_id (int) 或 None（未登录/无效 token）
    """
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        user_info = get_user_from_token(token)
        if user_info:
            return user_info.get("user_id")
    return None

