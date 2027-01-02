"""防回退闸门：**现场已确认不兼容的写法**不允许再出现在业务代码里。

## 为什么单独一个文件

`tools/gaussdb_sql_compat.py` 的 8 条 ``expect="FAIL"`` 用例只能证明"这些写法在
生产 M 兼容库上会报错"，但它们**跑不在这里**（没有生产库连接）。于是很容易
发生这种情况：某天有人觉得 ``INTERVAL %s SECOND`` 不够"标准"，改回
``(%s * INTERVAL '1 second')`` —— 本地 MySQL、单测全绿，生产 42601。

这个文件用**静态扫描**把这条线钉死：谁把已确认不兼容的写法改回来，CI 直接红，
并且报错信息里直接给出生产库的原始报错码。

## 现场证据（2026-12-09，生产 ``10.120.35.2:8000``，M 兼容库）

========================================  ==================================
写法                                       报错
========================================  ==================================
``make_interval(secs => %s)``             ``42883`` Function does not exist
``CAST(%s AS timestamp)``                 ``42601`` syntax error at "timestamp"
``(%s * INTERVAL '1 second')``            ``42601`` syntax error at ")"
``(%s + INTERVAL '1 day')``               ``42601`` syntax error at ")"
``string_agg(DISTINCT x, ',')``           ``42601`` syntax error at ")"
``ALTER COLUMN … RESTART WITH n``         ``42601`` syntax error at "RESTART"
``ALTER SEQUENCE … RESTART WITH n``       ``0A000`` only supports MAXVALUE…
``setval(pg_get_serial_sequence(…))``     ``0A000`` cannot change sequence…
========================================  ==================================

正确写法只有一处入口：``core/db_driver.py`` 的 ``sql_now()`` /
``sql_seconds_ago()`` / ``sql_add_days()``；自增重置走
``ALTER TABLE … AUTO_INCREMENT = n``。
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 业务代码所在目录（tools/ 是测评与迁移脚本，允许出现"反例"语句；
# tests/ 里也允许，因为用例本身要断言报错）
SCANNED_DIRS = ("core", "services", "dao", "routes", "db_schema", "skills")


def _iter_py_files():
    for name in SCANNED_DIRS:
        base = ROOT / name
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            yield path


def _code_lines(path: Path) -> list[tuple[int, str]]:
    """返回 ``(行号, 源码行)``，已剔除 docstring 与 `#` 注释行。

    现场证据本身就写在 docstring 里（例如 ``INTERVAL '1 second'`` → 42601），
    不剔除就会把"文档"误判成"违规代码"。
    """
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    try:
        tree = ast.parse(text)
    except SyntaxError:  # pragma: no cover - 语法都过不了，别处会先红
        return list(enumerate(lines, 1))

    doc_rows: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        body = getattr(node, "body", None) or []
        if not body:
            continue
        first = body[0]
        value = getattr(first, "value", None)
        if isinstance(first, ast.Expr) and isinstance(value, ast.Constant) and isinstance(value.value, str):
            doc_rows.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))

    return [
        (i, line)
        for i, line in enumerate(lines, 1)
        if i not in doc_rows and not line.lstrip().startswith("#")
    ]


# (正则, 生产报错码, 正确写法)
FORBIDDEN = [
    (re.compile(r"\bmake_interval\s*\(", re.I), "42883", "INTERVAL <expr> SECOND"),
    (
        re.compile(r"\bINTERVAL\s*'[^']*'", re.I),
        "42601 at \")\"",
        "INTERVAL <expr> <unit>（MySQL 文法，单位是关键字不是字符串）",
    ),
    (
        re.compile(r"\bAS\s+timestamp\s*\)", re.I),
        "42601 at \"timestamp\"",
        "去掉 CAST，直接传字符串",
    ),
    (
        re.compile(r"\bstring_agg\s*\(\s*DISTINCT", re.I),
        "42601 at \")\"",
        "GROUP_CONCAT(DISTINCT x ORDER BY x)",
    ),
    (
        re.compile(r"\bALTER\s+SEQUENCE\b.*\bRESTART\b", re.I),
        "0A000",
        "ALTER TABLE … AUTO_INCREMENT = n",
    ),
    (re.compile(r"\bsetval\s*\(", re.I), "0A000", "ALTER TABLE … AUTO_INCREMENT = n"),
    (
        # COUNT/SUM(DISTINCT a, b) 是 MySQL 扩展，PG 系内核只收单列 DISTINCT。
        # 括号里用 [^(),]* 是为了放过 COUNT(DISTINCT CONCAT(a, '|', b)) ——
        # 那正是正确的替代写法，中间的 "(" 让它不匹配。
        re.compile(r"\b(?:COUNT|SUM|AVG|MIN|MAX)\s*\(\s*DISTINCT\s+[^(),]*\s*,", re.I),
        "42809/42601",
        "COUNT(DISTINCT CONCAT(a, '|', b))",
    ),
]


def _violations(path: Path) -> list[str]:
    """扫一个文件，返回违规描述（空列表 = 干净）。"""
    try:
        rel = path.relative_to(ROOT)
    except ValueError:  # tmp 里的临时文件
        rel = path
    body = path.read_text(encoding="utf-8")
    found: list[str] = []
    for lineno, line in _code_lines(path):
        for pattern, err, fix in FORBIDDEN:
            if not pattern.search(line):
                continue
            # 严重度聚合是**候选重试**：GROUP_CONCAT 优先，string_agg 兜底。
            # 只要同一文件里 GROUP_CONCAT 出现在前面，就认定是兜底候选。
            if pattern.pattern.startswith(r"\bstring_agg"):
                head = body.split(line, 1)[0].upper()
                if "GROUP_CONCAT" in head:
                    continue
            found.append(f"{rel}:{lineno} → {line.strip()}  （生产 {err}，改用 {fix}）")
    return found


def test_no_regression_to_production_incompatible_sql():
    """业务代码里不能出现任何"现场实测报错"的写法。"""
    violations: list[str] = []
    for path in _iter_py_files():
        violations.extend(_violations(path))
    assert not violations, "已确认不兼容的写法回来了：\n" + "\n".join(violations)


def test_guard_itself_detects_planted_violation(tmp_path: Path):
    """自检：闸门不是"永远绿"的空壳。

    docstring 里的证据应被忽略，真实代码行里的禁用写法必须被抓到。
    """
    path = tmp_path / "planted.py"
    path.write_text(
        '"""这里讨论 INTERVAL \'1 day\' → 42601，属文档，不算违规。"""\n'
        "def f():\n"
        '    return "SELECT 1 WHERE d > NOW() - (60 * INTERVAL \'1 second\')"\n',
        encoding="utf-8",
    )
    found = _violations(path)
    assert len(found) == 1, found
    assert "42601" in found[0]


