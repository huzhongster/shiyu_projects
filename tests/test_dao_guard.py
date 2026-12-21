# -*- coding: utf-8 -*-
"""tests/test_dao_guard.py —— 归档库写白名单（不连库，纯正则单元）。

## 背景

``dao/base.py`` 是唯一能写 MySQL 的地方：MES 业务库（``jac_poc_mes``）对服务
**只读**，服务只能往 ``jac_agent`` 里那 17 张归档表写。白名单 ``ALLOWED_TABLES``
就是这套隔离的唯一技术保证，所以它本身必须被测试。

## 被修的缺陷

旧实现：

```python
m = _WRITE_TARGET.match(sql or "")
if not m:
    return          # 非写语句（或 CTE 等复杂形态）交由调用方负责
```

"不匹配就放行"意味着只要把 SQL 写成正则认不出的形态，白名单就被绕过：

* ``DROP TABLE mes_paint_param_result`` —— 直接抹掉 23 万条涂装参数记录
* ``TRUNCATE mes_vehicle``
* ``WITH t AS (SELECT 1) DELETE FROM mes_vehicle`` —— 开头永远是 ``WITH``
* ``CALL some_proc()``

这四条在旧实现下**全部通过**。现在改成"默认拒绝"的三层判定。
"""
from __future__ import annotations

import pytest

from dao import base as dao_base


DENIED = [
    # DDL / 无目标表可查
    "DROP TABLE mes_paint_param_result",
    "  drop table if exists mes_vehicle",
    "TRUNCATE mes_vehicle",
    "ALTER TABLE mes_vehicle ADD COLUMN x INT",
    "CREATE TABLE evil (id INT)",
    "RENAME TABLE jac_report TO jac_report_bak",
    "GRANT ALL ON *.* TO 'x'@'%'",
    "CALL sp_flush_all()",
    "LOAD DATA INFILE '/tmp/x' INTO TABLE mes_vehicle",
    "SELECT * FROM mes_vehicle INTO OUTFILE '/tmp/x'",
    # CTE 形态的写
    "WITH t AS (SELECT 1) DELETE FROM mes_vehicle",
    "WITH t AS (SELECT 1) INSERT INTO mes_vehicle (vin) SELECT 1",
    # 普通写但目标在 MES 业务库（不在白名单）
    "INSERT INTO mes_paint_param_result (vin) VALUES ('X')",
    "UPDATE mes_vehicle SET color = 'RED'",
    "DELETE FROM mes_vehicle WHERE 1 = 1",
]

ALLOWED = [
    # 白名单内的 DML
    "INSERT INTO jac_rectify_ticket (ticket_id) VALUES ('T1')",
    "insert into `jac_alarm_event` (id) values (1)",
    "REPLACE INTO jac_alarm_ack (id) VALUES (1)",
    "UPDATE jac_rectify_ticket SET status = 'closed' WHERE ticket_id = 'T1'",
    "DELETE FROM jac_spc_violation WHERE id = 1",
    "INSERT INTO jac_kb_chunk (id) VALUES (1) ON DUPLICATE KEY UPDATE id = 1",
    # CTE 写法但目标是白名单表
    "WITH t AS (SELECT 1) DELETE FROM jac_evidence WHERE id IN (SELECT * FROM t)",
    # 纯读
    "SELECT COUNT(*) AS n FROM mes_paint_param_result",
    "WITH a AS (SELECT 1) SELECT * FROM a",
]


@pytest.mark.parametrize("sql", DENIED)
def test_denied(sql: str) -> None:
    with pytest.raises(dao_base.ArchiveWriteDenied):
        dao_base._guard_write(sql)


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed(sql: str) -> None:
    dao_base._guard_write(sql)  # 不抛即通过


def test_guard_runs_before_connect(monkeypatch) -> None:
    """守卫必须在**连库之前**生效：拦下来的语句不能留下任何连接尝试。"""
    called = {"n": 0}

    def boom(*a, **k):  # pragma: no cover - 只用来证明没被调用
        called["n"] += 1
        raise AssertionError("不该建立连接")

    monkeypatch.setattr(dao_base, "connect", boom)
    with pytest.raises(dao_base.ArchiveWriteDenied):
        dao_base.execute("DROP TABLE mes_vehicle")
    assert called["n"] == 0


def test_assert_table_rejects_bad_identifier() -> None:
    with pytest.raises(ValueError):
        dao_base.assert_table("jac_report; DROP TABLE x")
