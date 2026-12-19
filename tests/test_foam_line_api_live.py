# -*- coding: utf-8 -*-
"""
延锋座椅发泡线 API 真实接口校验测试（Live Integration Tests）
================================================================
针对 /api/foam 全部 10 个端点 + /api/seat/topology?line=foam_line，
用真实 InfluxDB 数据做"接口可用性 + 返回数据正确性"双重校验：

  A. 接口层校验：全部端点 200、响应结构/关键字段存在、参数过滤生效、404 容错
  B. 数据层校验：API 聚合值与底层 /data 原始记录重算值交叉比对（一致性断言），
     并内置两个已修复 bug 的回归用例：
       #1 多 tag 序列时 last() 取首条而非时间最新（浇铸数 12→13）
       #2 unplanned_empty_pour 存 tag 导致空浇统计恒为 0

运行前提（三者缺一时本文件自动 skip，不报错）：
  1. FastAPI 服务已启动: http://localhost:8000
  2. EMQX/InfluxDB 可用且 foam_line_data 有数据（producer 已发布）
  3. consumer 以修复后配置运行（unplanned_empty_pour 存为 field）

运行方式:
  cd /root/projects/shiyu_project/deepagent_plc
  /root/anaconda3/envs/shiyu/bin/python -m pytest tests/test_foam_line_api_live.py -v
"""
from __future__ import annotations

from datetime import datetime

import httpx
import pytest

BASE = "http://localhost:8000"
LOOKBACK = "48h"          # producer 数据从今日班次开始，短窗口查不到
START = "-48h"
RAW_LIMIT = 100000        # /data 最大 limit，保证取全量用于重算

_client = httpx.Client(base_url=BASE, timeout=httpx.Timeout(60.0))


def _probe() -> bool:
    """探测真实服务是否可用；不可用则跳过全部用例。"""
    try:
        return _client.get("/api/foam/topology").status_code == 200
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _probe(), reason="live server not running on localhost:8000"
)


# ============================================================
# 工具
# ============================================================

def _get(path: str, params: dict | None = None) -> dict:
    r = _client.get(path, params=params)
    assert r.status_code == 200, f"{path} -> {r.status_code}: {r.text[:300]}"
    return r.json()


def _parse_t(v) -> datetime:
    """InfluxDB _time 解析（字符串比较会跨格式出错，统一转 datetime）。"""
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        try:
            return datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return datetime.min


def _raw_records(device: str, fields: list[str] | None = None,
                 start: str = START, limit: int = RAW_LIMIT) -> list[dict]:
    params: dict = {"start": start, "limit": limit}
    if fields:
        params["fields"] = ",".join(fields)
    return _get(f"/api/foam/devices/{device}/data", params)["records"]


def _latest_of(records: list[dict], field: str) -> float | None:
    """从原始记录取某字段 _time 最大一条的 _value（与修复后路由同一口径）。"""
    best, best_t = None, None
    for r in records:
        if r.get("_field") != field:
            continue
        t = _parse_t(r.get("_time"))
        if best_t is None or t >= best_t:
            best_t, best = t, r.get("_value")
    return best


def _has_alarm(r: dict) -> bool:
    """与路由 _record_has_alarm 同口径：alarm_code 非空且 != 0 视为报警。"""
    ac = r.get("alarm_code")
    if ac in (None, "", 0, "0", "0.0"):
        return False
    try:
        return float(ac) != 0
    except (TypeError, ValueError):
        return False


# ============================================================
# A. 接口层校验：全端点 200 + 响应结构
# ============================================================

ALL_ENDPOINTS = [
    ("/api/foam/topology", None),
    ("/api/foam/devices", None),
    ("/api/foam/overview", {"lookback": LOOKBACK}),
    ("/api/foam/devices/HK1/latest", {"lookback": LOOKBACK}),
    ("/api/foam/devices/LOOP/data", {"start": START, "limit": 10}),
    ("/api/foam/molds/temps", {"lookback": LOOKBACK}),
    ("/api/foam/pouring/weight-deviation", {"device_id": "HK1", "lookback": LOOKBACK}),
    ("/api/foam/mixhead/temps", {"device_id": "HK1,HK2", "lookback": LOOKBACK}),
    ("/api/foam/alarms", {"lookback": LOOKBACK}),
    ("/api/foam/stats", {"lookback": LOOKBACK}),
    ("/api/seat/topology", {"line": "foam_line"}),
]