def test_no_direct_lastrowid_outside_db_driver():
    """``cur.lastrowid`` 只能出现在 ``core/db_driver.py`` 里。

    GaussDB 的游标没有 lastrowid（PG 协议用 ``RETURNING``），写了不会抛错，
    只会静默拿到 0：insert 成功、主键为 0、前端按 id 查不到数据。这条坑只能
    靠静态扫描守住 —— 现场运行期根本不会有异常日志。
    """
    bad: list[str] = []
    for path in _iter_py_files():
        if path.relative_to(ROOT) == Path("core/db_driver.py"):
            continue
        for lineno, line in _code_lines(path):
            if "lastrowid" in line:
                bad.append(f"{path.relative_to(ROOT)}:{lineno} → {line.strip()}")
    assert not bad, (
        "业务代码不能用 cur.lastrowid（GaussDB 上恒为 0），"
        "改用 db_driver.insert_id() / insert_returning()：\n" + "\n".join(bad)
    )


def test_new_autoinc_reset_uses_auto_increment_first():
    """自增重置必须先用 `ALTER TABLE … AUTO_INCREMENT = n`（现场唯一可用）。

    只看**代码行**（docstring 里大段讨论过这两种备选，按位置找会误判）。
    """
    names = ("migrate_to_gaussdb.py", "load_dump_to_gaussdb.py")
    checked = 0
    for name in names:
        path = ROOT / "tools" / name
        if not path.exists():
            continue
        checked += 1
        code = _code_lines(path)

        def first(needle: str) -> int:
            for lineno, line in code:
                if needle in line:
                    return lineno
            return 0

        auto = first("AUTO_INCREMENT =")
        assert auto > 0, f"{name} 丢掉 AUTO_INCREMENT = 兜底路径"
        for needle, err in (("ALTER SEQUENCE", "0A000"), ("setval(", "0A000")):
            other = first(needle)
            if other:
                assert auto < other, (
                    f"{name} 把 {needle}（{err}）排在 AUTO_INCREMENT 之前——"
                    "现场唯一可用的是表选项"
                )
    assert checked, "迁移脚本不见了"
