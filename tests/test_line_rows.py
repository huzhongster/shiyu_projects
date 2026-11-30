# -*- coding: utf-8 -*-
"""行生成层测试：把排产计划铺成 92 张表的行之后，列契约是否还站得住。"""
from __future__ import annotations

import dataclasses
import datetime as dt

import pytest

from tools import sqlserver_mirror as mirror
from tools.line_model import load_config
from tools.line_planner import PACK_FINISHED, PACK_SCRAPPED, build_plan
from tools.line_rows import build_rows, build_rows as _build

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

AS_OF = dt.datetime(2026, 11, 25, 11, 7, 0)


@pytest.fixture(scope="module")
def cfg():
    return dataclasses.replace(load_config(), days=3)


@pytest.fixture(scope="module")
def plan(cfg):
    return build_plan(cfg, as_of=AS_OF)


@pytest.fixture(scope="module")
def tables():
    return {t.name: t for t in mirror.parse_dictionary(mirror.DEFAULT_HTML)}


@pytest.fixture(scope="module")
def rows(plan, tables):
    return build_rows(plan, tables)


def test_every_column_exists_in_dictionary(plan, tables):
    """传错列名会被静默丢掉，灌库后就是一片默认值——这里把它卡成红灯。"""
    report: dict = {}
    build_rows(plan, tables, report=report)
    assert report["unknown_columns"] == {}


# --------------------------------------------------------------------------- #
# 结构契约
# --------------------------------------------------------------------------- #
def test_every_table_has_rows(rows, tables):
    assert set(rows) == set(tables)
    assert [name for name, r in rows.items() if not r] == []


def test_columns_belong_to_dictionary(rows, tables):
    for name, bucket in rows.items():
        allowed = {c.name for c in tables[name].columns}
        for row in bucket[:50]:
            assert set(row) <= allowed, f"{name} 出现字典外列 {set(row) - allowed}"


def test_not_null_columns_are_filled(rows, tables):
    for name, bucket in rows.items():
        required = [c.name for c in tables[name].columns if not c.nullable and not c.identity]
        for row in bucket[:200]:
            for column in required:
                assert row.get(column) is not None, f"{name}.{column} 为空"


def test_primary_keys_unique(rows, tables):
    for name, bucket in rows.items():
        pk = next((c.name for c in tables[name].columns if c.primary_key), None)
        if not pk:
            continue
        values = [row[pk] for row in bucket]
        assert len(values) == len(set(values)), f"{name}.{pk} 有重复"
        assert all(v > 0 for v in values), f"{name}.{pk} 出现非正数"


def test_build_is_deterministic(plan, tables):
    first = _build(plan, tables)
    second = _build(plan, tables)
    assert {k: len(v) for k, v in first.items()} == {k: len(v) for k, v in second.items()}
    for name, bucket in first.items():
        assert bucket[:20] == second[name][:20], f"{name} 两次生成不一致"


# --------------------------------------------------------------------------- #
# 生命周期
# --------------------------------------------------------------------------- #
def test_lifecycle_enum_and_time(rows):
    bucket = rows["Pack_RouteProcessLifeCycle"]
    running = 0
    for row in bucket:
        assert row["StepLevel"] in (0, 1)
        assert row["Status"] in (1, 2)
        assert row["ExecutionType"] in (0, 1, 2)
        if row["Status"] == 1:
            # 正在执行的工序：还没有结果，也没有结束时间（不影响实时看板的过滤条件）
            running += 1
            assert row["Result"] is None
            assert row["EndTime"] is None
            assert row["CycleSeconds"] == 0
            continue
        assert row["Result"] in (1, 2, 3, 4)
        if row["EndTime"] is not None:
            assert row["StartTime"] <= row["EndTime"]
            # 与 SQL Server 的 DATEDIFF(SECOND, …) 对齐：先把两端截到整秒再相减，
            # 而不是先减再截（差 1 秒的写法会让灌库后一半的行自相矛盾）。
            start = row["StartTime"].replace(microsecond=0)
            end = row["EndTime"].replace(microsecond=0)
            assert row["CycleSeconds"] == int((end - start).total_seconds())
    assert running < len(bucket) * 0.02, "在制工序行数异常"


