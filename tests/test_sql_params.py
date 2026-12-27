"""回归：没有参数时**绝对不能**给 pymysql 传空元组。

## 背景（真实事故）

pymysql 的 ``Cursor.execute`` 里有一行关键判断：

```python
if args is not None:
    query = query % self._escape_args(args, conn)
```

也就是说「传了 args」= 「做一次 Python 的 ``%`` 格式化」。而
``"..." % ()`` 在字符串里出现**任何字面量百分号**时都会抛

```
TypeError: not enough arguments for format string
```

（``%4``、``%s``、``%'`` 都会被当占位符解析。）

历史代码一律写成 ``cur.execute(sql, params or ())``，于是所有

* ``WHERE vin LIKE '%4821'``
* ``WHERE color LIKE '极光%'``
* ``WHERE remark LIKE '%返修%'``

这类**不带参数**的模糊查询全部炸掉。更糟的是失败信息长得像「表名写错了」，
模型看不懂，会换个写法继续重试，最终把 LangGraph 的 recursion_limit（60）
耗尽，一路退化成

```
GraphRecursionError: Recursion limit of 60 reached without hitting a stop condition
```

用户在页面上看到的是「规则引擎兜底」的回答。

## 这些用例怎么拦

用假连接把 ``execute`` 的实参录下来，断言「无参数 ⇒ args is None」，
这样不连库也能确定性复现，且不会因为环境缺 MySQL 而跳过。
"""
from __future__ import annotations

import pytest

from dao import base as dao_base
from skills._shared import jac_archive, jac_db


class _FakeCursor:
    """记录 execute 实参的游标；结果集固定返回一行，够 DAO 走完流程。"""

    def __init__(self, sink: list[tuple[str, object]]) -> None:
        self._sink = sink
        self.lastrowid = 7

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=None):  # noqa: ANN001 - 对齐 pymysql 签名
        self._sink.append((sql, args))
        return 1

    def executemany(self, sql, rows):
        self._sink.append((sql, rows))
        return len(list(rows))

    def fetchall(self):
        return [{"n": 1}]

    def fetchone(self):
        return {"n": 1}


class _FakeConn:
    def __init__(self, sink: list[tuple[str, object]]) -> None:
        self._sink = sink

    def cursor(self):
        return _FakeCursor(self._sink)

    def commit(self) -> None:  # pragma: no cover - 只为接口完整
        return None

    def rollback(self) -> None:  # pragma: no cover
        return None

    def close(self) -> None:  # pragma: no cover
        return None


@pytest.fixture()
def sink(monkeypatch):
    """把三套连接工厂全换掉，返回录下来的 (sql, args)。"""
    calls: list[tuple[str, object]] = []

    def fake_connect(*args, **kwargs):
        return _FakeConn(calls)

    monkeypatch.setattr(jac_db, "connect", fake_connect)
    monkeypatch.setattr(jac_archive, "connect", fake_connect)
    monkeypatch.setattr(dao_base, "connect", fake_connect)
    return calls


def test_pymysql_semantics_empty_tuple_breaks_percent_literal():
    """把 bug 的成因钉在测试里：证明「传空元组」本身才是问题。"""
    sql = "SELECT vin FROM mes_vehicle WHERE vin LIKE '%4821'"
    with pytest.raises(TypeError, match="not enough arguments"):
        sql % ()  # noqa: B015 - 这就是 pymysql 内部做的事
    # 不传参数则什么问题都没有
    assert sql == sql


def test_jac_db_query_without_params_passes_no_args(sink):
    jac_db.query("SELECT vin FROM mes_vehicle WHERE vin LIKE '%4821' LIMIT 5")
    assert len(sink) == 1
    sql, args = sink[0]
    assert "%4821" in sql
    assert args is None, "无参数时不能再传 ()，否则 pymysql 会做 % 格式化"


def test_jac_db_query_with_params_still_parameterized(sink):
    jac_db.query("SELECT vin FROM mes_vehicle WHERE vin LIKE %s", ("%4821%",))
    _, args = sink[0]
    assert args == ("%4821%",)


def test_dao_query_without_params_passes_no_args(sink):
    dao_base.query("SELECT id FROM jac_report WHERE title LIKE '%色差%'")
    _, args = sink[0]
    assert args is None


def test_dao_query_with_params_still_parameterized(sink):
    dao_base.query("SELECT id FROM jac_report WHERE thread_id = %s", ("t-1",))
    _, args = sink[0]
    assert args == ("t-1",)


def test_dao_execute_without_params_passes_no_args(sink):
    # 写语句同样可能带字面量 %（例如 LIKE 条件），守卫白名单内取一张表
    dao_base.execute("UPDATE jac_report SET title = 'x' WHERE md_path LIKE '%a%'")
    _, args = sink[0]
    assert args is None


def test_dao_insert_without_params_passes_no_args(sink):
    dao_base.insert("INSERT INTO jac_report (title) VALUES ('a%')")
    _, args = sink[0]
    assert args is None
    assert sink[0][1] is None


def test_jac_archive_query_without_params_passes_no_args(sink):
    jac_archive.query("SELECT id FROM jac_conversation WHERE title LIKE '%炉温%'")
    _, args = sink[0]
    assert args is None


def test_jac_archive_execute_without_params_passes_no_args(sink):
    jac_archive.execute("UPDATE jac_conversation SET title = 'x' WHERE title LIKE '%a%'")
    _, args = sink[0]
    assert args is None
