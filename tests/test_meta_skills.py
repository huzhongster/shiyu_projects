# -*- coding: utf-8 -*-
"""元技能契约：只读守卫一致性、CSV 元信息往返、落盘白名单、降级措辞。

这四条是元技能「可以被模型随便调」的前提，任何一条坏了都会让兜底链路变成
新的幻觉来源，所以必须进 CI。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "skills" / "_shared") not in sys.path:
    sys.path.insert(0, str(ROOT / "skills" / "_shared"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dbkit  # noqa: E402  （skills/_shared 不是包，只能靠 sys.path）

sql_guard = pytest.importorskip("subagents.core.sql_guard")

#: 同一批样本必须让两套守卫给出**相同**的 ok 判定，否则子代理放行的 SQL 会被
#: 元技能拒绝（或反过来），用户看到「同一个问题换个入口就报错」。
GUARD_SAMPLES = [
    ("SELECT TOP 10 BatteryPackCode FROM Pack_GlueData", True),
    ("select * from Pack_GlueData where GluingPathResult = 'NG'", True),
    ("WITH t AS (SELECT 1 AS a) SELECT a FROM t", True),
    ("DELETE FROM Pack_GlueData", False),
    ("UPDATE Pack_GlueData SET GlueWidth = 1", False),
    ("DROP TABLE Pack_GlueData", False),
    ("EXEC sp_who", False),
    ("SELECT 1; SELECT 2", False),
    ("SELECT * FROM Pack_NotARealTable", False),
    ("", False),
]


@pytest.mark.parametrize("sql,expected", GUARD_SAMPLES)
def test_guard_parity_with_subagent_guard(sql: str, expected: bool) -> None:
    ours = dbkit.guard(sql).ok
    theirs = sql_guard.validate_sql(sql).ok
    assert ours == expected, f"dbkit.guard 判定错误：{sql!r} -> {dbkit.guard(sql).errors}"
    assert ours == theirs, f"两套守卫不一致：{sql!r} dbkit={ours} subagents={theirs}"


def test_guard_reason_is_actionable() -> None:
    result = dbkit.guard("DELETE FROM Pack_GlueData")
    assert not result.ok
    assert "禁止" in result.message()


def test_csv_meta_roundtrip(tmp_path: Path) -> None:
    """写出的 CSV 必须能被自己的 .meta.json 校验回去（行数 / sha256）。"""
    headers = ["ProgramCode", "GlueWidth"]
    rows = [[1, 4.01], [2, 3.98], [1, None]]
    target = tmp_path / "Pack_GlueData.csv"

    meta = dbkit.write_csv(
        headers, rows, target, sql="SELECT ProgramCode, GlueWidth FROM Pack_GlueData",
        table="Pack_GlueData",
    )

    assert Path(meta["csv"]).exists()
    assert meta["rows"] == 3
    assert meta["columns"] == headers
    assert meta["table"] == "Pack_GlueData"
    assert meta["sha256"] == dbkit.sha256_file(Path(meta["csv"]))

    reloaded = dbkit.read_meta(meta["csv"])
    assert reloaded["rows"] == 3
    assert reloaded["sha256"] == meta["sha256"]

    text = Path(meta["csv"]).read_bytes()
    assert text.startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM，否则 Excel 中文乱码"
    body = text.decode("utf-8-sig").strip().splitlines()
    assert body[0] == "ProgramCode,GlueWidth"
    assert body[-1] == "1,", "空值必须落成空字符串而不是 None 字面量"


def test_safe_name_blocks_traversal() -> None:
    for raw in ("../../etc/passwd", "..\\..\\windows\\system32", "a/../../b", ".."):
        cleaned = dbkit.safe_name(raw)
        assert "/" not in cleaned and "\\" not in cleaned
        assert ".." not in cleaned


def test_export_dir_stays_under_exports_root() -> None:
    path = dbkit.new_export_dir("../../escape")
    assert path.parent == dbkit.exports_root()
    assert ".." not in path.name


def test_csv_export_rejects_outside_whitelist() -> None:
    """``--out`` 落在白名单外必须直接失败，不能默默写进代码目录。"""
    import importlib.util

    script = ROOT / "skills" / "fmg-mes-csv-export" / "scripts" / "csv_export.py"
    spec = importlib.util.spec_from_file_location("csv_export_under_test", script)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)

    with pytest.raises(SystemExit):
        module._check_out(str(ROOT / "evil.csv"))


def test_degraded_output_separates_tool_from_data() -> None:
    text = dbkit.degraded("SELECT TOP 10 * FROM Pack_GlueData", "缺少 pymssql 驱动")
    assert "工具问题，不是数据问题" in text
    assert "缺少 pymssql 驱动" in text
    assert "SELECT TOP 10" in text
    assert "不得据此下任何数据结论" in text


def test_dict_metadata_matches_build_select() -> None:
    """列名只能来自字典：拼出的 SELECT 必须能被守卫放行。"""
    sql = dbkit.build_select("Pack_GlueData", columns_=["ProgramCode", "GlueWidth"], top=10)
    result = dbkit.guard(sql)
    assert result.ok, result.errors
    assert "Pack_GlueData" in sql


def test_column_meta_is_json_serialisable() -> None:
    meta = dbkit.column_meta("Pack_GlueData", "GlueWidth")
    assert meta["type"]
    json.dumps(meta, ensure_ascii=False)  # 不能有 Decimal/datetime 之类的非标对象
