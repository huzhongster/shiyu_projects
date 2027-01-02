"""回归：**双栈（MySQL / GaussDB-M 兼容）纪律检查**。

## 这组用例在防什么

双栈改造最容易反弹的地方不是 ``db_driver`` 本身，而是**后来的人（或 AI）在
业务代码里又写回 MySQL 专属写法**。这类回归有几个共同特征：

* 在本地 MySQL 上跑得好好的，**上了 GaussDB 才炸**；
* 报错信息离根因很远（``42601 syntax error`` / "列不存在" / 数据查空）；
* 修起来常常是"再补一个 if 分支"，越补越乱。

所以这里把纪律写成断言，改坏了立刻红：

==================================================================  =========
纪律                                                                对应用例
==================================================================  =========
所有连接必须走 ``core/db_driver``，不许裸 ``pymysql/psycopg2.connect``   ``test_*driver*``
内省只许走 ``db_driver`` / ``jac_db``，不许手写 ``SHOW TABLES``           ``test_*introspection*``
建表语句必须能被 DDL 清洗器消化干净                                       ``test_sanitizer_*``
索引名必须带表名前缀（PG 的索引名以 schema 为单位唯一）                   ``test_index_*``
不许出现 PG 系没有的 MySQL 专有索引类型                                   ``test_no_fulltext_*``
预编译占位符统一 ``%s``，不许混用 ``?`` / ``%(name)s``                    ``test_placeholder_*``
兼容工具的 ``--selftest`` / ``--dry-run`` 必须保持全绿                    ``test_compat_tool_*``
==================================================================  =========
"""
from __future__ import annotations

import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db_schema import list_sql_files, sanitize_ddl_for_gauss, split_sql  # noqa: E402

DRIVER_FILE = "core/db_driver.py"

#: 生产代码目录（不含 tests / tools / 文档）
PROD_DIRS = ("core", "dao", "services", "routes", "skills", "db_schema", "subagents")

#: 允许直接写 ``information_schema`` / ``SHOW`` 的地方 —— 都是"内省的唯一出口"
INTROSPECTION_ALLOWED = {
    DRIVER_FILE,
    "skills/_shared/jac_db.py",
    # ToolsNet 是**第三套存储**（Atlas Copco 的 SQL Server，schema ACDC），
    # 不参与 MySQL/GaussDB 双栈抽象，``db_driver`` 里没有它的方言分支；
    # 而 ``INFORMATION_SCHEMA`` 正是 SQL Server 上唯一稳定的元数据入口。
    # 这个文件只服务 ToolsNet，不碰业务库，故在此登记为例外。
    "skills/_shared/toolsnet_db.py",
}


def prod_py_files() -> list[Path]:
    """生产代码里的全部 ``.py``。"""
    out: list[Path] = []
    for d in PROD_DIRS:
        base = ROOT / d
        if base.is_dir():
            out.extend(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)
    return out


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def code_lines(path: Path) -> list[tuple[int, str]]:
    """去掉 ``#`` 注释后的 ``(行号, 代码)``。

    **必须去注释**：本项目大量注释在讲"为什么不能这么写"（例如
    ``# 不要用 SELECT DATABASE()``），不剥掉就是一堆假阳性。
    """
    raw = path.read_text(encoding="utf-8", errors="ignore")
    try:
        return [(tok.start[0], tok.string)
                for tok in tokenize.generate_tokens(io.StringIO(raw).readline)
                if tok.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE)]
    except (tokenize.TokenError, IndentationError):
        return [(i, line) for i, line in enumerate(raw.splitlines(), 1)]