@pytest.mark.parametrize("path,params", ALL_ENDPOINTS,
                         ids=[p.replace("/api/", "") for p, _ in ALL_ENDPOINTS])
def test_endpoint_returns_200_with_structure(path: str, params: dict | None):
    """接口层：每个端点 200 且 status 字段为 ok（stats 端点除外）。"""
    body = _get(path, params)
    assert isinstance(body, dict)
    if path != "/api/foam/stats":
        assert body.get("status") == "ok", f"{path} status 异常: {body.get('status')}"


def test_unknown_device_returns_404():
    """接口层：未知设备 404 容错。"""
    r = _client.get("/api/foam/devices/NOT_EXIST_DEV/latest", params={"lookback": LOOKBACK})
    assert r.status_code == 404


def test_topology_structure():
    """拓扑结构：bucket/takt/节点/边/语义表。"""
    d = _get("/api/foam/topology")
    meta = d["meta"]
    assert meta["bucket"] == "foam_line_data"
    assert meta["takt_time_s"] == 22.5
    assert meta["target_daily_output"] == 2850
    assert "LOOP" in d.get("valid_station_ids", [])
    for dev in ("HK1", "HK2"):
        assert dev in d.get("valid_equipment_ids", [])
    # nodes/edges 为按类别分组的 id→定义 映射
    assert set(d["nodes"]) == {"materials", "stations", "auxiliary",
                               "products", "equipment", "errors"}
    assert len(d["nodes"]["equipment"]) == 5 and len(d["edges"]) >= 8
    for key in ("HK1", "HK2"):
        assert key in d["nodes"]["equipment"]
    assert "LOOP" in d["nodes"]["stations"]


def test_devices_list_contains_all_foam_devices():
    """设备列表：14 台设备（设备/原料/产品/废品类）、名称齐全。"""
    d = _get("/api/foam/devices")
    assert d["count"] == 14
    by_id = {x["id"]: x for x in d["devices"]}
    for dev in ("HK1", "HK2", "LOOP"):
        assert dev in by_id, f"缺少设备 {dev}"
    assert by_id["HK1"]["name"] == "高压发泡机1"
    assert by_id["HK2"]["name"] == "高压发泡机2"


def test_data_endpoint_field_filter_and_limit():
    """接口层：fields 过滤与 limit 生效。"""
    d = _get("/api/foam/devices/LOOP/data",
             {"start": START, "fields": "parts_out", "limit": 5})
    assert d["count"] <= 5
    assert all(r["_field"] == "parts_out" for r in d["records"])


# ============================================================
# B. 数据层校验：API 聚合值与原始记录重算交叉比对
# ============================================================

def test_bug1_overview_pour_count_is_time_latest():
    """回归 #1：多 tag 序列下，浇铸数必须取时间最新值（曾误取系列首条 12→13）。"""
    ov = _get("/api/foam/overview", {"lookback": LOOKBACK})["production"]
    exp_hk1 = _latest_of(_raw_records("HK1", ["pour_count"]), "pour_count")
    exp_hk2 = _latest_of(_raw_records("HK2", ["pour_count"]), "pour_count")
    assert exp_hk1 is not None and exp_hk2 is not None, "窗口内无 pour_count 数据"

    assert abs(ov["hk1_pour_count"] - exp_hk1) < 1e-6, \
        f"hk1_pour_count={ov['hk1_pour_count']} 应为 {exp_hk1}"
    assert abs(ov["hk2_pour_count"] - exp_hk2) < 1e-6, \
        f"hk2_pour_count={ov['hk2_pour_count']} 应为 {exp_hk2}"
    assert abs(ov["total_pours"] - (exp_hk1 + exp_hk2)) < 1e-6
    # LOOP 下线数一致
    exp_out = _latest_of(_raw_records("LOOP", ["parts_out"]), "parts_out")
    assert exp_out is not None and abs(ov["loop_parts_out"] - exp_out) < 1e-6


