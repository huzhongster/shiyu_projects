# -*- coding: utf-8 -*-
"""看板 SQL 的**静态**体检 —— 不连库也能跑。

检查四件事，全部是「上线后才会炸、但静态就能发现」的错误：

1. 每个时间窗都能生成完整的一套 SQL（键名不缺、不多）；
2. 每条 SQL 都过 ``dbkit.guard``（只读、单语句、表名在字典里）；
3. SQL 里出现的每一个 ``[标识符]`` 都能解析——是字典里的表、是这些表上的列、
   或者是 SQL 自己定义的别名/CTE。**这是最容易写错的地方**：手写 SQL 时把
   ``[StartTime]`` 写成 ``[Starttime]``，跑起来只会得到一个「无效的列名」，
   而且往往只在某个时间窗才会被触发。
4. 不许出现 ``SELECT *`` 与任何写操作关键字。
"""
from __future__ import annotations

import re

import pytest

from services import dashboard_service

# dbkit 是 skills/_shared 下的扁平模块，靠 data_service 帮忙挂 sys.path。
from services import data_service

data_service.ensure_shared_path()
import dbkit  # noqa: E402  (必须在上面的 sys.path 处理之后)

#: 期望的 SQL 段名（顺序无关）。少一段 = 某块看板永远空白。
EXPECTED_SECTIONS = {
    "db_now",
    "data_span",
    "kpi",
    "kpi_prev",
    "trend",
    "stations_ng",
    "stations_cycle",
    "stations_gap",
    "wip",
    "activity",
}

BRACKET = re.compile(r"\[([A-Za-z_]\w*)\]")
AS_ALIAS = re.compile(r"\bAS\s+\[?([A-Za-z_]\w*)\]?", re.IGNORECASE)
# 表引用可能是 ``Pack_X`` / ``dbo.Pack_X`` / ``[dbo].[Pack_X]`` 三种写法。
FROM_REF = re.compile(
    r"\b(?:FROM|JOIN)\s+(?:\[?dbo\]?\.)?\[?([A-Za-z_]\w*)\]?",
    re.IGNORECASE,
)
CTE_DEF = re.compile(r"([A-Za-z_]\w*)\s+AS\s*\(\s*(?:SELECT|\()", re.IGNORECASE)
SELECT_STAR = re.compile(r"\bSELECT\s+\*", re.IGNORECASE)
WRITE_WORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|TRUNCATE|EXEC|EXECUTE|CREATE)\b",
    re.IGNORECASE,
)

WINDOWS = list(dashboard_service.WINDOW_DAYS)


@pytest.fixture(scope="module")
def all_sql() -> dict[int, dict[str, str]]:
    return {days: dashboard_service.sections_sql(days) for days in WINDOWS}


def test_every_window_has_the_full_set_of_sections(all_sql) -> None:
    for days, sqls in all_sql.items():
        assert set(sqls) == EXPECTED_SECTIONS, f"days={days} 段名不符"
        for name, sql in sqls.items():
            assert sql.strip(), f"days={days} 的 {name} 是空 SQL"


def test_all_sql_passes_the_readonly_guard(all_sql) -> None:
    for days, sqls in all_sql.items():
        for name, sql in sqls.items():
            result = dbkit.guard(sql)
            assert result.ok, f"days={days} {name} 未过守卫：{result.errors}"
            assert result.statements == 1, f"days={days} {name} 不是单语句（{result.statements}）"
            # 守卫只应给出「没写 TOP，执行器会截断」这一类可接受的提示。
            assert all("TOP/OFFSET" in w for w in result.warnings), (
                f"days={days} {name} 有意外告警：{result.warnings}"
            )


def test_no_select_star_and_no_write_keywords(all_sql) -> None:
    for days, sqls in all_sql.items():
        for name, sql in sqls.items():
            assert not SELECT_STAR.search(sql), f"days={days} {name} 有 SELECT *"
            hit = WRITE_WORDS.search(sql)
            assert hit is None, f"days={days} {name} 出现写操作关键字 {hit.group(0)!r}"


def test_every_bracketed_identifier_resolves(all_sql) -> None:
    """逐段把 ``[标识符]`` 落到「表 / 列 / 别名」三类里，落不下去就报错。"""
    known_tables = {t.lower(): t for t in dbkit.known_tables()}
    column_cache: dict[str, set[str]] = {}
    problems: list[str] = []

    def columns_of(table: str) -> set[str]:
        if table not in column_cache:
            column_cache[table] = {c.lower() for c in dbkit.column_names(table)}
        return column_cache[table]

    for days, sqls in all_sql.items():
        for name, sql in sqls.items():
            aliases = {m.group(1).lower() for m in AS_ALIAS.finditer(sql)}
            aliases |= {m.group(1).lower() for m in CTE_DEF.finditer(sql)}
            # 只在 FROM / JOIN 位置出现、且确实是字典表的名字，才算「这张 SQL 用到的表」。
            tables = {
                known_tables[m.group(1).lower()]
                for m in FROM_REF.finditer(sql)
                if m.group(1).lower() in known_tables
            }
            columns: set[str] = set()
            for table in tables:
                columns |= columns_of(table)
            # 表名本身也可能出现在 ``[dbo].[Pack_X]`` 里，所以一并放行。
            allowed = columns | aliases | {t.lower() for t in tables} | {"dbo"}

            for match in BRACKET.finditer(sql):
                token = match.group(1).lower()
                if token in allowed:
                    continue
                problems.append(f"days={days} {name}: [{match.group(1)}] 无法解析")

    assert not problems, "\n".join(problems)


def test_every_table_reference_is_known_or_a_cte(all_sql) -> None:
    """``FROM`` / ``JOIN`` 后面的名字只能是字典表，或本 SQL 自己定义的 CTE。

    （表名没写 ``dbo.`` 前缀是可以的：连接账号的默认 schema 就是 dbo。）
    """
    known = {t.lower() for t in dbkit.known_tables()}
    problems: list[str] = []
    for days, sqls in all_sql.items():
        for name, sql in sqls.items():
            ctes = {m.group(1).lower() for m in CTE_DEF.finditer(sql)}
            for match in FROM_REF.finditer(sql):
                ref = match.group(1).lower()
                if ref in known or ref in ctes or ref == "dbo":
                    continue
                problems.append(f"days={days} {name}: FROM/JOIN 了一个陌生的名字 {ref}")
    assert not problems, "\n".join(problems)


def test_window_bounds_are_not_shared_between_windows() -> None:
    """回归：曾经测试表 UNION 里写了固定 90 天回溯，导致三个窗返回同样的数据。"""
    day_1 = dashboard_service.sections_sql(1)["trend"]
    day_7 = dashboard_service.sections_sql(7)["trend"]
    day_30 = dashboard_service.sections_sql(30)["trend"]
    assert day_1 != day_7 != day_30
    assert "90" not in day_7


def test_ng_verdicts_are_parameterised_into_the_sql() -> None:
    sql = dashboard_service.sections_sql(7)["kpi"]
    for verdict in dashboard_service.NG_VERDICTS:
        assert f"'{verdict}'" in sql, f"NG 判定 {verdict} 没进 SQL"
