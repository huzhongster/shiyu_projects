"""回归：``core/db_driver.py`` 这个"唯一方言开关"本身的行为。

## 为什么要有这组用例

双栈改造的**全部风险点都收敛在这一个文件**：一旦这里的映射错了，上层 400+ 处
SQL 会以各种离奇方式失败（多数还长得像"表不存在"），排查成本极高。所以这里
把每一处"MySQL/GaussDB 不一样"的地方都钉成断言。

## 覆盖的差异点

================================================================  ============
差异                                                              这里怎么钉
================================================================  ============
方言名有多种写法（``gauss`` / ``opengauss`` / ``postgres`` / ``pg``）  ``test_resolve_*``
M 兼容库的标识符引用符是**反引号**，``"x"`` 是字符串字面量        ``test_quote_*``
错误码体系不同（errno 1062 / SQLSTATE 23505）                      ``test_classify_*``
自增主键回填（``lastrowid`` vs ``RETURNING``）                     ``test_insert_*``
行对象必须是 ``dict``（``DictCursor`` vs ``RealDictCursor``）      ``test_cursor_factory_*``
``execute(sql, ())`` 会触发 Python ``%`` 格式化（历史事故）         ``test_execute_*``
内省 SQL 的表/列名相反（``TABLE_SCHEMA`` vs ``table_schema``）      ``test_introspection_*``
================================================================  ============

全部不连库，用假连接确定性地跑。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import db_driver  # noqa: E402


# ═══════════════════════════════════════════════════════════════════════════
# 假连接 / 假游标
# ═══════════════════════════════════════════════════════════════════════════
class FakeCursor:
    """记录 `execute` 的实参，便于断言"有没有传第二个实参"。"""

    def __init__(self, rows=None, lastrowid: int = 0):
        self.calls: list[tuple] = []
        self._rows = list(rows or [])
        self.rowcount = 0
        self.lastrowid = lastrowid

    def execute(self, sql, params=None):
        # 与 pymysql 一致：只有 args 不为 None 时才做 `sql % args`
        self.calls.append((sql,) if params is None else (sql, params))
        return self.rowcount

    def executemany(self, sql, seq):
        self.calls.append((sql, list(seq)))
        return len(list(seq))

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size=1):
        return self._rows[:size]

    def close(self):
        pass

    # insert_returning 用 ``with conn.cursor() as cur``，假游标也要支持
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConnection:
    """最小连接：只提供 ``db_driver`` 真正会用到的能力。"""

    def __init__(self, dialect: str, cursor_obj: FakeCursor | None = None):
        self.dialect = dialect
        self._cur = cursor_obj or FakeCursor()
        self.commits = 0

    def cursor(self, *args, **kwargs):
        return self._cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        pass


# ═══════════════════════════════════════════════════════════════════════════
# 1. 方言解析
# ═══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("raw", ["gaussdb", "gauss", "openGauss", "opengauss",
                                 "postgres", "postgresql", "pg", "GAUSSDB"])
def test_resolve_gauss_aliases(raw: str):
    """GaussDB/openGauss 有一堆写法，全都得落到 ``gaussdb``。"""
    assert db_driver.resolve_dialect(raw) == db_driver.GAUSS


@pytest.mark.parametrize("raw", ["mysql", "MySQL", "mariadb"])
def test_resolve_mysql_aliases(raw: str):
    assert db_driver.resolve_dialect(raw) == db_driver.MYSQL


@pytest.mark.parametrize("raw", [None, "", "   ", "auto", "default"])
def test_resolve_falls_back_to_mysql(raw):
    """留空不能报错 —— 老配置文件里没有 dialect 字段，必须默认 MySQL。"""
    assert db_driver.resolve_dialect(raw) == db_driver.MYSQL


def test_resolve_unknown_raises():
    """写错方言宁可启动失败，也别连错库（连错库会静默写脏数据）。"""
    with pytest.raises(ValueError):
        db_driver.resolve_dialect("oracle")


def test_is_gauss_and_driver_name():
    assert db_driver.is_gauss("opengauss") is True
    assert db_driver.is_gauss("mysql") is False
    assert db_driver.driver_name("gaussdb") == "psycopg2"
    assert db_driver.driver_name("mysql") == "pymysql"


# ═══════════════════════════════════════════════════════════════════════════
# 2. 标识符引用（M 兼容模式最大的坑）
# ═══════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("dialect", [db_driver.MYSQL, db_driver.GAUSS])
def test_quote_ident_plain_name_is_bare(dialect):
    """普通标识符不加引号：少一层引号，就不会踩引用符语义的坑。"""
    assert db_driver.quote_ident("mes_equipment", dialect) == "mes_equipment"


@pytest.mark.parametrize("dialect", [db_driver.MYSQL, db_driver.GAUSS])
def test_quote_ident_reserved_uses_backtick(dialect):
    """保留字**两个方言都用反引号**。

    M 兼容模式下 ``"usage"`` 是**字符串字面量**而不是标识符，
    ``CREATE TABLE s."usage"`` 直接报 42601（上一轮 54 条 ddl 用例就这么挂的）。
    """
    assert db_driver.quote_ident("usage", dialect) == "`usage`"


@pytest.mark.parametrize("dialect", [db_driver.MYSQL, db_driver.GAUSS])
def test_quote_ident_rejects_injection_shape(dialect):
    """带空格/引号的名字必须被包起来，避免拼接出第二个标识符。"""
    quoted = db_driver.quote_ident("a b", dialect)
    assert quoted.startswith("`") and quoted.endswith("`")


# ═══════════════════════════════════════════════════════════════════════════
# 3. 异常归一
# ═══════════════════════════════════════════════════════════════════════════
class _MySQLError(Exception):
    def __init__(self, args):
        super().__init__(args[1] if len(args) > 1 else "")
        self.args = args


class _PGError(Exception):
    def __init__(self, pgcode, msg="boom"):
        super().__init__(msg)
        self.pgcode = pgcode


@pytest.mark.parametrize("errno_, kind", [
    (1062, db_driver.DUPLICATE_KEY),
    (1146, db_driver.TABLE_MISSING),
    (1054, db_driver.COLUMN_MISSING),
])
def test_classify_mysql_errno(errno_, kind):
    assert db_driver.classify_error(_MySQLError((errno_, "x"))) == kind


@pytest.mark.parametrize("sqlstate, kind", [
    ("23505", db_driver.DUPLICATE_KEY),
    ("42P01", db_driver.TABLE_MISSING),
    ("42703", db_driver.COLUMN_MISSING),
])
def test_classify_pg_sqlstate(sqlstate, kind):
    """GaussDB 没有 errno，全靠 SQLSTATE —— 两条链路都要认。"""
    assert db_driver.classify_error(_PGError(sqlstate)) == kind


def test_classify_unknown_error_is_not_false_positive():
    """未知错误不能被猜成某类 —— 猜错会让重试逻辑走向错误分支。"""
    assert db_driver.classify_error(_PGError("XX000")) not in (
        db_driver.DUPLICATE_KEY,
        db_driver.TABLE_MISSING,
        db_driver.COLUMN_MISSING,
    )


def test_error_info_shape():
    info = db_driver.error_info(_MySQLError((1146, "Table 'x' doesn't exist")))
    assert set(info) >= {"code", "message", "kind"}
    assert info["kind"] == db_driver.TABLE_MISSING


# ═══════════════════════════════════════════════════════════════════════════
# 4. execute 的参数语义（历史事故现场）
# ═══════════════════════════════════════════════════════════════════════════
def test_execute_without_params_passes_single_argument():
    """无参数时**只能传一个实参**。

    传 ``()`` 会让 pymysql 执行 ``sql % ()``，而 SQL 里任何字面量百分号
    （``LIKE '%4821'``）都会抛 TypeError —— 线上表现为"模型一用模糊查询就失败"。
    """
    fake = FakeCursor()
    cur = db_driver.DbCursor(fake, db_driver.MYSQL)
    cur.execute("SELECT * FROM t WHERE vin LIKE '%4821'")
    assert fake.calls == [("SELECT * FROM t WHERE vin LIKE '%4821'",)]


def test_execute_with_params_passes_tuple():
    fake = FakeCursor()
    cur = db_driver.DbCursor(fake, db_driver.MYSQL)
    cur.execute("SELECT * FROM t WHERE a=%s", ["x"])
    assert fake.calls == [("SELECT * FROM t WHERE a=%s", ("x",))]


def test_execute_returns_rowcount_int():
    """psycopg2 的 execute 返回 None，必须统一成 int，否则 ``affected`` 日志全是 None。"""
    fake = FakeCursor()
    fake.rowcount = 3
    assert db_driver.DbCursor(fake, db_driver.GAUSS).execute("DELETE FROM t") == 3


def test_placeholder_is_percent_s_both_dialects():
    """pymysql 与 psycopg2 的 paramstyle 都是 ``%s`` —— 所以**不需要重写 SQL**。

    这条断言是"禁止写正则 SQL 重写器"这个设计决策的依据，别删。
    """
    assert db_driver.PLACEHOLDER == "%s"


# ═══════════════════════════════════════════════════════════════════════════
# 5. 自增主键回填
# ═══════════════════════════════════════════════════════════════════════════
def test_insert_returning_mysql_uses_lastrowid():
    conn = FakeConnection(db_driver.MYSQL, FakeCursor(lastrowid=42))
    assert db_driver.insert_returning(conn, "INSERT INTO t (a) VALUES (%s)", ["x"]) == 42
    assert conn.commits == 1
    # MySQL 侧不能追加 RETURNING（MySQL 8 不支持）
    assert "RETURNING" not in conn._cur.calls[0][0]


def test_insert_returning_gauss_uses_last_id_without_returning():
    """生产 GaussDB 不支持 INSERT ... RETURNING，必须走会话级 last-id 回填。"""
    conn = FakeConnection(db_driver.GAUSS, FakeCursor(rows=[{"id": 7}]))
    assert db_driver.insert_returning(conn, "INSERT INTO t (a) VALUES (%s)", ["x"]) == 7
    executed = [c[0] for c in conn._cur.calls]
    assert executed[0] == "INSERT INTO t (a) VALUES (%s)"
    assert all("RETURNING" not in sql.upper() for sql in executed)
    assert any("LAST_INSERT_ID" in sql or "LASTVAL" in sql for sql in executed[1:])


def test_insert_returning_gauss_falls_back_when_last_insert_id_missing():
    """LAST_INSERT_ID 不可用时滚回 savepoint 再试 LASTVAL，插入本身不丢。"""
    class _FallbackCursor(FakeCursor):
        def execute(self, sql, params=None):
            self.calls.append((sql,) if params is None else (sql, params))
            text = str(sql)
            if "LAST_INSERT_ID" in text:
                raise RuntimeError("function last_insert_id() does not exist")
            if "LASTVAL" in text:
                self._rows = [{"id": 7}]
            elif text.startswith("SELECT"):
                self._rows = []
            return 0

    conn = FakeConnection(db_driver.GAUSS, _FallbackCursor())
    assert db_driver.insert_returning(conn, "INSERT INTO t (a) VALUES (%s)", ["x"]) == 7
    executed = [c[0] for c in conn._cur.calls]
    assert all("RETURNING" not in sql.upper() for sql in executed)
    assert any("ROLLBACK TO SAVEPOINT" in sql for sql in executed)
    assert any("LASTVAL" in sql for sql in executed)


def test_insert_returning_gauss_rejects_duplicate_returning():
    """SQL 自带 RETURNING 会让结果变成 ``RETURNING id RETURNING id``，必须早失败。"""
    conn = FakeConnection(db_driver.GAUSS, FakeCursor(rows=[{"id": 1}]))
    with pytest.raises(ValueError):
        db_driver.insert_returning(conn, "INSERT INTO t (a) VALUES (%s) RETURNING id")


def test_insert_returning_tolerates_connection_without_dialect():
    """单测/旧代码会传没有 ``dialect`` 属性的连接，不能 AttributeError。"""
    conn = FakeConnection(db_driver.MYSQL, FakeCursor(lastrowid=5))
    del conn.dialect
    assert db_driver.insert_returning(conn, "INSERT INTO t (a) VALUES (%s)", [1]) == 5


def test_insert_id_mysql_uses_lastrowid_without_commit():
    """事务内游标版：必须**不 commit**，否则调用方回滚就失效了。"""
    conn = FakeConnection(db_driver.MYSQL, FakeCursor(lastrowid=9))
    cur = conn.cursor()
    assert db_driver.insert_id(cur, "INSERT INTO t (a) VALUES (%s)", ["x"],
                               dialect=db_driver.MYSQL) == 9
    assert conn.commits == 0
    assert "RETURNING" not in cur.calls[0][0]


def test_insert_id_gauss_uses_last_id_without_returning():
    cur = FakeCursor(rows=[{"id": 11}])
    assert db_driver.insert_id(cur, "INSERT INTO t (a) VALUES (%s) ", [1],
                               dialect=db_driver.GAUSS) == 11
    executed = [c[0] for c in cur.calls]
    assert executed[0] == "INSERT INTO t (a) VALUES (%s)"
    assert all("RETURNING" not in sql.upper() for sql in executed)
    assert any("LAST_INSERT_ID" in sql or "LASTVAL" in sql for sql in executed[1:])


def test_insert_id_gauss_rejects_duplicate_returning():
    cur = FakeCursor(rows=[{"id": 1}])
    with pytest.raises(ValueError):
        db_driver.insert_id(cur, "INSERT INTO t (a) VALUES (%s) RETURNING id",
                            [1], dialect=db_driver.GAUSS)


def test_insert_id_returns_zero_when_no_row():
    """拿不到主键时返回 0 而不是抛异常 —— 与 insert_returning 保持一致。"""
    assert db_driver.insert_id(FakeCursor(), "INSERT INTO t (a) VALUES (1)",
                               None, dialect=db_driver.GAUSS) == 0


# ═══════════════════════════════════════════════════════════════════════════
# 6. 行对象必须是 dict
# ═══════════════════════════════════════════════════════════════════════════
def test_cursor_factory_is_real_dict_cursor():
    """GaussDB 侧必须拿到 ``RealDictCursor``。

    漏掉这一步，psycopg2 默认返回 tuple，而全项目 400+ 处都按
    ``row["col"]`` / ``row.get(...)`` 取值 —— 会以 TypeError 全崩，
    且错误信息离根因很远。
    """
    factory = db_driver._real_dict_cursor()  # noqa: SLF001
    if factory is None:  # pragma: no cover - 未装 psycopg2 的环境
        pytest.skip("未安装 psycopg2")
    assert factory.__name__ == "RealDictCursor"


def test_connection_cursor_injects_factory_for_gauss():
    """即使连接级没设 row_factory，``cursor()`` 也要补上 RealDictCursor。"""
    captured: dict = {}

    class _Raw:
        dialect = db_driver.GAUSS

        def cursor(self, *a, **kw):
            captured["kwargs"] = kw
            return FakeCursor()

        def commit(self):
            pass

        def close(self):
            pass

    conn = db_driver.DbConnection(_Raw(), db_driver.GAUSS)
    conn.cursor()
    factory = db_driver._real_dict_cursor()  # noqa: SLF001
    if factory is None:  # pragma: no cover
        pytest.skip("未安装 psycopg2")
    assert captured["kwargs"].get("cursor_factory") is factory


def test_connection_cursor_mysql_does_not_inject_factory():
    """MySQL 侧已经在 connect 时指定 DictCursor，不能再塞一个 psycopg2 的东西。"""
    captured: dict = {}

    class _Raw:
        def cursor(self, *a, **kw):
            captured["kwargs"] = kw
            return FakeCursor()

        def commit(self):
            pass

        def close(self):
            pass

    db_driver.DbConnection(_Raw(), db_driver.MYSQL).cursor()
    assert "cursor_factory" not in captured["kwargs"]


# ═══════════════════════════════════════════════════════════════════════════
# 7. 内省 SQL 的方言差异
# ═══════════════════════════════════════════════════════════════════════════
def test_introspection_sql_differs_by_dialect():
    """两个方言的内省 SQL 不能是同一份 —— 列名大小写和系统表都不一样。"""
    for fn in (db_driver.sql_identity, db_driver.sql_count_tables,
               db_driver.sql_columns, db_driver.sql_table_exists,
               db_driver.sql_index_names):
        my = fn(db_driver.MYSQL)
        pg = fn(db_driver.GAUSS)
        assert my and pg
        assert my != pg, f"{fn.__name__} 两个方言返回了同一份 SQL"


def test_columns_sql_does_not_use_table_schema_database_mismatch():
    """GaussDB 侧必须走 ``table_schema``（schema 名），不能拿库名去比。

    MySQL 里 ``TABLE_SCHEMA`` 恰好等于库名，所以老代码
    ``WHERE TABLE_SCHEMA = DATABASE()`` 一直是对的；GaussDB 里
    ``DATABASE()`` 是库名、``table_schema`` 是 schema 名，两者不等 →
    查不到任何列 → ``ensure_columns`` 误判成"表缺列" → 反复 ALTER。
    """
    pg = db_driver.sql_columns(db_driver.GAUSS).lower()
    assert "pg_catalog" in pg or "information_schema" in pg
    assert "database()" not in pg


def test_list_schemas_sql_shape():
    """GaussDB 走 ``pg_namespace``（没有 ``information_schema.SCHEMATA`` 的等价列），
    MySQL 走 ``information_schema.SCHEMATA``。

    形如 ``WHERE <名> = %s`` 而不是全量列举 —— ``ensure_database`` 只需要
    "这个库在不在"，全量扫描在建了几百个库的实例上会白等。
    """
    pg = db_driver.sql_list_schemas(db_driver.GAUSS).lower()
    my = db_driver.sql_list_schemas(db_driver.MYSQL).lower()
    assert "pg_namespace" in pg and "nspname" in pg
    assert "schemata" in my and "schema_name" in my
    assert "%s" in pg and "%s" in my


def test_gauss_columns_sql_has_no_row_multiplication():
    """``sql_columns`` 不能 JOIN ``pg_index``：一列属于 N 个索引就会出 N 行。

    症状：``dao.base.table_columns`` 返回重复列名、``ensure_columns`` 之外
    的调用方按列表长度判断列数时全错；并且未命中索引的列会落成假 ``'MUL'``。
    """
    pg = db_driver.sql_columns(db_driver.GAUSS).lower()
    assert "join pg_catalog.pg_index i" not in pg, "JOIN pg_index 会让列重复"
    assert "lateral" not in pg
    assert pg.count("exists (select 1 from pg_catalog.pg_index") == 3
    assert "'mul'" in pg or "mul" in pg
    # 三档判定都必须先判主键、再判唯一、最后才是普通索引
    assert pg.index("'pri'") < pg.index("'uni'") < pg.index("'mul'")


def test_time_sql_snippets_differ_by_dialect():
    """``NOW(3)`` / ``INTERVAL %s SECOND`` / ``DATE_ADD`` 都是 MySQL 专有写法。"""
    assert db_driver.sql_now(3, db_driver.MYSQL) == "NOW(3)"
    assert db_driver.sql_now(3, db_driver.GAUSS) == "CURRENT_TIMESTAMP(3)"
    assert db_driver.sql_now(0, db_driver.GAUSS) == "CURRENT_TIMESTAMP"

    my = db_driver.sql_seconds_ago("%s", 3, db_driver.MYSQL)
    pg = db_driver.sql_seconds_ago("%s", 3, db_driver.GAUSS)
    assert my == "NOW(3) - INTERVAL %s SECOND"
    # 现场证据：make_interval → 42883；INTERVAL '1 second' 字面量 → 42601 at ")"
    assert "make_interval" not in pg
    assert "INTERVAL '1 second'" not in pg
    assert pg == "CURRENT_TIMESTAMP(3) - INTERVAL %s SECOND"

    my_d = db_driver.sql_add_days("%s", 1, db_driver.MYSQL)
    pg_d = db_driver.sql_add_days("%s", 1, db_driver.GAUSS)
    assert my_d == "DATE_ADD(%s, INTERVAL 1 DAY)"
    # M 兼容库支持 DATE_ADD（现场 dt_03 PASS）；CAST(… AS timestamp) 42601、
    # (%s + INTERVAL '1 day') 也是 42601 —— 两条都不能再回来
    assert "CAST(" not in pg_d
    assert "INTERVAL '" not in pg_d
    assert pg_d == "DATE_ADD(%s, INTERVAL 1 DAY)"