def test_lifecycle_children_point_to_parent(rows):
    bucket = rows["Pack_RouteProcessLifeCycle"]
    by_id = {row["Id"]: row for row in bucket}
    children = [row for row in bucket if row["StepLevel"] == 1]
    assert children, "工步明细不能为空"
    for child in children:
        parent = by_id.get(child["ParentId"])
        assert parent is not None, f"工步 {child['Id']} 找不到父工序"
        assert parent["StepLevel"] == 0
        assert parent["BatteryPackCode"] == child["BatteryPackCode"]
        assert parent["ProcessCode"] == child["ProcessCode"]
        assert parent["StartTime"] <= child["StartTime"]
        assert child["EndTime"] <= parent["EndTime"]
    for row in bucket:
        if row["StepLevel"] == 0:
            assert row["ParentId"] == 0


def test_lifecycle_lookup_matches_planner(plan, rows):
    expected = sum(
        1
        for pack in plan.packs
        for step in pack.top_steps
        if step.end is not None and step.status == 2 and step.result != 3
    )
    got = sum(
        1
        for row in rows["Pack_RouteProcessLifeCycle"]
        if row["IsDeleted"] == 0 and row["StepLevel"] == 0
        and row["Status"] == 2 and row["Result"] != 3
    )
    assert got == expected


def test_lifecycle_rework_reference(rows):
    bucket = rows["Pack_RouteProcessLifeCycle"]
    by_id = {row["Id"]: row for row in bucket}
    rework = [row for row in bucket if row["ExecutionType"] != 0]
    assert rework, "应当存在返修/复测记录"
    for row in rework:
        assert row["ReworkId"] in by_id
        assert row["PreviousLifeCycleId"] in by_id
        assert by_id[row["ReworkId"]]["Result"] == 2


# --------------------------------------------------------------------------- #
# 电池包 / 进出站
# --------------------------------------------------------------------------- #
def test_pack_info_matches_plan(plan, rows):
    bucket = rows["Pack_BatteryPackInfo"]
    assert len(bucket) == len(plan.packs)
    by_code = {row["BatteryPackCode"]: row for row in bucket}
    assert len(by_code) == len(bucket)
    for pack in plan.packs:
        row = by_code[pack.code]
        assert row["PackStatus"] == pack.pack_status
        assert row["WorkOrderCode"] == pack.work_order_no
        assert row["ProductType"] == pack.product.code
        if pack.pack_status in (PACK_FINISHED, PACK_SCRAPPED):
            assert row["EndTime"] == pack.end_at
        else:
            assert row["EndTime"] is None


def test_cross_info_pairs(plan, rows):
    bucket = rows["Pack_StationCrossInfo"]
    visits = [(pack, visit) for pack in plan.packs for visit in pack.visits]
    assert len(bucket) == sum(1 if v.out_at is None else 2 for _, v in visits)
    seen: dict[tuple[str, int], set[int]] = {}
    for row in bucket:
        key = (row["BatteryPackCode"], row["Type"])
        assert row["Type"] in (1, 2)
        assert key not in seen.setdefault(key, set())
        seen[key].add(1)
        if row["Type"] == 1:
            assert row["OutBoundTime"] is None
            assert row["InBoundTime"] is not None
        else:
            assert row["OutBoundTime"] >= row["InBoundTime"]


# --------------------------------------------------------------------------- #
# 测试数据 / 工艺数据
# --------------------------------------------------------------------------- #
def test_test_tables_use_ok_ng(rows):
    names = ("Pack_TestEOL", "Pack_TestDCR", "Pack_TestCapacity",
             "Pack_TestProcessInsulate", "Pack_TestSoftFlashing",
             "Pack_TestBoxAir", "Pack_BoxAirFirstCheck")
    ng_total = 0
    for name in names:
        bucket = rows[name]
        assert bucket, f"{name} 为空"
        assert {row["TestResult"] for row in bucket} <= {"OK", "NG"}
        ng_total += sum(1 for row in bucket if row["TestResult"] == "NG")
    assert ng_total > 0, "测试表里必须有 NG 记录，否则看板没有不良品"


def test_capacity_uses_finish_time(rows, tables):
    columns = {c.name for c in tables["Pack_TestCapacity"].columns}
    assert "FinishTime" in columns and "EndTime" not in columns
    for row in rows["Pack_TestCapacity"]:
        assert row["FinishTime"] is not None
        assert row["FinishTime"] >= row["StartTime"]


