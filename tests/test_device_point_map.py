# -*- coding: utf-8 -*-
"""``conf/device_point_map.json`` 与 ``core/device_map.py`` 的契约测试。

这份 JSON 是**生成物**（``tools/gen_device_point_map.py`` 产出），但它被时序、
质量、OEE 三族接口同时读 —— 结构一歪，三条线一起崩。所以这里守三件事：

1. 文件能被解析，且形状对；
2. 每个 (设备, 参数) 唯一定位到一个 (表, 列)；
3. 规格限账本里那 14 条 ``Table.Column`` —— 它们是从点位地图反推出来的 ——
   必须全部能映射回某个点位，否则「规范限」页面会出现查不到设备的孤儿行。
"""
from __future__ import annotations

import json

import pytest

from core import device_map
from core.api_errors import ApiError, ErrorCode

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def test_map_file_exists_and_parses() -> None:
    assert device_map.MAP_PATH.exists(), f"缺少 {device_map.MAP_PATH}，先跑 tools/gen_device_point_map.py"
    payload = device_map.reload()
    assert isinstance(payload, dict)
    assert payload.get("devices"), "点位地图里一个设备都没有"
    assert payload.get("line"), "点位地图缺少产线信息"


def test_line_block_matches_mock_config() -> None:
    line = device_map.line()
    assert line["code"], "产线代号为空"
    assert line["timezone"] == "Asia/Shanghai", "时区必须是生产地时区，否则跨零点会错一天"
    assert 0 <= int(line["dayAnchorHour"]) <= 23
    shifts = line.get("shifts") or []
    assert shifts, "没有班次定义"
    # 两个班次必须首尾相接铺满 24h —— 否则 OEE 的时间分母会缺口径
    covered = sum(int(shift["endMinute"]) - int(shift["startMinute"]) for shift in shifts)
    assert covered == 1440, f"班次合计 {covered} 分钟，不是 1440"


def test_every_device_has_usable_points() -> None:
    for item in device_map.devices():
        device_id = item["deviceId"]
        points = item.get("points") or []
        assert points, f"{device_id} 没有任何点位"
        for point in points:
            assert point.get("param"), f"{device_id} 有参数名为空的点位"
            assert point.get("table"), f"{device_id}/{point.get('param')} 没有来源表"
            assert point.get("column"), f"{device_id}/{point.get('param')} 没有来源列"
            # 要么自己的时间列，要么能通过 map 键回填时刻，二者必居其一
            assert point.get("timeColumn") or point.get("timeJoin"), (
                f"{device_id}/{point['param']} 既没有时间列也没有回填路径"
            )


def test_params_unique_per_device() -> None:
    for item in device_map.devices():
        params = [point["param"] for point in item.get("points") or []]
        duplicated = {name for name in params if params.count(name) > 1}
        assert not duplicated, f"{item['deviceId']} 参数名重复：{duplicated}"


def test_origin_lookup_round_trip() -> None:
    count = 0
    for device, point in device_map.iter_points():
        origin = device_map.origin_of(device["deviceId"], point["param"])
        assert origin["table"] == point["table"]
        assert origin["column"] == point["column"]
        assert origin["deviceId"] == device["deviceId"]
        assert origin["param"] == point["param"]
        count += 1
    assert count >= 40, f"点位总数只有 {count}，疑似地图生成不完整"


def test_unknown_device_and_param_raise_with_hint() -> None:
    with pytest.raises(ApiError) as missing_device:
        device_map.require_device("NOPE-01")
    assert missing_device.value.code == ErrorCode.NOT_FOUND
    assert missing_device.value.hint, "404 必须带可读提示，否则前端只能显示空白"

    known = device_map.devices()[0]
    with pytest.raises(ApiError) as missing_param:
        device_map.origin_of(known["deviceId"], "NoSuchParam")
    assert missing_param.value.code == ErrorCode.NOT_FOUND
    assert missing_param.value.hint


def test_spec_ledger_keys_resolve_to_points() -> None:
    """规格限账本里的每条 ``Table.Column`` 都得能找到设备，否则页面上是孤儿行。"""
    from services import spec_store

    covered = {
        (str(point["table"]), str(point["column"]))
        for _device, point in device_map.iter_points()
    }
    orphans = [
        item
        for item in spec_store.list_items()["items"]
        if (str(item.get("table")), str(item.get("column"))) not in covered
    ]
    assert not orphans, "以下规格限找不到对应的设备点位：" + json.dumps(orphans, ensure_ascii=False)
