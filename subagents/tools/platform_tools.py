# -*- coding: utf-8 -*-
"""平台事实工具：数据源就绪度、设备目录、点位时序。

这些工具回答的是「现在到底有没有数据、有哪些设备/点位、点位最近怎么样」。
它们不替代领域分析，但所有领域代理在给出「0 / 无异常 / 正常」之前，都应该
先用 ``data_source_status`` 确认数据源不是空的。

设备与点位来自 ``conf/device_point_map.json``（当前 22 台设备 / 113 个点位，其中 62 个可统计），
时序来自 ``core/ts_source.py`` 的只读取数，不直接暴露 SQL。
"""
from __future__ import annotations

import threading
import time
from typing import Any

from subagents.core.tooling import tool

#: 默认检查的核心表。覆盖计划、停机、质量、物料与电芯来料。
DEFAULT_TABLES = (
    "Pack_BatteryPackInfo",
    "Pack_RouteProcessLifeCycle",
    "Pack_EquipmentAlarmLog",
    "Pack_ButtonCallRecord",
    "Pack_TestEOL",
    "Pack_BatteryScrew",
    "Pack_GlueData",
    "Pack_WeldingTest",
    "Pack_BatteryMaterial",
    "Module_CellIncomingData",
)

_COUNT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_COUNT_TTL = 60.0
_COUNT_LOCK = threading.Lock()


def _num(value: Any, digits: int = 0) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _fail(exc: Exception) -> str:
    detail = getattr(exc, "message", "") or str(exc)
    hint = getattr(exc, "hint", "") or ""
    lines = [f"取数失败：{detail}"]
    if hint:
        lines.append(f"提示：{hint}")
    lines.append("不要在没有数据的情况下编造结论，请如实说明缺什么。")
    return "\n".join(lines)


def _status(count: int | None) -> tuple[str, str]:
    if count is None:
        return "unavailable", "不可用"
    if count == 0:
        return "empty", "空表"
    if count < 100:
        return "thin", "样本偏少"
    return "ready", "可用"


def _table_counts(tables: tuple[str, ...]) -> dict[str, Any]:
    """一次 UNION ALL 取多张表的行数；失败时回退逐表并记录不可用原因。"""
    from services import data_service

    key = ",".join(tables)
    now = time.time()
    with _COUNT_LOCK:
        hit = _COUNT_CACHE.get(key)
    if hit and now - hit[0] < _COUNT_TTL:
        return hit[1]

    parts = [
        f"SELECT '{name}' AS table_name, COUNT(*) AS rows FROM [{name}]"
        for name in tables
    ]
    sql = "\nUNION ALL\n".join(parts)
    payload: dict[str, Any] = {"ok": True, "rows": {}, "error": ""}
    try:
        result = data_service.query(sql, max_rows=len(tables))
        for row in result.get("rows") or []:
            payload["rows"][str(row.get("table_name"))] = int(row.get("rows") or 0)
    except Exception as exc:  # noqa: BLE001 - 逐表回退，单表失败不拖垮整体
        payload["ok"] = False
        payload["error"] = f"{type(exc).__name__}: {exc}"
        for name in tables:
            try:
                row = data_service.query(
                    f"SELECT COUNT(*) AS rows FROM [{name}]", max_rows=1
                ).get("rows") or []
                payload["rows"][name] = int((row[0] if row else {}).get("rows") or 0)
            except Exception as inner:  # noqa: BLE001
                payload["rows"][name] = None
                payload.setdefault("errors", {})[name] = f"{type(inner).__name__}: {inner}"
    with _COUNT_LOCK:
        _COUNT_CACHE[key] = (now, payload)
    return payload


