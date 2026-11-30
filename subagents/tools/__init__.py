# -*- coding: utf-8 -*-
"""统一工具注册表。子代理只导入自己需要的工具，不共享全部能力。"""
from .analysis_tools import ANALYSIS_TOOLS
from .attachment_tools import ATTACHMENT_TOOLS
from .dictionary_tools import DICTIONARY_TOOLS
from .engineering_tools import ENGINEERING_TOOLS
from .meta_tools import META_TOOLS
from .oee_tools import OEE_TOOLS
from .ops_tools import OPS_TOOLS
from .platform_tools import PLATFORM_TOOLS
from .production_tools import PRODUCTION_TOOLS
from .quality_ops_tools import QUALITY_OPS_TOOLS
from .quality_tools import QUALITY_TOOLS
from .skill_tools import SKILL_TOOLS
from .sql_tools import SQL_TOOLS
from .trace_profile_tools import TRACE_PROFILE_TOOLS
from .trace_tools import TRACE_TOOLS

_ALL = (
    DICTIONARY_TOOLS + SQL_TOOLS + ANALYSIS_TOOLS + TRACE_TOOLS
    + TRACE_PROFILE_TOOLS + QUALITY_TOOLS + QUALITY_OPS_TOOLS
    + PRODUCTION_TOOLS + OPS_TOOLS + OEE_TOOLS + PLATFORM_TOOLS
    + ENGINEERING_TOOLS + SKILL_TOOLS + META_TOOLS + list(ATTACHMENT_TOOLS)
)

TOOL_REGISTRY = {getattr(t, "name", getattr(t, "__name__", "")): t for t in _ALL}

__all__ = ["TOOL_REGISTRY"] + [
    "DICTIONARY_TOOLS", "SQL_TOOLS", "ANALYSIS_TOOLS", "TRACE_TOOLS",
    "TRACE_PROFILE_TOOLS", "QUALITY_TOOLS", "QUALITY_OPS_TOOLS",
    "PRODUCTION_TOOLS", "OPS_TOOLS", "OEE_TOOLS", "PLATFORM_TOOLS",
    "ENGINEERING_TOOLS", "SKILL_TOOLS", "META_TOOLS", "ATTACHMENT_TOOLS",
]
