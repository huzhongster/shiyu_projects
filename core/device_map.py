# -*- coding: utf-8 -*-
"""设备 / 点位目录的只读访问层 —— ``conf/device_point_map.json``。

## 这一层解决什么

长城那边「设备」和「点位」是两个一等公民：InfluxDB 的 measurement 名里就写着
device，tag 里写着 param。华翔的 MES 库没有这个维度 —— 数值列散在 ``Pack_*``
业务表里，唯一的维度列是 ``StationCode``。所以本项目的 device = **工位**，
param = **业务表的数值列**，两者的对应关系落在 ``conf/device_point_map.json``。

这份 JSON 由 ``tools/gen_device_point_map.py`` 从数据字典 + 库内实测分布生成，
**不要手改**：手改的东西没有测试守着，改错了只会表现为「某条曲线突然变平」。
``tests/test_device_point_map.py`` 会在每次跑测试时校验文件与字典是否一致。

## 缓存策略

文件只有几十 KB，解析开销微秒级，但每个请求都解析一遍没必要。这里按
``mtime + size`` 做一次指纹缓存：重新生成文件后无需重启服务即可生效。
"""

from __future__ import annotations

import json
import time
from typing import Any

from core import paths
from core.api_errors import ApiError, ErrorCode

__all__ = [
    "MAP_PATH",
    "reload",
    "payload",
    "line",
    "devices",
    "device",
    "points",
    "point",
    "resolve",
    "iter_points",
    "param_index",
    "origin_of",
]

MAP_PATH = paths.CONF_DIR / "device_point_map.json"

#: (mtime, size) → 解析结果。文件一改指纹即变，缓存自动失效。
_CACHE: dict[str, Any] = {"fingerprint": None, "payload": None}


def reload() -> dict[str, Any]:
    """强制丢弃缓存（测试与 ``--check`` 用）。"""
    _CACHE["fingerprint"] = None
    _CACHE["payload"] = None
    return payload()


def payload() -> dict[str, Any]:
    try:
        stat = MAP_PATH.stat()
    except OSError:
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "设备点位目录缺失：conf/device_point_map.json",
            hint="/root/anaconda3/envs/shiyu/bin/python tools/gen_device_point_map.py",
        ) from None
    fingerprint = (int(stat.st_mtime), int(stat.st_size))
    if _CACHE["fingerprint"] == fingerprint and _CACHE["payload"] is not None:
        return _CACHE["payload"]
    try:
        data = json.loads(MAP_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ApiError(
            ErrorCode.STORE_UNAVAILABLE,
            "设备点位目录无法解析",
            detail=str(exc),
            hint="/root/anaconda3/envs/shiyu/bin/python tools/gen_device_point_map.py",
        ) from None
    if not isinstance(data, dict) or not isinstance(data.get("devices"), list):
        raise ApiError(ErrorCode.STORE_UNAVAILABLE, "设备点位目录结构不合法")
    _CACHE["fingerprint"] = fingerprint
    _CACHE["payload"] = data
    return data


def line() -> dict[str, Any]:
    return dict(payload().get("line") or {})


def devices() -> list[dict[str, Any]]:
    return list(payload().get("devices") or [])


def device(device_id: str) -> dict[str, Any] | None:
    needle = str(device_id or "").strip()
    if not needle:
        return None
    for item in devices():
        if str(item.get("deviceId") or "") == needle:
            return item
    lowered = needle.lower()
    for item in devices():
        if str(item.get("deviceId") or "").lower() == lowered:
            return item
    return None


def require_device(device_id: str) -> dict[str, Any]:
    item = device(device_id)
    if item is None:
        known = ", ".join(str(d.get("deviceId")) for d in devices())
        raise ApiError(
            ErrorCode.NOT_FOUND,
            f"未知设备：{device_id}",
            hint=f"可用设备：{known}",
        )
    return item


def points(device_id: str) -> list[dict[str, Any]]:
    return list(require_device(device_id).get("points") or [])


def point(device_id: str, param: str) -> dict[str, Any] | None:
    item = device(device_id)
    if item is None:
        return None
    needle = str(param or "").strip()
    if not needle:
        return None
    for entry in item.get("points") or []:
        if str(entry.get("param") or "") == needle:
            return entry
    lowered = needle.lower()
    for entry in item.get("points") or []:
        if str(entry.get("param") or "").lower() == lowered:
            return entry
    return None


def resolve(device_id: str, param: str) -> dict[str, Any]:
    """取点位定义；设备或点位不存在时抛 404（带可用清单，方便排错）。"""
    entry = point(device_id, param)
    if entry is not None:
        return entry
    names = [str(item.get("param")) for item in points(device_id)]
    raise ApiError(
        ErrorCode.NOT_FOUND,
        f"{device_id} 没有点位：{param}",
        hint=f"可用点位：{', '.join(names[:30])}",
    )


def iter_points() -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """``[(device, point), ...]`` —— 覆盖率、批量计算用。"""
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for item in devices():
        for entry in item.get("points") or []:
            out.append((item, entry))
    return out


def param_index() -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """``param`` → (device, point)。仅当 param 在全库唯一时可用。"""
    index: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    duplicated: set[str] = set()
    for item, entry in iter_points():
        key = str(entry.get("param") or "")
        if key in index:
            duplicated.add(key)
        index[key] = (item, entry)
    for key in duplicated:
        index.pop(key, None)
    return index


def origin_of(device_id: str, param: str) -> dict[str, Any]:
    """给质量层用：``{table, column, filter, timeColumn, timeJoin, param, deviceId}``。"""
    entry = resolve(device_id, param)
    return {
        "deviceId": str(device_id),
        "param": str(entry.get("param")),
        "table": str(entry.get("table")),
        "column": str(entry.get("column")),
        "filter": str(entry.get("filter") or ""),
        "timeColumn": str(entry.get("timeColumn") or ""),
        "timeJoin": entry.get("timeJoin"),
        "unit": str(entry.get("unit") or ""),
        "propertyName": str(entry.get("propertyName") or entry.get("param")),
    }


def generated_at() -> str:
    return str(payload().get("generatedAt") or "")


def age_seconds() -> float:
    try:
        return max(0.0, time.time() - MAP_PATH.stat().st_mtime)
    except OSError:
        return -1.0