@tool
def data_source_status(tables: str = "") -> str:
    """检查核心 MES 数据源行数与可用性，回答「为什么页面没有数据 / 能不能算」。

    参数：
    * tables：逗号分隔的表名；留空检查默认 10 张核心表（计划、停机、质量、物料、电芯）。

    返回每张表的行数与状态（可用 / 空表 / 样本偏少 / 不可用）。当前真实库中
    ``Pack_EquipmentAlarmLog`` 和 ``Pack_ButtonCallRecord`` 通常为 0 行，这是
    停机分析页必须显示空态、OEE 改用工序间隔推断的原因。
    """
    try:
        from services import data_service

        available = data_service.available()
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    if not available.get("configured") or available.get("reason"):
        return "\n".join(
            [
                "## 数据源就绪度",
                f"- 数据库不可用：{available.get('reason') or '未配置'}",
                f"- 驱动：{', '.join(available.get('drivers') or []) or '无'}",
                "> 不要因此给出 0 或「正常」结论；先修数据库连接。",
            ]
        )

    requested = [
        name.strip() for name in str(tables or "").replace(";", ",").split(",")
        if name.strip()
    ] if tables else list(DEFAULT_TABLES)
    payload = _table_counts(tuple(requested))

    lines = ["## 数据源就绪度"]
    counts = payload.get("rows") or {}
    ready = empty = thin = unavailable = 0
    lines.append("| 表 | 行数 | 状态 |")
    lines.append("| --- | ---: | --- |")
    for name in requested:
        count = counts.get(name)
        code, label = _status(count)
        if code == "ready":
            ready += 1
        elif code == "empty":
            empty += 1
        elif code == "thin":
            thin += 1
        else:
            unavailable += 1
        lines.append(f"| `{name}` | {_num(count)} | {label} |")
    lines.append(
        f"\n合计：可用 {ready} / 空表 {empty} / 样本偏少 {thin} / 不可用 {unavailable}"
    )
    if not payload.get("ok"):
        lines.append(f"> UNION 查询失败，已逐表回退：{payload.get('error')}")
        for name, error in (payload.get("errors") or {}).items():
            lines.append(f"> - `{name}`：{error}")

    alarm = counts.get("Pack_EquipmentAlarmLog")
    call = counts.get("Pack_ButtonCallRecord")
    if alarm == 0 or call == 0:
        lines.append("### 已知空数据源")
        parts = []
        if alarm == 0:
            parts.append("`Pack_EquipmentAlarmLog` = 0")
        if call == 0:
            parts.append("`Pack_ButtonCallRecord` = 0")
        lines.append("- " + "，".join(parts))
        lines.append(
            "- 停机分析页必须显示「当前库没有报警事件 / 呼叫记录」，"
            "不能显示 0 停机或 728 条旧 mock 文案。"
        )
        lines.append(
            "- OEE 的停机来源会自动降级为工序间隔推断；回答时要标明「推断，非报警事件」。"
        )
    if empty and empty == len(requested):
        lines.append("> 所有检查表都为空：先确认时间窗、数据导入和只读账号权限，不要下业务结论。")
    lines.append("> 行数为 0 表示没有数据，不表示业务指标为 0。")
    return "\n".join(lines)


@tool
def list_mes_devices(keyword: str = "", kind: str = "") -> str:
    """列出数据底座中的真实设备/工位目录（默认当前 22 台），可按关键词或类型筛选。

    参数：
    * keyword：匹配设备号、设备名、类型或设备清单。
    * kind：设备类型关键字，如 ``pack`` / ``module``（按目录中的 deviceKind 匹配）。

    返回设备号、名称、类型、工位数、点位数、行数与所属产线。回答「有哪些设备」
    或前端设备下拉应以此为准，不要使用旧 mock 的四工位名单。
    """
    try:
        from core import ts_source

        payload = ts_source.list_devices(keyword=keyword, kind=kind)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    devices = payload.get("devices") or []
    summary = payload.get("summary") or {}
    line = payload.get("line") or {}
    lines = ["## 设备目录"]
    lines.append(
        f"产线 {line.get('name') or line.get('code') or '—'}；"
        f"设备 {_num(summary.get('device_count'))} 台 / 点位 "
        f"{_num(summary.get('point_count'))} 个 / 记录 "
        f"{_num(summary.get('row_count'))} 行"
    )
    if not devices:
        lines.append("（没有匹配设备）")
        return "\n".join(lines)
    lines.append("| 设备号 | 名称 | 类型 | 工位 | 点位 | 记录行 |")
    lines.append("| --- | --- | --- | --- | ---: | ---: |")
    for item in devices:
        lines.append(
            f"| `{item.get('deviceId')}` | {item.get('deviceName') or '—'} "
            f"| {item.get('deviceKindName') or item.get('deviceKind') or '—'} "
            f"| {item.get('workstationCode') or '—'} "
            f"| {_num(item.get('pointCount'))} | {_num(item.get('rowCount'))} |"
        )
    lines.append("> 设备目录来自 `conf/device_point_map.json`；旧四工位名单已废弃。")
    return "\n".join(lines)