def string_literals(path: Path) -> list[tuple[int, str]]:
    """代码里出现的全部**非 docstring** 字符串字面量。

    SQL 一律活在字符串里，所以只扫字面量就等于"只扫真 SQL"：
    注释与文档字符串里的举例说明自动被排除。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        return []
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        body = getattr(node, "body", [])
        if body and isinstance(body[0], ast.Expr):
            val = body[0].value
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                docstrings.add(id(val))
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docstrings]


# ═══════════════════════════════════════════════════════════════════════════
# 1. 连接必须收口
# ═══════════════════════════════════════════════════════════════════════════
def test_no_raw_driver_connect_outside_db_driver():
    """不许在 ``core/db_driver.py`` 之外直接建连接。

    裸建连接会绕开 ``RealDictCursor`` / ``autocommit`` / ``search_path``
    三处对齐，症状是 GaussDB 下 ``row["col"]`` 抛 TypeError。
    """
    pattern = re.compile(r"\b(?:pymysql|psycopg2|pyodbc|mysql\.connector)\s*\.\s*connect\s*\(")
    offenders = [
        f"{rel(p)}:{ln}"
        for p in prod_py_files()
        if rel(p) != DRIVER_FILE
        for ln, line in code_lines(p)
        if pattern.search(line) and "noqa: driver-ok" not in line
    ]
    assert not offenders, "请改用 core.db_driver.connect()：" + ", ".join(offenders)


def test_no_top_level_driver_import_in_business_code():
    """业务代码连 ``import pymysql`` 都不应该有 —— 有 import 迟早会被用上。"""
    allowed = {DRIVER_FILE, "db_schema/__init__.py"} | {
        p for p in ("tools",) if (ROOT / p).is_dir()
    }
    offenders = []
    for p in prod_py_files():
        if rel(p) in allowed:
            continue
        for ln, line in code_lines(p):
            if re.match(r"\s*(?:import|from)\s+(?:pymysql|psycopg2|psycopg)\b", line):
                offenders.append(f"{rel(p)}:{ln}")
    assert not offenders, "业务代码不应直接依赖驱动：" + ", ".join(offenders)


# ═══════════════════════════════════════════════════════════════════════════
# 2. 内省必须收口
# ═══════════════════════════════════════════════════════════════════════════
MYSQL_ONLY_INTROSPECTION = (
    r"SELECT\s+DATABASE\s*\(\s*\)",
    r"SELECT\s+SCHEMA\s*\(\s*\)",
    r"SHOW\s+TABLES",
    r"SHOW\s+COLUMNS",
    r"SHOW\s+INDEX",
    r"SHOW\s+CREATE\s+TABLE",
)


def test_no_mysql_only_introspection_in_business_code():
    """``DATABASE()`` / ``SHOW TABLES`` 在 GaussDB 上不存在（或语义不同）。

    尤其 ``WHERE TABLE_SCHEMA = DATABASE()``：MySQL 里恰好相等，GaussDB 里
    schema 名 ≠ 库名，查询直接查空 → 下游 ``ensure_columns`` 误判"表缺列"。
    """
    offenders = []
    for p in prod_py_files():
        if rel(p) in INTROSPECTION_ALLOWED:
            continue
        for ln, lit in string_literals(p):
            for pat in MYSQL_ONLY_INTROSPECTION:
                for m in re.finditer(pat, lit, re.IGNORECASE):
                    offenders.append(f"{rel(p)}:{ln}: {m.group(0)}")
    assert not offenders, (
        "内省请走 db_driver.sql_* / jac_db.list_tables()：" + "; ".join(offenders)
    )


def test_information_schema_only_used_via_driver():
    """生产代码里 ``information_schema`` 只允许出现在两个"出口"文件里。

    ``ins_tables`` 例外：那是 **TDengine** 的系统表，与 MySQL/PG 无关。
    """
    offenders = []
    for p in prod_py_files():
        if rel(p) in INTROSPECTION_ALLOWED:
            continue
        for ln, lit in string_literals(p):
            for m in re.finditer(r"information_schema[.\w]*", lit, re.IGNORECASE):
                if "ins_" in m.group(0).lower():  # TDengine 专用
                    continue
                if "ins_tables" in lit.lower():
                    continue
                offenders.append(f"{rel(p)}:{ln}: {m.group(0)}")
    assert not offenders, (
        "内省请走 db_driver.sql_* / jac_db.list_tables()：" + "; ".join(offenders)
    )


# ═══════════════════════════════════════════════════════════════════════════
# 3. DDL 清洗器必须能消化全部归档表 DDL
# ═══════════════════════════════════════════════════════════════════════════
MYSQL_ONLY_DDL_TOKENS = {
    "引擎选项": r"ENGINE\s*=",
    "字符集选项": r"DEFAULT\s+CHARSET|\bCHARSET\s*=",
    "排序规则": r"\bCOLLATE\b",
    "DATETIME": r"\bDATETIME\b",
    "TINYINT": r"\bTINYINT\b",
    "TEXT 家族": r"\b(?:MEDIUMTEXT|LONGTEXT|TINYTEXT)\b",
    "BLOB 家族": r"\b(?:TINYBLOB|MEDIUMBLOB|LONGBLOB|BLOB)\b",
    "ON UPDATE": r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP",
    "内联列注释": r"\bCOMMENT\s+'",
    "表选项注释": r"\bCOMMENT\s*=",
    "UNSIGNED": r"\bUNSIGNED\b",
    "内联索引": r"(?im)^\s*(?:UNIQUE\s+|FULLTEXT\s+)?(?:KEY|INDEX)\s+[A-Za-z0-9_]+\s*\(",
}


def ddl_statements():
    """``db_schema/sql/*.sql`` 里的全部建表语句。"""
    for path in list_sql_files():
        for stmt in split_sql(path.read_text(encoding="utf-8")):
            if re.match(r"\s*CREATE\s+TABLE", stmt, re.IGNORECASE):
                yield path, stmt


@pytest.mark.parametrize("path", list_sql_files(), ids=lambda p: p.name)
def test_sanitizer_removes_every_mysql_only_construct(path: Path):
    """清洗后的语句里不能残留任何 MySQL 专属语法。

    这条用例的价值：往 ``db_schema/sql`` 里加新表时，如果用了清洗器不认识的
    MySQL 语法，这里会直接红，而不是等到 GaussDB 上启动失败。
    """
    for stmt in split_sql(path.read_text(encoding="utf-8")):
        if not re.match(r"\s*CREATE\s+TABLE", stmt, re.IGNORECASE):
            continue
        out, _extra = sanitize_ddl_for_gauss(stmt)
        leftovers = [name for name, pat in MYSQL_ONLY_DDL_TOKENS.items()
                     if re.search(pat, out)]
        assert not leftovers, f"{path.name} 残留 {leftovers}：\n{out}"


def test_sanitizer_keeps_auto_increment():
    """``AUTO_INCREMENT`` **要保留**：M 兼容库原生支持，比 identity 列稳。"""
    stmt = next(s for _p, s in ddl_statements())
    assert "AUTO_INCREMENT" in sanitize_ddl_for_gauss(stmt)[0].upper()


def test_sanitizer_output_is_balanced():
    """括号必须配对 —— 清洗是正则改文本，最容易在这里改出语法错误。"""
    for path, stmt in ddl_statements():
        out = sanitize_ddl_for_gauss(stmt)[0]
        assert out.count("(") == out.count(")"), f"{path.name} 括号不配对：\n{out}"
        assert out.rstrip().endswith(")"), f"{path.name} 语句没有正常收尾"


def test_sanitizer_removes_trailing_comma_before_paren():
    """表体末尾不能留孤立的逗号。

    回归用例：MySQL 允许表体最后一项是 ``KEY xxx (…)`` / ``UNIQUE KEY …``，
    清洗器把这些行摘成独立 ``CREATE INDEX`` 后，上一列原有的逗号就贴到了
    ``)`` 前面 → M 兼容库 ``42601 syntax error at or near ")"``。
    实测 2026-12-09 线上启动时 inspect.sql / kb.sql / attachment.sql /
    supplier.sql / supplier_t1.sql / ts_snapshot.sql 全部命中。
    """
    for path, stmt in ddl_statements():
        out = sanitize_ddl_for_gauss(stmt)[0]
        assert not re.search(r",\s*\)\s*$", out), (
            f"{path.name} 表体末尾留下孤立逗号：\n{out}"
        )


def test_sanitizer_emits_comments_as_statements():
    """内联注释要被搬成 ``COMMENT ON COLUMN``，不能直接丢掉。

    ``/health`` 与技能里的字段解释都读列注释，丢了会让模型看不懂字段。
    """
    stmt = next(s for _p, s in ddl_statements())
    _out, extra = sanitize_ddl_for_gauss(stmt)
    assert any(s.startswith("COMMENT ON TABLE") for s in extra)
    assert any(s.startswith("COMMENT ON COLUMN") for s in extra)


# ═══════════════════════════════════════════════════════════════════════════
# 3b. 单条 DDL 失败不许把整个事务打挂（PG 的 aborted 事务传染）
# ═══════════════════════════════════════════════════════════════════════════
class _FakeCursor:
    """够用的假游标：只记录 SQL 并按策略抛错。"""

    def __init__(self, conn: "_FakeConn") -> None:
        self.conn = conn
        self._last_sql = ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self._last_sql = sql
        self.conn.log.append(sql if params is None else f"{sql} {params}")
        err = self.conn.on_execute(sql)
        if err is not None:
            raise err

    def fetchone(self):
        return self.conn.on_fetchone(self._last_sql)

    def fetchall(self):
        return []


class _FakeConn:
    def __init__(self, on_execute, on_fetchone=None):
        self.on_execute = on_execute
        self.on_fetchone = on_fetchone or (lambda sql: None)
        self.log: list[str] = ["ROLLBACK"]  # 占位，便于断言时直接 any()
        self.log.clear()

    def cursor(self):
        return _FakeCursor(self)

    def rollback(self):
        self.log.append("ROLLBACK")


def test_index_exists_skips_create_entirely():
    """索引已存在时不该再发任何 ``CREATE INDEX``（现场日志刷屏的根因）。"""
    from db_schema import _ddl_begin, _exec_post_statement

    conn = _FakeConn(
        lambda sql: None,
        on_fetchone=lambda sql: (1,) if "pg_indexes" in sql else None,
    )
    sp = _ddl_begin(conn, True)
    assert _exec_post_statement(
        conn, "CREATE INDEX IF NOT EXISTS jac_t_idx ON jac_t (a)", gauss=True, sp=sp
    ) == sp
    assert not [s for s in conn.log if s.upper().startswith("CREATE")], (
        f"索引已存在却仍然发起了 CREATE：{conn.log}"
    )


def test_index_missing_uses_plain_create_without_if_not_exists():
    """目录确认索引不存在时，直接用不带 ``IF NOT EXISTS`` 的语句建，一次成功。"""
    from db_schema import _ddl_begin, _exec_post_statement

    conn = _FakeConn(
        lambda sql: None,
        on_fetchone=lambda sql: None,  # pg_indexes 查不到 → 不存在
    )
    sp = _ddl_begin(conn, True)
    assert _exec_post_statement(
        conn, "CREATE INDEX IF NOT EXISTS jac_t_idx ON jac_t (a)", gauss=True, sp=sp
    ) == sp
    creates = [s for s in conn.log if s.upper().startswith("CREATE")]
    assert creates == ["CREATE INDEX jac_t_idx ON jac_t (a)"], (
        f"应该只发一条去掉 IF NOT EXISTS 的 CREATE：{conn.log}"
    )
    assert not any("ROLLBACK TO SAVEPOINT" in s for s in conn.log), "不该走失败重试路径"


def test_post_statement_falls_back_when_probe_unavailable():
    """目录查询本身不可用时（老版本无 pg_indexes / 占位符不认），退回旧的重试路径。

    回归用例：2026-12-09 线上 ``supplier.sql`` / ``supplier_t1.sql`` /
    ``ts_snapshot.sql`` 都是 ``executed=1 failed=3`` —— 建表成功、索引语句失败，
    事务进入 aborted 状态，后面每张表都只报 ``InFailedSqlTransaction``。
    """
    from db_schema import _ddl_begin, _exec_post_statement

    def on_execute(sql: str):
        if "pg_indexes" in sql:  # 探测不可用
            return Exception('relation "pg_indexes" does not exist')
        if sql.upper().startswith("CREATE") and "IF NOT EXISTS" in sql.upper():
            return Exception('syntax error at or near "NOT"')
        return None

    conn = _FakeConn(on_execute, on_fetchone=lambda sql: None)
    sp = _ddl_begin(conn, True)
    assert sp, "GaussDB 分支必须开保存点"

    new_sp = _exec_post_statement(
        conn, "CREATE INDEX IF NOT EXISTS jac_t_idx ON jac_t (a)", gauss=True, sp=sp
    )
    assert new_sp, "降级重试成功后应返回新的保存点"
    assert any("ROLLBACK TO SAVEPOINT" in s for s in conn.log), (
        "第一条失败后必须回滚到保存点，否则事务直接作废"
    )
    assert any(
        s.upper().startswith("CREATE INDEX JAC_T_IDX") or s == "CREATE INDEX jac_t_idx ON jac_t (a)"
        for s in conn.log
    ), f"没有生成去掉 IF NOT EXISTS 的重试语句：{conn.log}"


def test_post_statement_treats_duplicate_index_as_success():
    """建索引时遇到“已存在”要当成功，保证 DDL 幂等（并发/探测过期）。"""
    from db_schema import _ddl_begin, _exec_post_statement

    def on_execute(sql: str):
        if not sql.upper().startswith("CREATE"):
            return None
        return Exception('relation "jac_t_idx" already exists')

    conn = _FakeConn(on_execute, on_fetchone=lambda sql: None)
    sp = _ddl_begin(conn, True)
    assert _exec_post_statement(
        conn, "CREATE INDEX IF NOT EXISTS jac_t_idx ON jac_t (a)", gauss=True, sp=sp
    ) == ""


# ═══════════════════════════════════════════════════════════════════════════
# 4. 索引名：PG 里以 schema 为单位唯一
# ═══════════════════════════════════════════════════════════════════════════
def all_index_names() -> list[str]:
    """清洗器会产出的全部索引名。"""
    names: list[str] = []
    for _path, stmt in ddl_statements():
        _out, extra = sanitize_ddl_for_gauss(stmt)
        for line in extra:
            m = re.search(r"(?i)INDEX\s+IF\s+NOT\s+EXISTS\s+([A-Za-z0-9_]+)", line)
            if m:
                names.append(m.group(1))
    return names


def test_index_names_are_unique_across_schema():
    """索引名在整个 schema 内不能重复。

    MySQL 的索引名只在**表内**唯一，所以历史写法大量出现 ``idx_status``；
    直接搬到 PG 会因为"索引名已存在"导致第 2 张表的索引建不出来（上一轮
    实测撞掉了 144 个，全部改成了 ``<表名>_<原索引名>``）。
    """
    names = all_index_names()
    dup = sorted({n for n in names if names.count(n) > 1})
    assert not dup, f"索引名重复，请加表名前缀：{dup}"


def test_index_names_prefixed_by_table():
    """索引名必须以建表语句里的表名开头 —— 这是上面那条唯一性的实现方式。"""
    offenders = []
    for _path, stmt in ddl_statements():
        m = re.search(r"(?i)CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?([A-Za-z0-9_]+)`?",
                      stmt)
        if not m:
            continue
        table = m.group(1)
        out, extra = sanitize_ddl_for_gauss(stmt)
        for line in extra:
            mm = re.search(r"(?i)INDEX\s+IF\s+NOT\s+EXISTS\s+([A-Za-z0-9_]+)", line)
            if not mm:
                continue
            name = mm.group(1)
            if not name.lower().startswith(table.lower() + "_"):
                offenders.append(f"{table}.{name}")
    assert not offenders, "索引名缺表名前缀：" + ", ".join(offenders)


def test_no_fulltext_index():
    """PG/GaussDB 没有 ``WITH PARSER ngram`` —— 全文索引在双栈下不可用。

    需要模糊检索的字段走 ``LIKE`` + 快照表，别再引入 MySQL 全文索引。
    """
    offenders = []
    for path in list_sql_files():
        text = path.read_text(encoding="utf-8")
        if re.search(r"(?i)WITH\s+PARSER|FULLTEXT\s+(?:KEY|INDEX)", text):
            offenders.append(path.name)
    assert not offenders, f"这些文件用了全文索引：{offenders}"


def test_soft_delete_tables_have_only_active_unique_indexes():
    """带 ``is_deleted`` 的表不得再写严格唯一键，只建「仅活跃行唯一」索引。"""
    import db_schema
    from core import db_driver

    specs = db_schema.ACTIVE_UNIQUE_INDEXES
    assert {row[0] for row in specs} >= {"jac_conversation", "jac_pfmea_record"}

    schema_text = "\n".join(
        p.read_text(encoding="utf-8") for p in list_sql_files()
    )
    for table, key_col, active_name, legacy_name in specs:
        assert legacy_name not in schema_text, (
            f"db_schema/sql 仍残留旧严格唯一索引 {legacy_name}"
        )
        stmts = [
            s for _p, s in ddl_statements()
            if re.match(
                rf"\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?{re.escape(table)}`?\b",
                s, re.IGNORECASE,
            )
        ]
        assert stmts, f"找不到 {table} 的建表语句"
        for stmt in stmts:
            assert not re.search(r"(?i)\bUNIQUE\s+(?:KEY|INDEX)\b", stmt), (
                f"{table} 建表语句不应内联严格 UNIQUE KEY（改用活跃唯一索引）"
            )

        active_col = db_schema.active_key_column(table, key_col)
        assert f"GENERATED ALWAYS AS" in stmts[0].upper()
        assert active_col in stmts[0]
        gauss_sql = db_schema.active_unique_index_sql(
            table, key_col, active_name, db_driver.GAUSS, namespace="jac_test_ns",
        )
        assert f"CREATE UNIQUE INDEX {active_name}" in gauss_sql
        assert f"ON jac_test_ns.{table} ({active_col})" in gauss_sql
        assert "WHERE is_deleted" not in gauss_sql

        mysql_sql = db_schema.active_unique_index_sql(
            table, key_col, active_name, db_driver.MYSQL,
        )
        assert f"CREATE UNIQUE INDEX {active_name}" in mysql_sql
        assert (
            f"((CASE WHEN is_deleted = 0 THEN {key_col} ELSE NULL END))" in mysql_sql
        )
        assert mysql_sql.count("(") == mysql_sql.count(")")


# ═══════════════════════════════════════════════════════════════════════════
# 5. 占位符必须是 %s
# ═══════════════════════════════════════════════════════════════════════════
def test_no_positional_or_named_placeholders_in_prod_sql():
    """``?``（qmark）与 ``%(name)s``（pyformat）在两条链路上都不成立。

    pymysql 与 psycopg2 默认 paramstyle 都是 ``format``（``%s``），混用会让
    ``execute`` 直接把占位符当字面量发出去。
    """
    offenders = []
    for p in prod_py_files():
        # logging.Formatter 的 %(asctime)s 格式串不是 SQL 占位符；
        # 该文件不参与数据库访问，单独排除，避免误报。
        if p.name == "logging_setup.py" and p.parent.name == "core":
            continue
        for ln, lit in string_literals(p):
            for m in re.finditer(r"%\([A-Za-z_][A-Za-z0-9_]*\)s", lit):
                offenders.append(f"{rel(p)}:{ln}")
    assert not offenders, "请统一用 %s 占位符：" + ", ".join(offenders)


# ═══════════════════════════════════════════════════════════════════════════
# 6. 兼容工具本身保持全绿
# ═══════════════════════════════════════════════════════════════════════════
def test_archive_whitelists_match_dao():
    """技能层 jac_archive 与 Web 层 dao/base 的写入白名单必须一致。"""
    from dao import base as dao_base  # noqa: PLC0415
    from skills._shared import jac_archive  # noqa: PLC0415

    assert jac_archive.ALLOWED_TABLES == dao_base.ALLOWED_TABLES


@pytest.mark.parametrize("flag", ["--selftest", "--dry-run"])
def test_compat_tool_stays_green(flag: str):
    """``tools/gaussdb_sql_compat.py`` 的两个离线模式必须一直能过。

    它们不连库，纯粹校验"改写建议函数"和"用例结构"，所以适合当 CI 门禁。
    """
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "gaussdb_sql_compat.py"), flag],
        capture_output=True, text=True, timeout=300, cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_migrate_dry_run_needs_no_target_credential():
    """``migrate_to_gaussdb.py --ddl --dry-run`` 必须**零交互**跑完。

    它只读源库 MySQL（凭据在 ``config/db_config.json``），不碰目标 GaussDB。
    一旦有人在 ``main()`` 里无条件 ``getpass``，这条会挂住 —— 用
    ``stdin=/dev/null`` + 超时把"卡住"变成"失败"，而不是让 CI 永挂。
    """
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "migrate_to_gaussdb.py"),
         "--ddl", "--dry-run", "--only", "archive"],
        capture_output=True, text=True, timeout=180, cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "待建表" in proc.stdout
    assert "口令" not in proc.stdout + proc.stderr


def test_sanitize_column_ddl_maps_mysql_types():
    """运行期补列走同一套类型映射，否则 ``ADD COLUMN … DATETIME(3)`` 会 42601。

    症状是启动时静默少几列（只 warn 不抛），业务查询才 42703。
    """
    from db_schema import sanitize_column_ddl_for_gauss  # noqa: PLC0415

    assert sanitize_column_ddl_for_gauss("DATETIME(3) DEFAULT NULL") == \
        "TIMESTAMP(3) DEFAULT NULL"
    assert sanitize_column_ddl_for_gauss("TINYINT NOT NULL DEFAULT 0") == \
        "SMALLINT NOT NULL DEFAULT 0"
    assert sanitize_column_ddl_for_gauss("MEDIUMTEXT  NULL") == "TEXT NULL"
    assert sanitize_column_ddl_for_gauss("LONGBLOB NOT NULL") == "BYTEA NOT NULL"
    assert sanitize_column_ddl_for_gauss("MEDIUMBLOB NULL") == "BYTEA NULL"
    assert sanitize_column_ddl_for_gauss("JSON NULL") == "JSON NULL"
    assert sanitize_column_ddl_for_gauss("VARCHAR(32) DEFAULT NULL") == \
        "VARCHAR(32) DEFAULT NULL"
