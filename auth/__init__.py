# Auth module for DeepAgent PLC
# 包含: 用户认证、JWT处理、角色权限管理、访问审计、租户上下文

from .auth_routes import router as auth_router
from .permission_routes import router as permission_router
from .jwt_handler import create_token, verify_token, get_user_from_token
from . import models as user_models
from . import permission_models
from . import menu_models
from .permission_checker import AssetPermissionChecker, get_permission_checker
from .tool_wrappers import (
    wrap_execute_sqls,
    wrap_read_file,
    wrap_write_file,
    wrap_edit_file,
    wrap_create_directory,
)

# ── 租户上下文（从 core.tenant_manager 导入，统一出口）──
from core.tenant_manager import (
    TenantContext,
    TenantManager,
    get_tenant_context_from_token,
    get_default_tenant_manager,
)