@tool
def list_device_points(
    device_id: str,
    keyword: str = "",
    usable_only: bool = False,
    live: bool = False,
) -> str:
    """列出某台设备/工位的点位定义与数据源表列。

    参数：
    * device_id：设备号，如 ``P0260A``；先用 ``list_mes_devices`` 查。
    * keyword：匹配点位名、属性名、表名或列名。
    * usable_only：只看可统计点位（剔除文本/不可分析列）。
    * live：同时取每个点位的最新值（会增加查询次数）。

    返回点位、属性、单位、来源表.列、是否可统计、记录行数；需要数值分布时再调用
    ``device_point_stats``。
    """
    try:
        from core import ts_source

        payload = ts_source.list_points(
            device_id, keyword=keyword, usable_only=usable_only, live=live
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    points = payload.get("points") or []
    summary = payload.get("summary") or {}
    lines = [
        "## 设备点位",
        f"{payload.get('deviceId')} {payload.get('deviceName') or ''}；"
        f"点位 {_num(summary.get('point_count'))}（可统计 "
        f"{_num(summary.get('analyzable_point_count'))}，展示 "
        f"{_num(summary.get('shown'))}）",
    ]
    if not points:
        lines.append("（没有匹配点位）")
        return "\n".join(lines)
    lines.append("| 点位 | 属性 | 单位 | 来源 | 可统计 | 行数 |")
    lines.append("| --- | --- | --- | --- | --- | ---: |")
    for item in points[:60]:
        source = item.get("source") or {}
        lines.append(
            f"| `{item.get('param')}` | {item.get('propertyName') or '—'} "
            f"| {item.get('unit') or '—'} "
            f"| `{source.get('table') or '—'}.{source.get('column') or '—'}` "
            f"| {'是' if item.get('usableForStatistics') else '否'} "
            f"| {_num(item.get('rowCount'))} |"
        )
    if len(points) > 60:
        lines.append(f"> 另有 {len(points) - 60} 个点位未展示，请加 keyword 收窄。")
    return "\n".join(lines)


@tool
def device_point_stats(
    device_id: str,
    params: str = "",
    start: str = "",
    stop: str = "",
) -> str:
    """查询设备点位的窗口统计（n / 均值 / 最小 / 最大 / 标准差）。

    参数：
    * device_id：设备号。
    * params：逗号分隔点位名；留空取该设备全部点位。
    * start / stop：时间窗口，默认最近 7 天。

    只返回统计量，不返回原始行；需要趋势时用 ``device_point_series``。
    """
    try:
        from core import ts_source

        payload = ts_source.stats(device_id, params=params, start=start, stop=stop)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    stats = payload.get("stats") or {}
    lines = [
        "## 点位统计",
        f"{payload.get('deviceId')}；窗口 {payload.get('start')} → {payload.get('stop')}",
    ]
    if not stats:
        lines.append("（没有匹配点位）")
        return "\n".join(lines)
    lines.append("| 点位 | n | 均值 | 最小 | 最大 | 标准差 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for name, item in stats.items():
        lines.append(
            f"| `{name}` | {_num(item.get('n'))} | {_num(item.get('mean'), 4)} "
            f"| {_num(item.get('min'), 4)} | {_num(item.get('max'), 4)} "
            f"| {_num(item.get('stdev'), 4)} |"
        )
    empty = [name for name, item in stats.items() if not item.get("n")]
    if empty:
        lines.append(f"> 窗口内无数据点位：{'、'.join(empty[:8])}；空 ≠ 0。")
    return "\n".join(lines)


@tool
def device_point_series(
    device_id: str,
    param: str,
    start: str = "",
    stop: str = "",
    limit: int = 200,
) -> str:
    """查询单点位的时序摘要与少量样本点（不返回大结果集）。

    参数：
    * device_id / param：设备号与点位名。
    * start / stop：时间窗口；留空由底层默认。
    * limit：最多读取的原始行数，默认 200。

    返回点数、原始行数、首末样本和最多 10 个代表点；完整曲线应在前端查看或导出 CSV。
    """
    try:
        from core import ts_source

        payload = ts_source.series(
            device_id, param, start=start, stop=stop, limit=limit
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)

    points = payload.get("points") or []
    lines = [
        "## 点位时序",
        f"{payload.get('deviceId')} / `{payload.get('param')}`（{payload.get('unit') or '—'}）；"
        f"点数 {_num(payload.get('n'))}，原始行 {_num(payload.get('rawCount'))}"
        f"{'，已按时刻合并' if payload.get('collapsed') else ''}",
    ]
    if not points:
        lines.append("（窗口内没有数据；空 ≠ 0）")
        return "\n".join(lines)
    step = max(1, len(points) // 10)
    sample = points[::step][:10]
    if points[-1] not in sample:
        sample.append(points[-1])
    lines.append("| 时刻 | 值 |")
    lines.append("| --- | ---: |")
    for item in sample:
        lines.append(f"| {item.get('t')} | {_num(item.get('v'), 4)} |")
    lines.append(
        f"> 仅展示 {len(sample)}/{len(points)} 个代表点；完整曲线请用前端点位趋势或导出。"
    )
    return "\n".join(lines)


PLATFORM_TOOLS = [
    data_source_status,
    list_mes_devices,
    list_device_points,
    device_point_stats,
    device_point_series,
]