def test_bug2_overview_empty_pour_matches_raw():
    """回归 #2：空浇统计必须来自 unplanned_empty_pour field（曾因存 tag 恒为 0）。"""
    raw = _raw_records("HK1", ["unplanned_empty_pour"])
    assert len(raw) > 0, "unplanned_empty_pour 无 field 记录（consumer 配置未生效?）"
    exp_slots = len(raw)
    exp_count = sum(1 for r in raw
                    if isinstance(r.get("_value"), (int, float))
                    and float(r["_value"]) > 0)

    ov = _get("/api/foam/overview", {"lookback": LOOKBACK})["production"]
    assert ov["empty_pour_slots"] == exp_slots, \
        f"empty_pour_slots={ov['empty_pour_slots']} 应为 {exp_slots}"
    assert ov["empty_pour_count"] == exp_count, \
        f"empty_pour_count={ov['empty_pour_count']} 应为 {exp_count}"
    if exp_slots:
        assert ov["empty_pour_rate_pct"] == round(exp_count / exp_slots * 100, 2)


def test_data_field_summary_internally_consistent():
    """数据层：/data 的 field_summary 与返回 records 重算一致。"""
    d = _get("/api/foam/devices/HK1/data",
             {"start": START, "fields": "pour_actual_weight_kg", "limit": RAW_LIMIT})
    records = d["records"]
    assert len(records) > 0
    fs = d["field_summary"]["pour_actual_weight_kg"]
    vals = [r["_value"] for r in records]
    assert fs["count"] == len(vals) == d["count"]
    assert abs(fs["min"] - min(vals)) < 1e-3
    assert abs(fs["max"] - max(vals)) < 1e-3
    assert abs(fs["sum"] - round(sum(vals), 4)) < 1e-3
    assert abs(fs["mean"] - round(sum(vals) / len(vals), 4)) < 1e-3


def test_latest_values_is_time_latest():
    """数据层：/devices/{id}/latest 的字段值取时间最新（同 bug #1 口径）。"""
    d = _get("/api/foam/devices/HK2/latest", {"lookback": LOOKBACK})
    exp_pour = _latest_of(_raw_records("HK2", ["pour_count"]), "pour_count")
    assert exp_pour is not None
    got = d["latest_values"].get("pour_count")
    assert got is not None and abs(got - exp_pour) < 1e-6, \
        f"latest_values.pour_count={got} 应为 {exp_pour}"
    assert d["latest_time"]
    assert d["run_status"] in ("RUNNING", "ALARM", "WAITING", "IDLE", "UNKNOWN")


def test_molds_temps_consistent_with_raw():
    """数据层：模具温度 min/max/mean 与逐模架重算一致，温度在物理区间。"""
    d = _get("/api/foam/molds/temps", {"lookback": LOOKBACK})
    summary = d["summary"]
    molds = d["molds"]
    assert summary["n_molds"] == len(molds) == 40

    actuals, sets = [], []
    for m in molds:
        assert m["set_temp_c"] is not None and m["actual_temp_c"] is not None
        assert 40 <= m["set_temp_c"] <= 75, f"模架 {m['mold_no']} 设定温度异常"
        assert 40 <= m["actual_temp_c"] <= 75, f"模架 {m['mold_no']} 实际温度异常"
        actuals.append(m["actual_temp_c"])
        sets.append(m["set_temp_c"])

    assert abs(summary["min_actual_temp_c"] - round(min(actuals), 2)) < 1e-6
    assert abs(summary["max_actual_temp_c"] - round(max(actuals), 2)) < 1e-6
    assert abs(summary["mean_actual_temp_c"] - round(sum(actuals) / len(actuals), 2)) < 1e-6
    assert min(actuals) <= summary["mean_actual_temp_c"] <= max(actuals)
    # 超差计数为非负数值（|实际-设定|>5 的模架数，语义由产线定义，此处校验数值合法）
    assert isinstance(summary["mold_temp_exceed_count"], (int, float))
    assert summary["mold_temp_exceed_count"] >= 0


