# -*- coding: utf-8 -*-
"""运行期控制异常。"""
from __future__ import annotations


class Blocked(RuntimeError):
    """环境、权限或依赖不具备，用例不能执行。"""


class SafetyViolation(RuntimeError):
    """请求或配置越过执行档位边界。发现后立即中止本轮。"""


class NotDelivered(RuntimeError):
    """能力明确未交付（HTTP 501 / code 50101）。"""
