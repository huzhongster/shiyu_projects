# -*- coding: utf-8 -*-
"""LangChain 工具装饰器的薄兼容层。

正常运行时使用 langchain 的 @tool；在未安装依赖的离线校验环境中退化为
可检查的普通函数，保证注册表和静态测试仍可运行。
"""
from __future__ import annotations

import functools
import inspect
import re
from typing import Any, Callable

try:  # LangChain 1.x
    from langchain.tools import tool as _langchain_tool  # type: ignore
except ImportError:  # 兼容旧版
    try:
        from langchain_core.tools import tool as _langchain_tool  # type: ignore
    except ImportError:
        _langchain_tool = None


def _fallback_decorator(*dargs: Any, **dkwargs: Any):
    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        fn.name = dkwargs.get("name", fn.__name__)  # type: ignore[attr-defined]
        fn.description = dkwargs.get("description", inspect.getdoc(fn) or "")  # type: ignore[attr-defined]
        fn.args_schema = None  # type: ignore[attr-defined]

        def invoke(payload: dict[str, Any] | str) -> Any:
            if isinstance(payload, str):
                return fn(payload)
            return fn(**payload)

        fn.invoke = invoke  # type: ignore[attr-defined]
        return fn

    if dargs and callable(dargs[0]) and len(dargs) == 1 and not dkwargs:
        return decorate(dargs[0])
    return decorate


tool = _langchain_tool or _fallback_decorator


_SQL_FENCE = re.compile(r"```(?:sql)?[ \t]*\r?\n(.*?)```", re.S | re.I)


def check_fenced_sql(text: str) -> list[str]:
    """对文本里每个 ```sql 代码块跑一次只读与表名静态校验，返回错误列表。

    技能 SQL 模板曾经批量写错表名/列名，到了执行期才报错。生成式工具
    （``build_*_query`` 系列）拼出来的 SQL 之前完全没有校验，这里统一补上。
    """
    from .sql_guard import strip_comments_and_literals, validate_sql

    problems: list[str] = []
    for block in _SQL_FENCE.findall(text or ""):
        # 生成器返回的是「可复制到 SSMS 的片段」，一个代码块里可能有多条 SELECT
        # （不同用途的独立清单）。逐条校验，而不是把整块当成一条语句。
        for statement in block.split(";"):
            if not statement.strip():
                continue
            # 尾部的 `-- 说明` 单独成段时不是 SQL，不能被报成「SQL 为空」。
            if not strip_comments_and_literals(statement).strip():
                continue
            problems.extend(validate_sql(statement).errors)
    return problems


def sql_checked(fn: Callable[..., Any]) -> Callable[..., Any]:
    """包一层：返回文本里若含 ```sql 且校验不通过，在末尾追加醒目提示。

    不抛异常 —— 模型仍能看到 SQL，但同时看到「生成器有缺陷」，不会盲执行。
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        result = fn(*args, **kwargs)
        if not isinstance(result, str):
            return result
        problems = check_fenced_sql(result)
        if not problems:
            return result
        detail = "\n".join(f"> - {item}" for item in dict.fromkeys(problems))
        return f"{result}\n\n> ⚠️ 生成 SQL 未通过只读/表名校验（生成器缺陷，请上报）：\n{detail}"

    return wrapper


def sql_tool(fn: Callable[..., Any]) -> Any:
    """既是 LangChain 工具，又会对自己生成的 SQL 做静态自检。"""
    return tool(sql_checked(fn))


__all__ = ["tool", "sql_tool", "sql_checked", "check_fenced_sql"]