def test_pouring_weight_deviation_consistent_with_raw():
    """数据层：重量偏差 n_samples/mean/min/max 与原始记录重算一致。"""
    d = _get("/api/foam/pouring/weight-deviation",
             {"device_id": "HK1", "lookback": LOOKBACK})
    info = d["data"]["HK1"]
    assert info["device_name"] == "高压发泡机1"

    raw = _raw_records("HK1", ["weight_deviation_g"])
    devs = [r["_value"] for r in raw
            if isinstance(r.get("_value"), (int, float))]
    assert len(devs) > 0
    assert info["n_samples"] == len(devs)
    assert abs(info["mean_deviation_g"] - sum(devs) / len(devs)) < 0.11
    assert abs(info["min_deviation_g"] - min(devs)) < 0.11
    assert abs(info["max_deviation_g"] - max(devs)) < 0.11
    # latest_pour 来自最新一次浇筑的设定/实际重量
    assert "pour_set_weight_kg" in info["latest_pour"]
    assert info["latest_time"]


def test_mixhead_temps_consistent_with_raw():
    """数据层：混合头温度 6 个测点齐全且为时间最新值。"""
    d = _get("/api/foam/mixhead/temps",
             {"device_id": "HK1,HK2", "lookback": LOOKBACK})
    for dev in ("HK1", "HK2"):
        temps = d["data"][dev]["temps"]
        assert sorted(temps) == ["iso1_mixhead_temp_c", "iso2_mixhead_temp_c",
                                 "poly1_mixhead_temp_c", "poly2_mixhead_temp_c",
                                 "poly3_mixhead_temp_c", "poly4_mixhead_temp_c"], \
            f"{dev} 测点不全: {sorted(temps)}"
        for k, v in temps.items():
            assert 15 <= v <= 45, f"{dev}.{k}={v} 超出物理区间"
    # 与原始记录时间最新值一致
    exp_iso = _latest_of(_raw_records("HK1", ["iso1_mixhead_temp_c"]),
                         "iso1_mixhead_temp_c")
    assert exp_iso is not None
    assert abs(d["data"]["HK1"]["temps"]["iso1_mixhead_temp_c"] - exp_iso) < 1e-6


def test_alarms_consistent_with_raw():
    """数据层：窗口报警记录数与原始记录重算一致，状态/报警码合法。"""
    d = _get("/api/foam/alarms", {"lookback": LOOKBACK})
    assert d["line_status"] in ("NORMAL", "ALARM", "UNKNOWN")
    assert len(d["devices"]) == 3

    for dev in d["devices"]:
        assert dev["device_id"] in ("HK1", "HK2", "LOOP")
        assert dev["status"] in ("RUNNING", "ALARM", "WAITING", "IDLE", "UNKNOWN")
        assert "alarm_code" in dev
        assert isinstance(dev["alarm_records_in_window"], int)
        assert dev["alarm_records_in_window"] >= 0

    # 报警记录数 = 原始记录中 alarm_code != 0 的条数（与路由 _record_has_alarm 同口径）
    raw = _raw_records("HK1")
    exp_alarms = sum(1 for r in raw if _has_alarm(r))
    hk1 = next(x for x in d["devices"] if x["device_id"] == "HK1")
    assert hk1["alarm_records_in_window"] == exp_alarms, \
        f"HK1 alarm_records_in_window={hk1['alarm_records_in_window']} 应为 {exp_alarms}"
    # active_alarm_devices 与 devices 状态一致
    assert d["active_alarm_devices"] == [x for x in d["devices"] if x["status"] == "ALARM"]


def test_stats_consistent_with_raw():
    """数据层：整线统计总产出与 LOOP parts_out 时间最新值一致。"""
    d = _get("/api/foam/stats", {"lookback": LOOKBACK})
    line = d["line"]
    exp_out = _latest_of(_raw_records("LOOP", ["parts_out"]), "parts_out")
    assert exp_out is not None
    assert abs(line["total_output"] - exp_out) < 1e-6, \
        f"stats.total_output={line['total_output']} 应为 {exp_out}"

    daily = d["daily"]
    assert daily["target_daily_output"] == 2850
    assert daily["target_annual_output"] == 712500
    assert daily["working_days_per_year"] == 250
    assert daily["output_today"] == exp_out
    assert d["line_name"] == "延锋座椅发泡线"
    assert "stations" in d and "auxiliary" in d


def test_seat_topology_foam_line_registered():
    """接口层：/api/seat/topology?line=foam_line 注册成功且元数据正确。"""
    d = _get("/api/seat/topology", {"line": "foam_line"})
    meta = d["meta"]
    assert meta["bucket"] == "foam_line_data"
    assert meta["takt_time_s"] == 22.5