def test_capacity_yield_is_plausible(plan, rows):
    total = len(rows["Pack_TestCapacity"])
    ng = sum(1 for row in rows["Pack_TestCapacity"] if row["TestResult"] == "NG")
    assert total > 0
    assert 0.005 < ng / total < 0.08


def test_screw_values_in_range(rows):
    bucket = rows["Pack_BatteryScrew"]
    assert bucket
    for row in bucket:
        assert 2.0 <= float(row["Torque"]) <= 12.0
        assert 0.0 <= float(row["Angle"]) <= 800.0
        assert int(row["ScrewBoltNo"]) >= 1


def test_welding_result_is_int(rows):
    for name in ("Pack_Welding", "Pack_WeldingTest", "Pack_BatteryCamera",
                 "Pack_GlueData", "Pack_AppearanceTesting"):
        bucket = rows[name]
        assert bucket, f"{name} 为空"
        assert {int(row["Result"]) for row in bucket} <= {1, 2}


def test_glue_and_box_numbers(rows):
    for row in rows["Pack_GlueData"]:
        assert 0.3 <= float(row["GlueAmountA"]) + float(row["GlueAmountB"]) <= 6.0
        assert float(row["GlueWidth"]) > 0
    for row in rows["Pack_BlockIntoBoxData"]:
        assert 800.0 <= float(row["BBlockForce"]) <= 2600.0


def test_ocv_rows_per_module(plan, rows):
    bucket = rows["Pack_TestOCV"]
    expected = sum(
        1
        for pack in plan.packs
        for step in pack.top_steps
        if step.process.code == "P350" and step.end is not None and step.result != 3
    )
    assert len(bucket) >= expected
    modules = {m.barcode for pack in plan.modules_all() for m in pack.modules} \
        if hasattr(plan, "modules_all") else {m.barcode for p in plan.packs for m in p.modules}
    assert all(row["ModuleCode"] in modules for row in bucket)


# --------------------------------------------------------------------------- #
# 主数据 / 字典 / 设备
# --------------------------------------------------------------------------- #
def test_dictionary_covers_codes(cfg, rows):
    codes = {row["Code"] for row in rows["Basic_DataDictionary"]}
    for cause in cfg.causes:
        assert cause.code in codes, f"停机原因 {cause.code} 未入字典"
    for defect in cfg.defects.values():
        assert defect.code in codes, f"缺陷代码 {defect.code} 未入字典"
    for station in cfg.stations:
        assert station.code in codes


def test_alarm_rows_match_stops(plan, rows):
    assert len(rows["Pack_EquipmentAlarmLog"]) == len(plan.stops)
    codes = {stop.cause.code for stop in plan.stops}
    assert {row["AlarmCode"] for row in rows["Pack_EquipmentAlarmLog"]} == codes
    for row in rows["Pack_EquipmentAlarmLog"]:
        assert row["EndTime"] >= row["StartTime"]


def test_equipment_status_quirk(rows):
    for row in rows["Pack_EquipmentStatus"]:
        assert row["EquipmentStatus"] == row["EquipmentCode"]
        assert row["OnlineMode"] in (0, 1)


def test_work_orders_one_per_day(plan, rows):
    bucket = rows["Factory_WorkOrder"]
    assert len(bucket) == len(plan.day_plans)
    assert {row["WorkOrderCode"] for row in bucket} == {d.work_order_no for d in plan.day_plans}
    for day_plan, row in zip(plan.day_plans, bucket):
        assert row["RequiredQty"] == day_plan.required_qty
        assert row["ProducedQty"] == day_plan.produced_qty


def test_cell_genealogy(plan, rows):
    cells = rows["Module_CellOcvTestData"]
    expected = sum(p.product.cells_per_pack for p in plan.packs)
    assert len(cells) == expected
    barcodes = [row["cell_barcode"] for row in cells]
    assert len(barcodes) == len(set(barcodes))
    pack_codes = {pack.code for pack in plan.packs}
    for row in rows["Module_ModuleInfo"]:
        assert row["ModuleBarcode"].split("-M")[0] in pack_codes
