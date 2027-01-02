# -*- coding: utf-8 -*-
"""routes.api_v1._leak_guard —— 答案泄漏屏蔽（``conclusion`` / ``truth_cause``）。

## 要防的到底是什么

本项目的 POC 数据集里有两列**写着答案**的字段：

| 表.列 | 内容 | 为什么是泄漏 |
|---|---|---|
| ``mes_trace_link.conclusion`` | 「苏州颜料 T2 施工黏度偏高导致面漆色差超限」 | 直接给出了根因结论 |
| ``poc_ground_truth.truth_cause`` | 「摩擦系数 0.12→0.161」 | 验收用的标准答案 |

如果 ``/api/v1/trace/*`` 或 ``/api/v1/alarm/*`` 原样返回，会出现两个后果：

1. **评测失真**：接口能「答对」根因，但答案是从库里读出来的，不是 Agent 推出来的。
   ``poc_test_case`` / ``poc_ground_truth`` 的准确率指标立刻失去意义。
2. **回归污染**：一旦这些值进了对话上下文被回灌 ``jac-rca``，技能就会在
   自己的报告里复述标准答案，历史报告与真值表变成同义反复。

## 屏蔽策略

默认 **一律置 ``null``**，并在同一对象上打标记 ``conclusionRedacted: true``
（前端据此显示「已隐藏结论，需管理员权限」）。只有同时满足：

* 查询串 ``include_answer=1``（或 ``true``/``yes``），**且**
* 请求头 ``X-Role: admin``

才放行原值。``X-Role`` 的取值约定见 ``docs`` 里的 RBAC 小节
（``engineer`` / ``quality`` / ``process`` / ``supplier`` / ``admin``）。

## 用法

    from routes.api_v1._leak_guard import redact, answer_allowed

    allow = answer_allowed(request)
    return ok(redact(row, allow=allow))            # dict
    return ok(redact_rows(rows, allow=allow))      # list[dict]

``redact`` 会**递归**处理嵌套结构（``trace.chain[]``、``action`` 等），
因为它要覆盖 ``alarm`` 组装器把 ``conclusion`` 塞进子对象的情况。
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from fastapi import Request

from routes.api_v1.envelope import flag, nn

__all__ = [
    "LEAK_FIELDS",
    "REDACT_FLAG",
    "ADMIN_ROLE",
    "answer_allowed",
    "role_of",
    "actor_of",
    "redact",
    "redact_rows",
    "has_leak_field",
]

#: 需要屏蔽的字段名（小写）——来源列与其 camelCase 别名都在此
LEAK_FIELDS: frozenset[str] = frozenset({"conclusion", "truth_cause", "truthcause"})

#: 屏蔽后附加的标记字段
REDACT_FLAG = "conclusionRedacted"

#: 唯一可放行的角色
ADMIN_ROLE = "admin"


def role_of(request: Request | None) -> str:
    """只从服务端会话读取角色，绝不接受前端传入的 X-Role。"""
    if request is None:
        return "anonymous"
    state = getattr(request, "state", None)
    user = getattr(state, "user", None) if state is not None else None
    if isinstance(user, Mapping) and user.get("role"):
        from core.permissions import normalize_role
        return normalize_role(user["role"])
    return "anonymous"


def actor_of(request: Request | None) -> str:
    """操作人只取当前会话用户，不接受 X-Operator 或请求参数覆盖。"""
    if request is None:
        return "anonymous"
    state = getattr(request, "state", None)
    user = getattr(state, "user", None) if state is not None else None
    if isinstance(user, Mapping):
        name = user.get("displayName") or user.get("username")
        if name:
            return str(name)
    return "anonymous"


def answer_allowed(request: Request | None) -> bool:
    """是否允许返回泄漏字段：``include_answer=1`` **且** ``X-Role: admin``。"""
    if request is None:
        return False
    if not flag(request.query_params.get("include_answer"), False):
        return False
    from core.permissions import has_permission
    user = getattr(getattr(request, "state", None), "user", None)
    return has_permission(user, "data:sensitive")


def _redact_mapping(row: Mapping[str, Any], allow: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    touched = False
    for key, value in dict(row).items():
        if str(key).lower() in LEAK_FIELDS:
            touched = True
            if allow:
                out[key] = nn(value)
            else:
                out[key] = None
            continue
        out[key] = _redact_any(value, allow)
    if touched and not allow:
        out[REDACT_FLAG] = True
    return out


def _redact_any(value: Any, allow: bool) -> Any:
    if isinstance(value, Mapping):
        return _redact_mapping(value, allow)
    if isinstance(value, (list, tuple)):
        return [_redact_any(v, allow) for v in value]
    return value


def redact(obj: Any, *, allow: bool = False) -> Any:
    """递归屏蔽 ``conclusion`` / ``truth_cause``。

    Args:
        obj: 任意嵌套结构（dict / list / 标量）。
        allow: ``True`` 时原样返回（仅管理员带 ``include_answer=1``）。

    Returns:
        同形状的新对象；未被改动的标量原样返回。
    """
    if allow:
        return obj
    return _redact_any(obj, allow)


def redact_rows(rows: Iterable[Mapping[str, Any]], *, allow: bool = False) -> list[dict[str, Any]]:
    """批量版本（列表接口用），保证返回 ``list[dict]``。"""
    return [redact(dict(row), allow=allow) for row in (rows or [])]


def has_leak_field(row: Mapping[str, Any] | None) -> bool:
    """判断某行是否携带泄漏字段（供数据质量检查与自测用）。"""
    if not row:
        return False
    return any(str(k).lower() in LEAK_FIELDS for k in row)


def assert_no_leak(payload: Any, *, allow: bool = False) -> Sequence[str]:
    """自测用：扫描 payload 里仍然非空的泄漏字段路径，返回违规路径列表。

    生产路径**不调用**（O(n) 全扫）；``tools/smoke_api.py`` 用它断言
    「所有带 ``include_answer=0`` 的响应都不含非空 conclusion」。
    """
    if allow:
        return []
    bad: list[str] = []

    def walk(node: Any, path: str) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                key_l = str(key).lower()
                child = f"{path}.{key}"
                if key_l in LEAK_FIELDS and nn(value) is not None:
                    bad.append(child)
                else:
                    walk(value, child)
        elif isinstance(node, (list, tuple)):
            for idx, item in enumerate(node[:50]):  # 只抽前 50 条，避免自测过慢
                walk(item, f"{path}[{idx}]")

    walk(payload, "$")
    return bad
