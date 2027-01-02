# -*- coding: utf-8 -*-
"""tests/test_toolsnet_placeholders.py —— ToolsNet（pyodbc）SQL 占位符守卫。

ToolsNet 走 SQL Server / pyodbc，参数占位符只能是 qmark ``?``。
曾经 ``services/tightening.py::_sane_min`` 的补查 SQL 写成了 MySQL/GaussDB
风格的 ``%s``，在 1957 脏时间戳触发时线上直接报：

    pyodbc.ProgrammingError: The SQL contains 0 parameter markers, but 1 parameters were supplied

这条用例静态扫描 ToolsNet 链路的 SQL 字面量：凡是 SQL 里出现 ``%s`` 就失败。
只扫代码里的字符串字面量，并跳过模块/函数/类 docstring（docstring 里会引用
``%s`` 作为反例）。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TOOLSNET_SQL_FILES = (
    "services/tightening.py",
    "skills/_shared/toolsnet_db.py",
    "skills/jac-tightening-spc/scripts/main.py",
    "skills/jac-tightening-tool/scripts/main.py",
    "tools/mssql_seed.py",
)

_SQL_VERB = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|WITH)\b", re.I)


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                ids.add(id(body[0].value))
    return ids


def _bad_sql_literals(source: str) -> list[tuple[int, str]]:
    """返回 ``(行号, 字面量)``：SQL 里误用 ``%s`` 的字符串。"""
    tree = ast.parse(source)
    docstrings = _docstring_ids(tree)
    bad: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if id(node) in docstrings:
            continue
        text = node.value
        if _SQL_VERB.search(text) and "%s" in text:
            bad.append((getattr(node, "lineno", 0), text))
    return bad


def test_no_percent_s_placeholders_in_toolsnet_sql() -> None:
    offenders: list[str] = []
    for rel in TOOLSNET_SQL_FILES:
        path = ROOT / rel
        if not path.is_file():
            continue
        for lineno, text in _bad_sql_literals(path.read_text(encoding="utf-8")):
            offenders.append(f"{rel}:{lineno}: {text.strip()[:120]}")
    assert not offenders, (
        "ToolsNet 走 pyodbc，SQL 占位符必须是 ?，不能用 %s：\n" + "\n".join(offenders)
    )


def test_guard_catches_sql_percent_s_but_not_log_format() -> None:
    """守卫本身要能区分 SQL 与日志格式串。"""
    sample = '''\
"""docstring 里的反例 SELECT ... WHERE t >= %s 不算"""
import logging
logger = logging.getLogger(__name__)


def f(x):
    logger.warning("命中脏时间戳 | raw_min=%s", x)
    return "SELECT MIN(t) FROM T WHERE t >= %s"


def ok(y):
    return "SELECT MIN(t) FROM T WHERE t >= ?"
'''
    bad = _bad_sql_literals(sample)
    assert len(bad) == 1
    assert "SELECT MIN(t) FROM T WHERE t >= %s" in bad[0][1]
