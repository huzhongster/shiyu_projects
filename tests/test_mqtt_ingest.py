# -*- coding: utf-8 -*-
"""``poc_demo_data/mqtt_to_tdengine.py`` 的离线回归测试。

**不连 broker、不连 TDengine**：所有 SQL 都发给一个记账用的假客户端，
所以这份用例在 CI 里可以无条件跑（不需要 ``-m slow``）。

覆盖的坑（都踩过）：

* 宽表合并 —— 同 ``(子表, ts)`` 的多个测点必须合并成一行，否则后写的把先写的清成 NULL；
* 零值保留 —— ``value == 0`` 只计数、绝不过滤（设计文档 §8.5）；
* 多表 INSERT 语法 —— TDengine 只在第一张表前写 ``INTO``，重复写直接 534；
* 失败隔离收敛 —— 拆分重试必须能在单表失败时停住，不能无限递归；
* 注册表命中 —— 必须按 ``physical_key`` 复用子表名，不能长出 ``_2``。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest

from poc_demo_data import mqtt_to_tdengine as m

# ── 现场抓到的报文（poc_demo_data/real_data/real_data.txt，速度传感器 @2Hz）──
REAL_PAYLOAD = {
    "version": "1.0",
    "data": [
        {
            "psid": "objectresult",
            "processDataUnit": "rpm",
            "sourcePath": (
                "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE03 / 超滤循环泵1 "
                "/ 转速 / objectresult"
            ),
            "values": [
                {"timestamp": 1796203727231, "value": 1428.0},
                {"timestamp": 1796203727328, "value": 1428.0},
                {"timestamp": 1796203727808, "value": 1428.0},
            ],
        }
    ],
}

BASE = "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE03 / 超滤循环泵1"


def make_payload(param: str, value: float, ts: int = 1796203730000, unit: str = "") -> dict:
    return {
        "version": "1.0",
        "data": [
            {
                "psid": "objectresult",
                "processDataUnit": unit,
                "sourcePath": "%s / %s / objectresult" % (BASE, param),
                "values": [{"timestamp": ts, "value": value}],
            }
        ],
    }


# ══════════════════════════════════════════════════════════════════════════
# 假 TDengine 客户端
# ══════════════════════════════════════════════════════════════════════════
class FakeClient:
    """只记账、不联网的 ``TdClient`` 替身。

    ``failer(sql) -> code``：返回非 0 表示这条语句"失败"，用来测失败隔离。
    """

    def __init__(self, failer=None) -> None:
        self.sqls: list[str] = []
        self.dry_run = False
        self.sent = 0
        self.failed = 0
        self.failer = failer

    def post(self, sql: str):
        self.sqls.append(sql)
        self.sent += 1
        code = self.failer(sql) if self.failer else 0
        if code:
            self.failed += 1
            return code, 0, [], "boom"
        return 0, 0, [], ""

    # 便捷断言
    def inserts(self) -> list[str]:
        return [s for s in self.sqls if s.startswith("INSERT INTO ")]

    def creates(self) -> list[str]:
        return [s for s in self.sqls if s.startswith("CREATE TABLE ")]


@pytest.fixture()
def registry() -> m.Registry:
    return m.Registry(m.REGISTRY_PATH)


@pytest.fixture()
def engine(monkeypatch, tmp_path):
    """搭一套 Ingestor（假客户端 + 真注册表 + 必成功的 Bootstrap）。"""
    monkeypatch.setattr(m.time, "sleep", lambda _s: None)

    def build(client=None, strict=False, **ingestor_kwargs):
        client = client or FakeClient()
        reg = m.Registry(m.REGISTRY_PATH, strict=strict)
        stats = m.Stats()
        boot = m.Bootstrap(client, "paint_ts")
        boot.run()
        ing = m.Ingestor(client, boot, reg, stats,
                         dead_letter=str(tmp_path / "dead_letter.jsonl"),
                         **ingestor_kwargs)
        return client, boot, reg, stats, ing

    return build


# ══════════════════════════════════════════════════════════════════════════
# 1. 报文解码
# ══════════════════════════════════════════════════════════════════════════
def test_decode_payload_utf8():
    text, ok = m.decode_payload('{"a":1}'.encode("utf-8"))
    assert ok and text == '{"a":1}'


def test_decode_payload_gb18030_fallback():
    raw = "江淮".encode("gb18030")
    text, ok = m.decode_payload(raw)
    assert ok
    # gb18030 与 utf-8 对这段字节都不该抛错两次，能还原出中文即可
    assert "江" in text or text.startswith("\ufffd") is False


def test_decode_payload_undecodable_falls_back_to_hex():
    raw = b"\xff\xfe\xff"
    text, ok = m.decode_payload(raw)
    assert ok is False
    assert text == raw.hex(" ")


# ══════════════════════════════════════════════════════════════════════════
# 2. 报文解析
# ══════════════════════════════════════════════════════════════════════════
def test_parse_real_payload_keeps_all_three_samples():
    result = m.parse_message(json.dumps(REAL_PAYLOAD).encode("utf-8"))
    assert [s.value for s in result.samples] == [1428.0, 1428.0, 1428.0]
    assert [s.ts_ms for s in result.samples] == [1796203727231, 1796203727328, 1796203727808]
    assert result.samples[0].unit == "rpm"
    assert result.bad_value == 0 and result.bad_ts == 0 and result.zero == 0
    assert "超滤循环泵1" in result.samples[0].source_path


def test_parse_message_counts_zero_but_keeps_it():
    """零值只计数、不丢弃 —— 停机时 speed_rpm=0 是最重要的信号。"""
    result = m.parse_message(make_payload("转速", 0.0, unit="rpm"))
    assert result.zero == 1
    assert len(result.samples) == 1 and result.samples[0].value == 0.0


def test_parse_message_accepts_dict_directly():
    result = m.parse_message(REAL_PAYLOAD)
    assert len(result.samples) == 3


def test_parse_message_bare_array_and_field_aliases():
    doc = [{"sourcePath": "/x", "values": [{"ts": 1796203727231, "v": "12.5"}]}]
    result = m.parse_message(doc)
    assert len(result.samples) == 1
    assert result.samples[0].value == 12.5
    assert result.samples[0].ts_ms == 1796203727231


def test_parse_message_single_block_without_data_wrapper():
    doc = {
        "sourcePath": BASE + " / 温度 / objectresult",
        "processDataUnit": "℃",
        "values": [{"time": 1796203727231, "val": 21.5}],
    }
    result = m.parse_message(doc)
    assert len(result.samples) == 1
    assert result.samples[0].unit == "℃"
    assert result.samples[0].value == 21.5


def test_parse_message_data_as_single_object():
    doc = {"data": {"sourcePath": BASE + " / 温度 / objectresult",
                    "values": [{"timestamp": 1796203727231, "value": 21.5}]}}
    result = m.parse_message(doc)
    assert len(result.samples) == 1


def test_parse_message_rejects_non_objectresult_psid():
    doc = make_payload("转速", 100.0)
    doc["data"][0]["psid"] = "alarm"
    result = m.parse_message(doc)
    assert result.samples == []
    assert result.skipped_block == 1


def test_parse_message_bad_value_and_bad_ts():
    doc = make_payload("转速", 1.0)
    doc["data"][0]["values"] = [
        {"timestamp": 1796203727231, "value": True},      # bool 不是测量值
        {"timestamp": 1796203727231, "value": "abc"},
        {"timestamp": 1796203727231},                     # 缺 value
        {"timestamp": None, "value": 1.0},
        {"value": 1.0},                                   # 缺时间戳
    ]
    result = m.parse_message(doc)
    assert result.samples == []
    assert result.bad_value == 3
    assert result.bad_ts == 2


@pytest.mark.parametrize(
    "raw_ts,expected_ms,scaled",
    [
        (1796203727231, 1796203727231, False),          # 已是毫秒
        (1796203727, 1796203727000, True),              # 秒
        (1796203727231000000, 1796203727231, True),     # 纳秒
    ],
)
def test_timestamp_normalisation(raw_ts, expected_ms, scaled):
    doc = make_payload("转速", 1.0)
    doc["data"][0]["values"] = [{"timestamp": raw_ts, "value": 1.0}]
    result = m.parse_message(doc)
    assert result.samples[0].ts_ms == expected_ms
    assert (result.scaled_ts == 1) is scaled


def test_parse_message_skips_undecodable_and_broken_json():
    assert m.parse_message(b"\xff\xfe").skipped_block == 1
    assert m.parse_message(b"{not json").skipped_block == 1


# ══════════════════════════════════════════════════════════════════════════
# 3. sourcePath 解析（设计文档 §7.1 / §7.4）
# ══════════════════════════════════════════════════════════════════════════
def test_path_ok_standard_five_segments():
    parsed = m.parse_source_path(BASE + " / 转速 / objectresult")
    assert parsed.kind == "OK"
    assert (parsed.area_code, parsed.area_name) == ("ED01", "前处理电泳")
    assert parsed.system_code == "ED01-RCP02-VSE03"
    assert parsed.device_code == "超滤循环泵1"
    assert parsed.param == "转速" and parsed.src_level == 2


def test_path_d3_missing_device_level():
    parsed = m.parse_source_path(
        "江淮涂装车间 / 2#工位排风 / SPGM04-RCP01-VSE01 / 电流 / objectresult")
    assert parsed.kind == "D3"
    assert parsed.device_code == "@SYSTEM"
    assert parsed.src_level == 0
    assert parsed.area_code == "SPGM04"


def test_path_d1_nested_measurement_point():
    parsed = m.parse_source_path(
        "江淮涂装车间 / 1#工位排风 / SPGM02-RCP01-VSE01 / ASU105FAN061_MA1 "
        "/ 不平衡 / 振动 / objectresult")
    assert parsed.kind == "D1"
    assert parsed.param == "不平衡/振动"


def test_path_d2_two_systems_collapse_when_identical():
    parsed = m.parse_source_path(
        "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE03 / ED01-RCP02-VSE03 "
        "/ 超滤循环泵1 / 转速 / objectresult")
    assert parsed.kind == "D2"
    assert parsed.system_code == "ED01-RCP02-VSE03"
    assert parsed.device_code == "超滤循环泵1"
    assert parsed.src_level == 1


def test_path_d2_two_systems_are_joined_when_different():
    parsed = m.parse_source_path(
        "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE03 / ED01-RCP02-VSE04 "
        "/ 超滤循环泵1 / 转速 / objectresult")
    assert parsed.kind == "D2"
    assert parsed.system_code == "ED01-RCP02-VSE03/ED01-RCP02-VSE04"


@pytest.mark.parametrize(
    "path",
    [
        "江淮涂装车间 / 温度 / objectresult",                        # 只有 2 级
        "某车间 / 某工段 / X / Y / 温度 / objectresult",             # 工段不在白名单
        "江淮涂装车间 / 前处理电泳 / SYS / DEV / 未知测点 / objectresult",  # 测点不认识
    ],
)
def test_path_rejected_cases(path):
    assert m.parse_source_path(path).kind in ("D4", "OTHER")


def test_objectresult_suffix_is_stripped_before_counting():
    """不先剥 objectresult 就会把标准 5 级误判成 6 级 D2。"""
    with_suffix = m.parse_source_path(BASE + " / 转速 / objectresult")
    without = m.parse_source_path(BASE + " / 转速")
    assert with_suffix == without


# ══════════════════════════════════════════════════════════════════════════
# 4. 注册表
# ══════════════════════════════════════════════════════════════════════════
def test_registry_loads_offline_dictionary(registry):
    assert registry.loaded == 100
    assert registry.warning == ""


def test_registry_hit_must_not_create_a_second_subtable(registry):
    """``subtable_name()`` 见到重名会追加 ``_2``，所以必须先按 physical_key 命中。"""
    parsed = m.parse_source_path(BASE + " / 转速 / objectresult")
    first = registry.resolve(parsed)
    second = registry.resolve(parsed)
    assert first.subtable == second.subtable == "p_91f063a8"
    assert first.column == "speed_rpm"
    assert [t for t in first.tags if t == "超滤循环泵1"]
    assert second.created is False


def test_registry_auto_creates_unregistered_device(registry):
    parsed = m.parse_source_path(
        "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE09 / NEWPUMP99 / 温度 / objectresult")
    route = registry.resolve(parsed)
    assert route.created is True
    assert route.reason == ""
    assert route.subtable in registry.taken
    # 9 个 tag，且 device_name 用编码占位（源清单没有真名）
    assert len(route.tags) == len(m.EQUIP_TAGS)
    assert route.tags[4] == "NEWPUMP99" and route.tags[5] == "NEWPUMP99"
    assert route.tags[6] == "PUMP"


def test_registry_strict_mode_quarantines_unknown_device(registry):
    strict = m.Registry(m.REGISTRY_PATH, strict=True)
    parsed = m.parse_source_path(
        "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE09 / NEWPUMP99 / 温度 / objectresult")
    route = strict.resolve(parsed)
    assert route.subtable == "" and route.reason == "D5_UNMAPPED"
    assert strict.created == [] and len(strict.taken) == strict.loaded


def test_registry_maps_nested_and_truncated_paths_to_quarantine(registry):
    d1 = registry.resolve(m.parse_source_path(
        "江淮涂装车间 / 1#工位排风 / SPGM02-RCP01-VSE01 / ASU105FAN061_MA1 "
        "/ 不平衡 / 振动 / objectresult"))
    d4 = registry.resolve(m.parse_source_path("江淮涂装车间 / 温度 / objectresult"))
    assert d1.reason == "D1_NESTED"
    assert d4.reason == "D4_TRUNCATED"


# ══════════════════════════════════════════════════════════════════════════
# 5. 宽表合并与行渲染
# ══════════════════════════════════════════════════════════════════════════
def test_pending_buffer_merges_metrics_of_the_same_timestamp():
    buf = m.PendingBuffer()
    buf.add("p_x", 1000, "temp_c", 25.5, "温度")
    buf.add("p_x", 1000, "speed_rpm", 1200.0, "转速")
    buf.add("p_x", 2000, "current_a", 5.0, "电流")
    assert len(buf) == 2

    grouped, params = buf.drain()
    assert list(grouped) == ["p_x"]
    rows = dict(grouped["p_x"])
    assert rows[1000] == {"temp_c": 25.5, "speed_rpm": 1200.0}
    assert params[("p_x", 1000)] == {"温度", "转速"}
    assert len(buf) == 0          # drain 之后清空


def test_pending_buffer_sorts_by_ts_ascending():
    buf = m.PendingBuffer()
    for ts in (3000, 1000, 2000):
        buf.add("p_x", ts, "temp_c", 1.0, "温度")
    grouped, _ = buf.drain()
    assert [ts for ts, _ in grouped["p_x"]] == [1000, 2000, 3000]


def _cells(row: str) -> list[str]:
    assert row.startswith("(") and row.endswith(")")
    return row[1:-1].split(",")


def test_build_row_writes_null_for_absent_columns():
    row = m.build_row(1000, {"speed_rpm": 1428.0}, {"转速"})
    cells = _cells(row)
    assert len(cells) == len(m.COLUMN_NAMES) == 11
    assert cells[0] == "1000"
    assert cells[m.COLUMN_NAMES.index("speed_rpm")] == "1428.0"
    # 没采集到的列必须是 NULL，不能是 0（否则 AVG 被稀释）
    assert cells[m.COLUMN_NAMES.index("temp_c")] == "NULL"
    assert cells[m.COLUMN_NAMES.index("voltage_v")] == "NULL"
    assert cells[m.COLUMN_NAMES.index("bearing_temp_c")] == "NULL"


def test_build_row_keeps_zero_speed():
    cells = _cells(m.build_row(1000, {"speed_rpm": 0.0, "current_a": 0.0}, {"转速", "电流"}))
    assert cells[m.COLUMN_NAMES.index("speed_rpm")] == "0.0"
    assert cells[m.COLUMN_NAMES.index("current_a")] == "0.0"
    assert cells[m.COLUMN_NAMES.index("run_state")] == "0"      # 停机
    assert cells[m.COLUMN_NAMES.index("quality")] == "0"


def test_build_row_derives_run_state():
    assert _cells(m.build_row(1, {"speed_rpm": 10.0}, {"转速"}))[
        m.COLUMN_NAMES.index("run_state")] == "1"
    assert _cells(m.build_row(1, {"current_a": 2.0}, {"电流"}))[
        m.COLUMN_NAMES.index("run_state")] == "1"
    # 行里既没有转速也没有电流 → 无法判断，写 NULL 而不是瞎猜 0
    assert _cells(m.build_row(1, {"temp_c": 20.0}, {"温度"}))[
        m.COLUMN_NAMES.index("run_state")] == "NULL"
    assert _cells(m.build_row(1, {"speed_rpm": 10.0}, {"转速"}, derive_run_state=False))[
        m.COLUMN_NAMES.index("run_state")] == "NULL"


def test_build_row_flags_bearing_quality():
    assert _cells(m.build_row(1, {"bearing_index": 0.3}, {"轴承"}))[
        m.COLUMN_NAMES.index("quality")] == "2"
    assert _cells(m.build_row(1, {"temp_c": 20.0}, {"温度"}))[
        m.COLUMN_NAMES.index("quality")] == "0"


# ══════════════════════════════════════════════════════════════════════════
# 6. SQL 拼装
# ══════════════════════════════════════════════════════════════════════════
def test_sql_literals_escape_and_never_zero_for_none():
    assert m.sql_str("a'b\\c") == r"'a\'b\\c'"
    assert m.sql_num(None) == "NULL"
    assert m.sql_num(0) == "0"
    assert m.sql_num(0.0) == "0.0"
    assert m.sql_num(True) == "1.0"          # bool 不当整数用，但也不会变成 NULL
    assert m.sql_tag(2) == "2"
    assert m.sql_tag("ED01") == "'ED01'"


def test_truncate_tag_respects_declared_width():
    assert m.truncate_tag("abcdefgh", "BINARY(4)") == "abcd"
    assert m.truncate_tag("abc", "BINARY(4)") == "abc"
    assert m.truncate_tag(123, "BINARY(4)") == 123
    assert m.truncate_tag("abcdefgh", "") == "abcdefgh"


def test_render_statement_writes_into_only_once():
    """TDengine 多表 INSERT 只允许一个 INTO，重复写报 code=534。"""
    sql = m.render_statement([
        "INTO paint_ts.a VALUES (1,2)",
        "INTO paint_ts.b VALUES (1,3)",
    ])
    assert sql == "INSERT INTO paint_ts.a VALUES (1,2) paint_ts.b VALUES (1,3)"
    assert sql.count("INTO ") == 1


def test_pack_groups_splits_by_subtable_limit(monkeypatch):
    monkeypatch.setattr(m, "MAX_SUBTABLES_PER_STMT", 2)
    groups = m.pack_groups(["INTO t%d VALUES (1)" % i for i in range(5)])
    assert [len(g) for g in groups] == [2, 2, 1]
    assert groups[0][0] == "INTO t0 VALUES (1)"


def test_pack_groups_splits_by_size_limit(monkeypatch):
    monkeypatch.setattr(m, "MAX_SQL_BYTES", 40)
    groups = m.pack_groups(["INTO t%d VALUES (1)" % i for i in range(4)])
    assert all(len(g) == 1 for g in groups)


def test_count_row_tuples_ignores_parentheses_inside_strings():
    sql = "INSERT INTO a VALUES (1,'x(y)') (2,'z')"
    assert m.count_row_tuples(sql) == 2


def test_ddl_matches_the_authoritative_create_script():
    assert m.database_ddl("paint_ts", 8).startswith(
        "CREATE DATABASE IF NOT EXISTS paint_ts PRECISION 'ms' DURATION 10 KEEP 365 VGROUPS 8")
    assert "CACHEMODEL 'last_row'" in m.database_ddl("paint_ts", 8)

    stable = m.stable_ddl("paint_ts")
    assert stable.startswith("CREATE STABLE IF NOT EXISTS paint_ts.st_equip_metric (")
    assert "TAGS (area_code BINARY(24)" in stable
    assert "src_level TINYINT" in stable

    assert "st_src_quarantine" in m.quarantine_ddl("paint_ts")
    assert "raw_path NCHAR(512)" in m.quarantine_ddl("paint_ts")


def test_subtable_ddl_uses_tags_and_truncates_long_values():
    ddl = m.subtable_ddl("paint_ts", "p_x", [
        "ED01", "前处理电泳", "ED01-RCP02-VSE03", "PRETREAT", "超滤循环泵1",
        "超滤循环泵1", "PUMP", "OTHER", 2,
    ])
    assert ddl == (
        "CREATE TABLE IF NOT EXISTS paint_ts.p_x USING paint_ts.st_equip_metric "
        "TAGS ('ED01', '前处理电泳', 'ED01-RCP02-VSE03', 'PRETREAT', '超滤循环泵1', "
        "'超滤循环泵1', 'PUMP', 'OTHER', 2)"
    )
    long = m.subtable_ddl("paint_ts", "p_x", ["A" * 60, "b", "c", "d", "e", "f", "g", "h", 2])
    assert "'%s'" % ("A" * 24) in long and "'%s'" % ("A" * 25) not in long


def test_load_td_config_reads_project_config_and_env(monkeypatch):
    cfg = m.load_td_config()
    assert cfg["database"] == "paint_ts"
    monkeypatch.setenv("JAC_TDENGINE_DATABASE", "paint_ts_env")
    monkeypatch.setenv("JAC_TDENGINE_URL", "http://example:6041")
    cfg = m.load_td_config()
    assert cfg["database"] == "paint_ts_env"
    assert cfg["url"] == "http://example:6041"


# ══════════════════════════════════════════════════════════════════════════
# 7. 建库建表
# ══════════════════════════════════════════════════════════════════════════
def test_bootstrap_creates_database_stable_and_quarantine():
    client = FakeClient()
    boot = m.Bootstrap(client, "paint_ts")
    boot.run()
    assert len(client.sqls) == 3
    assert client.sqls[0].startswith("CREATE DATABASE IF NOT EXISTS paint_ts")
    assert "st_equip_metric" in client.sqls[1]
    assert "st_src_quarantine" in client.sqls[2]


def test_bootstrap_degrades_to_one_vgroup_when_vnodes_are_exhausted():
    client = FakeClient(failer=lambda sql: 954 if "VGROUPS 8" in sql else 0)
    boot = m.Bootstrap(client, "paint_ts")
    boot.run()
    assert "VGROUPS 1" in client.sqls[1]
    assert boot.vgroups_note


def test_bootstrap_is_idempotent_for_subtables():
    client = FakeClient()
    boot = m.Bootstrap(client, "paint_ts")
    boot.run()
    tags = ["ED01", "前处理电泳", "ED01-RCP02-VSE03", "PRETREAT", "泵1", "泵1",
            "PUMP", "OTHER", 2]
    boot.ensure_subtable("p_x", tags)
    boot.ensure_subtable("p_x", tags)
    assert len([s for s in client.sqls if s.startswith("CREATE TABLE")]) == 1


def test_quarantine_subtable_name_is_deterministic():
    client = FakeClient()
    boot = m.Bootstrap(client, "paint_ts")
    first = boot.ensure_quarantine_table("SPGM02", "不平衡")
    second = boot.ensure_quarantine_table("SPGM02", "不平衡")
    assert first == second and first.startswith("q_spgm02_")


# ══════════════════════════════════════════════════════════════════════════
# 8. 端到端（假客户端）
# ══════════════════════════════════════════════════════════════════════════
def test_three_messages_merge_into_one_row(engine):
    client, _boot, _reg, stats, ing = engine()
    ing.feed(make_payload("温度", 25.5, unit="℃"))
    ing.feed(make_payload("转速", 1200.0, unit="rpm"))
    ing.feed(make_payload("电流", 0.0, unit="A"))
    ing.flush()

    inserts = client.inserts()
    assert len(inserts) == 1
    assert inserts[0].count("VALUES") == 1          # 一行
    row = inserts[0].split("VALUES ", 1)[1]
    cells = _cells(row)
    assert cells[m.COLUMN_NAMES.index("temp_c")] == "25.5"
    assert cells[m.COLUMN_NAMES.index("speed_rpm")] == "1200.0"
    assert cells[m.COLUMN_NAMES.index("current_a")] == "0.0"    # 零值保留
    assert cells[m.COLUMN_NAMES.index("run_state")] == "1"
    assert stats.rows_written == 1
    assert stats.zero_samples == 1 and stats.samples == 3
    assert stats.path_kind.get("OK") == 3


def test_replay_of_the_real_capture(engine):
    client, _boot, _reg, stats, ing = engine()
    path = Path(m.__file__).resolve().parent / "real_data" / "real_data.txt"
    for doc in m.replay_file(path):
        ing.feed(doc)
    ing.flush()
    inserts = client.inserts()
    assert len(inserts) == 1
    assert inserts[0].count("VALUES") == 1
    assert inserts[0].count("1428.0") == 3          # 3 行 × 1 个值
    assert stats.samples == 3 and stats.rows_written == 3


def test_new_device_triggers_create_table_before_insert(engine):
    client, _boot, _reg, stats, ing = engine()
    ing.feed(json.dumps({
        "version": "1.0",
        "data": [{
            "psid": "objectresult",
            "processDataUnit": "℃",
            "sourcePath": "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE09 / NEWPUMP99 "
                          "/ 温度 / objectresult",
            "values": [{"timestamp": 1796203740000, "value": 21.0}],
        }],
    }).encode("utf-8"))
    ing.flush()

    creates = client.creates()
    assert len(creates) == 1 and "d_ed01_newpump99" in creates[0]
    assert "NEWPUMP99" in creates[0]
    assert stats.created_tables == {"d_ed01_newpump99"}
    assert len(client.inserts()) == 1


def test_strict_registry_never_creates_tables(engine):
    client, _boot, _reg, stats, ing = engine(strict=True)
    ing.feed(make_payload("温度", 21.0))
    # 已注册设备照常写；再造一个未注册设备
    ing.feed(json.dumps({
        "data": [{
            "sourcePath": "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE09 / NEWPUMP99 "
                         "/ 温度 / objectresult",
            "values": [{"timestamp": 1796203740000, "value": 21.0}],
        }],
    }).encode("utf-8"))
    ing.flush()

    equipment_creates = [s for s in client.creates()
                         if "USING paint_ts.st_equip_metric" in s]
    assert equipment_creates == []
    assert stats.quarantined == 1
    assert stats.path_kind.get("Q_D5_UNMAPPED") == 1
    quarantine_inserts = [s for s in client.sqls
                          if s.startswith("INSERT INTO paint_ts.q_")]
    assert len(quarantine_inserts) == 1
    assert "D5_UNMAPPED" in quarantine_inserts[0]


def test_nested_path_goes_to_quarantine_table(engine):
    client, _boot, _reg, stats, ing = engine()
    ing.feed(json.dumps({
        "data": [{
            "psid": "objectresult",
            "processDataUnit": "mm/s",
            "sourcePath": "江淮涂装车间 / 1#工位排风 / SPGM02-RCP01-VSE01 / ASU105FAN061_MA1 "
                          "/ 不平衡 / 振动 / objectresult",
            "values": [{"timestamp": 1796203740000, "value": 3.3}],
        }],
    }).encode("utf-8"))
    ing.flush()

    assert stats.quarantined == 1
    assert stats.samples == 1 and stats.rows_written == 0
    assert any(s.startswith("CREATE TABLE IF NOT EXISTS paint_ts.q_spgm02_")
               for s in client.sqls)
    insert = [s for s in client.sqls if s.startswith("INSERT INTO paint_ts.q_spgm02_")]
    assert len(insert) == 1 and "D1_NESTED" in insert[0] and "3.3" in insert[0]


def test_quarantine_can_be_disabled(engine):
    client, _boot, _reg, stats, ing = engine()
    ing.quarantine = False
    ing.feed(json.dumps({
        "data": [{"sourcePath": "江淮涂装车间 / 温度 / objectresult",
                  "values": [{"timestamp": 1, "value": 1.0}]}],
    }).encode("utf-8"))
    ing.flush()
    assert stats.quarantined == 0 and stats.quarantine_dropped == 1
    assert client.inserts() == []


def test_buffer_overflow_drops_instead_of_growing_without_bound(engine):
    _client, _boot, _reg, stats, ing = engine()
    ing.max_buffer_rows = 1
    ing.feed(make_payload("温度", 25.5))
    ing.feed(make_payload("转速", 1200.0, ts=1796203730001))
    assert stats.rows_dropped == 1
    assert len(ing.buffer) == 1


# ══════════════════════════════════════════════════════════════════════════
# 9. 失败隔离
# ══════════════════════════════════════════════════════════════════════════
def test_multi_table_statement_is_split_when_rejected(engine):
    """多表语句被拒时拆成单表语句重试，不能让整批数据丢光。"""
    client = FakeClient(failer=lambda sql: 534 if sql.count("VALUES") > 1 else 0)
    _c, _boot, _reg, stats, ing = engine(client=client)
    ing.feed(make_payload("温度", 25.5))
    ing.feed(json.dumps({
        "data": [{
            "psid": "objectresult",
            "processDataUnit": "A",
            "sourcePath": "江淮涂装车间 / 2#工位排风 / SPGM04-RCP01-VSE01 / 电流 / objectresult",
            "values": [{"timestamp": 1796203730000, "value": 5.5}],
        }],
    }).encode("utf-8"))
    ing.flush()

    ok = [s for s in client.sqls if s.startswith("INSERT INTO ") and s.count("VALUES") == 1]
    assert len(ok) == 2                       # 两张表各自写成功
    assert stats.sql_ok == 2 and stats.sql_fail == 0
    assert stats.rows_written == 2


def test_permanently_failing_table_terminates_and_is_dead_lettered(engine, tmp_path):
    """单表也失败时必须落死信并停下 —— 曾经在这里无限递归重发同一条语句。"""
    client = FakeClient(failer=lambda sql: 999 if "p_91f063a8" in sql and
                        sql.startswith("INSERT ") else 0)
    _c, _boot, _reg, stats, ing = engine(client=client)
    ing.feed(make_payload("温度", 25.5))
    ing.feed(json.dumps({
        "data": [{
            "psid": "objectresult",
            "processDataUnit": "A",
            "sourcePath": "江淮涂装车间 / 2#工位排风 / SPGM04-RCP01-VSE01 / 电流 / objectresult",
            "values": [{"timestamp": 1796203730000, "value": 5.5}],
        }],
    }).encode("utf-8"))
    ing.flush()
    ing.close()

    assert stats.sql_ok == 1                 # 另一张表照常写成功
    assert stats.sql_fail == 1
    dead = (tmp_path / "dead_letter.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(dead) == 1
    assert "p_91f063a8" in json.loads(dead[0])["sql"]
    # 请求次数有界：3 次重试 × (1 条多表 + 2 条单表) 远小于无限递归
    assert client.sent < 40


# ══════════════════════════════════════════════════════════════════════════
# 10. 抓包文本回放
# ══════════════════════════════════════════════════════════════════════════
def test_iter_json_payloads_skips_header_lines_and_paste_marker():
    text = (
        "\x1b[200~[2026-12-02 17:30:51.914] YUCE/x/objectresult  qos=0  489B  #1\n"
        '{"a": 1}\n'
        "[2026-12-02 17:30:52.914] YUCE/x/objectresult  qos=0  489B  #2\n"
        '{"b": [2, 3]}\n'
        "not json at all {oops\n"
    )
    payloads = list(m.iter_json_payloads(text.replace("\x1b[200~", "").replace("[200~", "")))
    assert payloads == [{"a": 1}, {"b": [2, 3]}]


def test_replay_file_reads_the_shipped_capture():
    path = Path(m.__file__).resolve().parent / "real_data" / "real_data.txt"
    docs = list(m.replay_file(path))
    assert len(docs) == 1
    result = m.parse_message(docs[0])
    assert len(result.samples) == 3


# ══════════════════════════════════════════════════════════════════════════
# 11. 统计
# ══════════════════════════════════════════════════════════════════════════
def test_stats_snapshot_has_all_counters():
    stats = m.Stats()
    stats.messages = 4
    stats.samples = 10
    stats.bump("OK")
    stats.bump("OK")
    snapshot = stats.as_dict()
    assert snapshot["messages"] == 4
    assert snapshot["samples"] == 10
    assert snapshot["path_kind"] == {"OK": 2}
    assert snapshot["created_tables"] == 0
    assert snapshot["samples_per_s"] > 0


# ══════════════════════════════════════════════════════════════════════════
# 12. 非阻塞管道 / 熔断 / 每分钟统计 / 文件日志
# ══════════════════════════════════════════════════════════════════════════
def test_single_flush_is_bounded_by_max_rows(engine):
    """积压时一次 flush 只能写走 N 行，剩下的留在缓冲里。"""
    _client, _boot, _reg, _stats, ing = engine()
    for i in range(5):
        ing.feed(make_payload("温度", 20.0 + i, ts=1796203730000 + i))
    assert len(ing.buffer) == 5

    written = ing.flush(max_rows=2)
    assert written == 2
    assert len(ing.buffer) == 3

    ing.flush()
    assert len(ing.buffer) == 0


def test_writer_push_is_non_blocking_and_counts_overflow(engine):
    """队列满时 push 立刻返回 False（回调线程绝不阻塞），并计入 queue_dropped。"""
    _client, _boot, _reg, stats, ing = engine()
    worker = m.WriterWorker(ing, queue_size=2)

    assert worker.push(make_payload("温度", 1.0)) is True
    assert worker.push(make_payload("温度", 2.0)) is True
    assert worker.push(make_payload("温度", 3.0)) is False
    assert stats.queue_dropped == 1
    assert stats.queue_peak == 2


def test_writer_worker_drains_queue_and_flushes(engine):
    """写线程自己负责解析 + 合并 + 落库，主线程/回调线程不参与。"""
    _client, _boot, _reg, stats, ing = engine()
    worker = m.WriterWorker(ing, queue_size=100, flush_interval=0.05, tick=0.02)
    worker.start()
    try:
        for _ in range(3):
            assert worker.push(make_payload("转速", 1400.0)) is True
        deadline = time.time() + 5
        while stats.rows_written < 1 and time.time() < deadline:
            time.sleep(0.02)
    finally:
        worker.stop(drain=True, timeout=5)

    assert stats.rows_written == 1          # 同 (子表, ts) 的 3 条测点合并成 1 行
    assert stats.flush_count >= 1
    assert stats.queue_depth == 0


def test_breaker_opens_and_stops_sending_while_keeping_buffer(engine):
    """连接级失败连击到阈值就熔断：不再发请求，缓冲不清空（不直接丢数据）。"""
    down = FakeClient(failer=lambda sql: -1 if sql.startswith("INSERT INTO ") else 0)
    client, _boot, _reg, stats, ing = engine(
        client=down, breaker_threshold=2, breaker_cooldown=60.0
    )
    ing.feed(make_payload("温度", 21.0))
    ing.flush()                              # 两次 -1 后熔断
    assert stats.breaker_trips == 1
    assert stats.breaker_dropped >= 1        # 已取出的那一行被计入丢弃

    sent = client.sent
    ing.feed(make_payload("温度", 22.0, ts=1796203731000))
    ing.flush()                              # 熔断中：一个请求都不发
    assert client.sent == sent
    assert len(ing.buffer) == 1


def test_breaker_does_not_trip_on_sql_errors(engine):
    """SQL 报错（如 534）不算不可用，不能熔断。"""
    bad = FakeClient(failer=lambda sql: 534 if sql.startswith("INSERT INTO ") else 0)
    _client, _boot, _reg, stats, ing = engine(
        client=bad, breaker_threshold=2, breaker_cooldown=60.0
    )
    ing.feed(make_payload("温度", 21.0))
    ing.flush()
    assert stats.breaker_trips == 0
    assert stats.sql_fail == 1


def test_minute_reporter_reports_per_param_deltas(engine):
    _client, _boot, _reg, stats, ing = engine()
    reporter = m.MinuteReporter(stats, interval=60.0, ingestor=ing)
    ing.feed(make_payload("温度", 20.0))
    ing.feed(make_payload("振动", 0.9, unit="mm/s"))
    ing.flush()

    text = reporter.report(60.0)
    assert "最近 60 s" in text
    assert "温度 1" in text and "振动 1" in text
    assert "落库：行 1" in text             # 两个测点同 ts → 合并成一行
    assert "累计" in text

    # 增量口径：tick 之后同一批数据不会再被计算一次
    reporter.tick(force=True)
    text2 = reporter.report(60.0)
    assert "温度 0" not in text2
    assert "测点：（无）" in text2


def test_setup_logging_writes_stats_to_file(tmp_path):
    """每分钟统计必须能落到文件（nohup 下 stdout 写满会阻塞进程）。"""
    target = tmp_path / "nested" / "ingest.log"
    try:
        got = m.setup_logging(target)
        assert got == target
        m.log("hello 温度")
        for handler in list(m._LOGGER.handlers):  # type: ignore[union-attr]
            handler.flush()
        assert "hello 温度" in target.read_text(encoding="utf-8")
    finally:
        m.setup_logging(None)
        m._LOGGER = None


# ══════════════════════════════════════════════════════════════════════════
# 13. 车间 / 产线(工段) / 设备 三级统计
# ══════════════════════════════════════════════════════════════════════════
def test_parse_source_path_keeps_workshop():
    parsed = m.parse_source_path(
        "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE03 / 超滤循环泵1 / 转速 / objectresult")
    assert parsed.workshop == "江淮涂装车间"
    assert parsed.area_name == "前处理电泳" and parsed.area_code == "ED01"
    assert parsed.device_code == "超滤循环泵1"


def test_stats_track_workshop_line_and_device(engine):
    _client, _boot, _reg, stats, ing = engine()
    ing.feed(make_payload("温度", 20.0))
    ing.feed(make_payload("转速", 1400.0))

    assert stats.workshop_counts == {"江淮涂装车间": 2}
    assert stats.line_counts == {"前处理电泳(ED01)": 2}
    # 设备键挂工段：device_code 不唯一，只写设备名会把两条线上的同名设备混掉
    assert stats.device_counts == {"前处理电泳/超滤循环泵1": 2}
    # 三级同口径：测点合计 == 产线合计 == 设备合计
    assert sum(stats.param_counts.values()) == sum(stats.line_counts.values()) == 2


def test_quarantined_samples_do_not_pollute_device_stats(engine):
    """隔离样本没有可落库的设备，不能进设备统计（否则合计对不上）。"""
    _client, _boot, _reg, stats, ing = engine()
    ing.feed(json.dumps({
        "data": [{
            "psid": "objectresult",
            "sourcePath": "江淮涂装车间 / 1#工位排风 / SPGM02-RCP01-VSE01 / ASU105FAN061_MA1 "
                          "/ 不平衡 / 振动 / objectresult",
            "values": [{"timestamp": 1796203740000, "value": 3.3}],
        }],
    }).encode("utf-8"))
    assert stats.quarantined == 1
    assert stats.device_counts == {} and stats.line_counts == {}


def test_report_lists_workshop_line_and_device(engine):
    _client, _boot, _reg, stats, ing = engine()
    reporter = m.MinuteReporter(stats, interval=60.0, ingestor=ing)
    ing.feed(make_payload("温度", 20.0))
    ing.feed(make_payload("转速", 1400.0))

    text = reporter.report(60.0)
    assert "车间：江淮涂装车间 2" in text
    assert "产线：前处理电泳(ED01) 2" in text
    assert "设备：前处理电泳/超滤循环泵1 2" in text
    assert "覆盖 1 车间 / 1 产线 / 1 设备" in text


def test_device_buckets_are_capped_and_fold_into_other():
    """现场脏路径可能造出无数“设备”，统计字典必须有上限。"""
    stats = m.Stats()
    for i in range(m.DIM_CAP_DEVICE + 5):
        stats.bump_dimension(m.ParsedPath(
            "OK", "ED01", "前处理电泳", "SYS", "dev%d" % i, "温度", 2,
            workshop="江淮涂装车间"))
    assert len(stats.device_counts) == m.DIM_CAP_DEVICE + 1
    assert stats.device_counts["（其他）"] == 5
    assert len(stats.line_counts) == 1 and len(stats.workshop_counts) == 1


def test_report_top_limits_device_lines(engine):
    _client, _boot, _reg, stats, ing = engine()
    reporter = m.MinuteReporter(stats, interval=60.0, ingestor=ing, top_devices=1)
    for i in range(3):
        ing.feed(json.dumps({
            "data": [{
                "psid": "objectresult",
                "sourcePath": "江淮涂装车间 / 前处理电泳 / ED01-RCP02-VSE03 / 泵%d / 转速 / objectresult" % i,
                "values": [{"timestamp": 1796203750000 + i, "value": 1.0}],
            }],
        }).encode("utf-8"))

    text = reporter.report(60.0)
    dev_line = [ln for ln in text.splitlines() if ln.startswith("设备：")][0]
    assert dev_line.count(" / ") == 0        # 只列 1 台
    assert "共 3 项" in dev_line


# ══════════════════════════════════════════════════════════════════════════
# 14. 字典生成器定位 / 内置快照
# ══════════════════════════════════════════════════════════════════════════
GENERATOR = Path(m.ROOT) / "tools" / "gen_tdengine_dictionary.py"
needs_generator = pytest.mark.skipif(not GENERATOR.is_file(), reason="仓库里没有生成器")


@needs_generator
def test_builtin_snapshot_matches_generator_constants():
    """内置快照必须和生成器逐项相等，否则现场回落到快照就跟仓库口径不一致。"""
    gen = m._load_generator(GENERATOR)
    assert m._BuiltinGenerator.PARAM == tuple(gen.PARAM)
    assert m._BuiltinGenerator.AREACODE == dict(gen.AREACODE)
    assert m._BuiltinGenerator.METRIC_MAP == dict(gen.METRIC_MAP)
    assert m._BuiltinGenerator.EQUIP_COLUMNS == list(gen.EQUIP_COLUMNS)
    assert m._BuiltinGenerator.EQUIP_TAGS == list(gen.EQUIP_TAGS)
    assert m._BuiltinGenerator.SYSTEM_KIND_BY_AREA == dict(gen.SYSTEM_KIND_BY_AREA)
    assert m._BuiltinGenerator.DEVICE_TYPE_BY_CLASS == dict(gen.DEVICE_TYPE_BY_CLASS)


@needs_generator
def test_builtin_snapshot_matches_generator_naming():
    """子表命名 / tag 推导也必须一致（CJK、@SYSTEM、超长、撞名）。"""
    gen = m._load_generator(GENERATOR)
    samples = [
        ("ED01", "ARU623FAN061_MA1"),
        ("SPMT01", "@SYSTEM"),
        ("ED01", "超滤循环泵1"),
        ("HFT01", "EAU101"),
        ("SPGM02", "A" * 80),          # 超长 → 截断 + crc32
        ("SPGM04", "m12"),             # 小写编码
    ]
    for area, dev in samples:
        assert (m._BuiltinGenerator.subtable_name(area, dev, {})
                == gen.subtable_name(area, dev, {})), dev
        cls_builtin = m._BuiltinGenerator.device_class(dev)
        cls_gen = gen.device_class(dev)
        assert cls_builtin == cls_gen, dev
        assert (m._BuiltinGenerator.device_type(dev, cls_builtin)
                == gen.device_type(dev, cls_gen)), dev

    # 撞名后缀 _2/_3
    taken = {"d_ed01_aru623fan061_ma1": "x", "d_ed01_aru623fan061_ma1_2": "y"}
    assert (m._BuiltinGenerator.subtable_name("ED01", "ARU623FAN061_MA1", taken)
            == gen.subtable_name("ED01", "ARU623FAN061_MA1", taken))

    for area, name in (("ED01", "前处理电泳"), ("SPGM02", "1#工位排风"),
                       ("SPGM01", "1#工位送风"), ("HFT01", "套色烘房")):
        assert (m._BuiltinGenerator.system_kind(area, name)
                == gen.system_kind(area, name))


@needs_generator
def test_find_generator_honours_env(monkeypatch):
    monkeypatch.setenv("JAC_GEN_DICT", str(GENERATOR))
    assert m._find_generator() == GENERATOR.resolve()
    # 也可以直接指目录
    monkeypatch.setenv("JAC_GEN_DICT", str(GENERATOR.parent))
    assert m._find_generator() == GENERATOR.resolve()


def test_find_generator_returns_none_when_absent(monkeypatch):
    monkeypatch.setattr(m, "_candidate_generator_paths", lambda: [])
    assert m._find_generator() is None


def test_module_runs_without_tools_dir(monkeypatch, tmp_path):
    """现场只拷了 poc_demo_data/ 时不能 SystemExit —— 回落到内置快照。

    复现用户部署：``<root>/poc_demo_data/mqtt_to_tdengine.py``，同层没有 ``tools/``。
    """
    src = Path(m.__file__)
    work = tmp_path / "poc_demo_data"
    work.mkdir()
    target = work / src.name
    target.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.delenv("JAC_GEN_DICT", raising=False)
    monkeypatch.chdir(tmp_path)          # 当前目录也没 tools/

    spec = importlib.util.spec_from_file_location("_ingest_no_gen", target)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_ingest_no_gen"] = mod
    try:
        spec.loader.exec_module(mod)
        assert mod.GEN is mod._BuiltinGenerator
        assert mod.GEN_SOURCE == "内置快照"
        assert mod.GEN_WARNING and "JAC_GEN_DICT" in mod.GEN_WARNING
        # 内置快照的推导与正常加载一致
        assert mod.GEN.subtable_name("ED01", "超滤循环泵1", {}) == "p_91f063a8"
        assert mod.AREACODE == m.AREACODE and mod.EQUIP_TAGS == m.EQUIP_TAGS
    finally:
        sys.modules.pop("_ingest_no_gen", None)
