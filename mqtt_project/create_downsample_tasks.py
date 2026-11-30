#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""降采样任务生成器 —— 把「查询要等多久」和「一年存多少行」从原始表里解耦出来。

为什么需要它
------------
``equipment_ts`` 一年 365 天全量原始数据约 **7700 万行**（208,527 行/天）。
看板/SPC 一旦要跨月趋势，Flux 就得扫过整个范围；InfluxDB 2.x OSS 没有连续查询，
官方推荐的做法是 **Task + aggregateWindow + to()** 定时物化到分钟表。

但「所有点位一律降采样」是错的 —— 本工程的 78 个点位里：

* **53 个点位本身就是 60s 上报一次**（1440 行/天），1 分钟降采样等于原地转圈；
* **3 个点位全是 ``-1e7`` 无效值**，落在 ``equipment_ts_reject``，不在主表；
* **3 个点位是 40.5s~59.5s 上报**，压到 1 分钟只能省 5%~10%，却引入窗口边界误差；
* 真正值得降采样的只有 **p50 间隔 < 30s 的 8 个点位**：95,974 行/天 → 11,520 行/天。

所以本工具**从词典反推**应包含哪些点位，而不是拍脑袋全量：

* 候选条件：``stats.intervalP50Ms < --max-interval-ms``（默认 30000）
* 聚合函数：取该点位的 ``aggregation`` 字段（``mean`` = 瞬时测量，``last`` = 设定值/状态）
* 输出：按聚合函数分成若干 **Task**，每个 Task 内置精确的 ``(deviceId, paramCode)`` 白名单

同时输出 ``sampleCount`` 字段 —— 没有样本数就无法判断「这一分钟的均值是 60 个点算出来的，
还是 1 个点算出来的」，跨点位对比会失真。

为什么不把 ``shift`` 一起物化
------------------------------
``shift`` 是 ``equipment_ts`` 的 field（不是 tag）。分钟表的 ``_time`` 已经是窗口起点，
班次用 ``hour(t: r._time)`` 现算即可（见 ``tsdb_schema.FLUX_SHIFT_EXPR``），
物化一份反而是第二份真源。

用法::

    # 1) 先看选了哪些点位、生成的 Flux 长什么样（不发任何请求）
    python3 create_downsample_tasks.py --dry-run

    # 2) 确认无误后真正创建 bucket + task
    python3 create_downsample_tasks.py --apply

    # 3) 查看 / 清理
    python3 create_downsample_tasks.py --list
    python3 create_downsample_tasks.py --delete

    # 4) 历史回补 —— Task 只处理当前窗口，倒灌历史后必须显式回补
    python3 create_downsample_tasks.py --backfill-from 2026-08-01T00:00:00Z \\
                                       --backfill-to   2026-08-02T00:00:00Z

    # 阈值放宽到 61s（含所有点位，仅做演示）
    python3 create_downsample_tasks.py --dry-run --max-interval-ms 61000

退出码：0=成功；1=存在失败项；2=连接/配置错误。

.. warning::
   本工具**只创建** Task 与目标 bucket，不会修改 ``equipment_ts``。
   删除 Task 用 ``--delete``；删目标 bucket 需显式 ``--recreate-target-bucket``。
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from paths import Paths
from ts_common import load_json, now_utc8_text, save_json, setup_logging
from tsdb_schema import (FLUX_SHIFT_EXPR, MEASUREMENT_MODEL, RESERVED_MEASUREMENTS,
                         TAG_KEYS)

LOG = logging.getLogger("cc.downsample")

#: 任务名前缀。名字必须稳定 —— ``--delete`` / ``--list`` 靠它识别自己的产物，
#: 避免误删同机其它项目的 Task。
TASK_PREFIX = "cc_diecast_rollup"

#: 输出字段名，与聚合函数一一对应。
AGG_FIELD = {"mean": "paramMean", "last": "paramLast", "max": "paramMax"}

#: 回看窗口数：range 覆盖最近 N 个完整窗口，给迟到数据留重算机会。
LOOKBACK_WINDOWS = 3

_DUR_UNIT_MS = {"s": 1_000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}


def parse_duration(text: str) -> int:
    """``"1m"`` → ``60000``。只支持 Flux 的单段写法（s/m/h/d）。"""
    m = re.fullmatch(r"\s*(\d+)\s*([smhd])\s*", text or "")
    if not m:
        raise ValueError(f"无法解析的时长：{text!r}（示例：30s / 1m / 5m / 1h）")
    return int(m.group(1)) * _DUR_UNIT_MS[m.group(2)]


def format_duration(ms: int) -> str:
    """``180000`` → ``"3m"``（取能整除的最大单位）。"""
    for unit in ("d", "h", "m", "s"):
        if ms % _DUR_UNIT_MS[unit] == 0:
            return f"{ms // _DUR_UNIT_MS[unit]}{unit}"
    return f"{ms // 1_000}s"


# ---------------------------------------------------------------------------
# 点位筛选
# ---------------------------------------------------------------------------
def select_points(points: Dict[str, Dict[str, Any]], *,
                  max_interval_ms: int,
                  include: Optional[Sequence[str]] = None,
                  exclude: Optional[Sequence[str]] = None,
                  min_rows: int = 0
                  ) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """按词典的实测上报间隔挑选降采样点位，并按聚合函数分组。

    返回 ``(by_agg, skipped)``：

    * ``by_agg`` —— ``{"mean": [point...], "last": [point...]}``
    * ``skipped`` —— 被排除的点位及原因，写进报告便于复核「为什么漏了某个点」
    """
    include_set = {x.strip() for x in (include or []) if x.strip()}
    exclude_set = {x.strip() for x in (exclude or []) if x.strip()}

    by_agg: Dict[str, List[Dict[str, Any]]] = {}
    skipped: List[Dict[str, Any]] = []

    for key in sorted(points):
        entry = points[key]
        stats = entry.get("stats") or {}
        p50 = stats.get("intervalP50Ms")
        count = int(stats.get("count") or 0)
        agg = str(entry.get("aggregation") or "mean")
        item = {
            "key": key,
            "deviceId": entry.get("deviceId"),
            "paramCode": entry.get("paramCode"),
            "propertyName": entry.get("propertyName"),
            "valueMode": entry.get("valueMode"),
            "semantics": entry.get("semantics"),
            "aggregation": agg,
            "intervalP50Ms": p50,
            "count": count,
        }

        if include_set and key not in include_set and entry.get("paramCode") not in include_set:
            continue
        if key in exclude_set or entry.get("paramCode") in exclude_set:
            skipped.append({**item, "reason": "excluded"})
            continue
        if entry.get("dataQuality") == "all_invalid":
            skipped.append({**item, "reason": "all_invalid（数据在 reject 表，主表无行）"})
            continue
        if count < max(1, min_rows):
            skipped.append({**item, "reason": f"count={count} < min_rows={min_rows}"})
            continue
        # 恒定值点位降采样是原地转圈：本来就 1440 行/天
        if entry.get("valueMode") == "static_config" or entry.get("needsLongerWindow"):
            skipped.append({**item,
                            "reason": "取值恒定（设定值/恒定测量），降采样无收益"})
            continue
        if p50 is None:
            skipped.append({**item, "reason": "intervalP50Ms 缺失，无法判断上报频率"})
            continue
        if float(p50) >= float(max_interval_ms):
            skipped.append({**item,
                            "reason": f"intervalP50={float(p50):.0f}ms ≥ {max_interval_ms}ms，"
                                      f"1 分钟窗口无压缩收益"})
            continue

        if agg not in AGG_FIELD:
            skipped.append({**item, "reason": f"未知 aggregation={agg}"})
            continue
        by_agg.setdefault(agg, []).append(item)

    return by_agg, skipped


# ---------------------------------------------------------------------------
# Flux 生成
# ---------------------------------------------------------------------------
def _pairs_filter(pairs: Sequence[Tuple[str, str]]) -> str:
    """生成 (deviceId, paramCode) 精确白名单过滤表达式（**单行**）。

    不做 ``contains(value: r.paramCode, set: [...])``：``paramCode`` 只在设备内唯一，
    不同设备可能出现同名点位，跨设备用 set 匹配会把不该降采样的点位卷进来。

    也刻意不换行：Flux 对 ``=>`` 后的换行/缩进敏感，跨行拼接容易生成语法错误的
    脚本，而 Task 是「创建成功、运行时报错」，很难第一时间发现。
    """
    ors = [f'(r.deviceId == "{d}" and r.paramCode == "{c}")' for d, c in pairs]
    return " or ".join(ors)


def build_task_flux(*, name: str, aggregation: str, pairs: Sequence[Tuple[str, str]],
                    source_bucket: str, target_bucket: str, measurement: str,
                    target_measurement: str, window: str, offset: str,
                    lookback: str, org: str, with_max: bool = False,
                    with_count: bool = True) -> str:
    """拼一个可直接 ``create_task`` 的 Flux 脚本。

    关键点（都是踩过的坑）：

    * **窗口必须对齐** —— 不能写 ``range(start: -task.every)``：任务在
      ``offset`` 时刻触发，``-1m`` 得到的是 ``[now-1m, now)`` 这种「半分钟偏移」
      的区间，``aggregateWindow`` 会把首尾两个窗口都算成「半个窗口的均值」，
      并**覆盖**上一次已经写对的值。正确做法是把 ``now()`` 向下取整到窗口边界
      （``date.truncate``），range 两端就都落在边界上，窗口天然完整。
      回看 ``lookback``（默认 3 个窗口）是为了给迟到数据留重算机会 —— 同一
      窗口重复写是幂等的（覆盖同 series 同时刻）。
    * ``timeSrc: "_start"`` —— **默认是 ``_stop``**，即 ``_time`` 记的是窗口结束
      时刻。实测数据 [00:00, 00:01) 会被标成 ``00:01:00``，做按分钟 join 时
      整体错位一分钟。必须显式指定。
    * ``drop(columns: [... "_measurement", "_field"])`` —— ``_measurement`` / ``_field``
      是 ``from()`` 之后**分组键的一部分**，直接 ``set()`` 改分组键语义不明确，
      先 ``drop`` 掉再 ``set`` 是确定行为；
    * ``createEmpty: false`` —— 不给没有数据的窗口补 ``null`` 行，否则次数统计会被污染；
    * ``count`` 单独一路 ``union`` 进去 —— 只存均值没法判断该窗口的可信度；
    * count 必须先 ``float(v:)`` 转型 —— ``count()`` 输出 int，mean 输出 float，
      ``union`` 会报 ``schema collision detected: column "_value" is both of type int
      and float``（实测 500 错误），且 Task 建的时候不报错，只在每次执行时失败。
    * Flux 不支持 ``time - duration`` 运算（报 ``expected time but found duration``），
      减区间必须用 ``experimental.subDuration``。
    """
    branches: List[Tuple[str, str]] = []

    def branch(var: str, fn: str, out_field: str, *, to_float: bool = False) -> Tuple[str, str]:
        text = (
            f'{var} = src\n'
            f'    |> aggregateWindow(every: {window}, fn: {fn}, createEmpty: false,'
            f' timeSrc: "_start")\n'
            f'    |> drop(columns: ["_start", "_stop", "_measurement", "_field"])\n'
        )
        if to_float:
            text += '    |> map(fn: (r) => ({r with _value: float(v: r._value)}))\n'
        text += (
            f'    |> set(key: "_measurement", value: "{target_measurement}")\n'
            f'    |> set(key: "_field", value: "{out_field}")\n'
        )
        return var, text

    branches.append(branch("agg_rows", aggregation, AGG_FIELD[aggregation]))
    if with_max and aggregation != "max":
        branches.append(branch("max_rows", "max", AGG_FIELD["max"]))
    if with_count:
        branches.append(branch("count_rows", "count", "sampleCount", to_float=True))

    body = "\n".join(text for _var, text in branches)
    union_args = ", ".join(var for var, _text in branches)

    return (
        f'import "date"\n'
        f'import "experimental"\n'
        f'\n'
        f'option task = {{name: "{name}", every: {window}, offset: {offset}}}\n'
        f'\n'
        f'// 只处理「已经闭合」的窗口：把 now() 向下取整到 {window} 边界，\n'
        f'// range 两端因此严格落在窗口边界上，aggregateWindow 不会算出半个窗口。\n'
        f'winEnd = date.truncate(t: now(), unit: {window})\n'
        f'winBegin = experimental.subDuration(d: {lookback}, from: winEnd)\n'
        f'\n'
        f'// 源表：原始 {measurement}（只看 paramValue 这一路）\n'
        f'src = from(bucket: "{source_bucket}")\n'
        f'    |> range(start: winBegin, stop: winEnd)\n'
        f'    |> filter(fn: (r) => r._measurement == "{measurement}"'
        f' and r._field == "paramValue")\n'
        f'    |> filter(fn: (r) => {_pairs_filter(pairs)})\n'
        f'\n'
        f'{body}'
        f'\n'
        f'union(tables: [{union_args}])\n'
        f'    |> to(bucket: "{target_bucket}", org: "{org}")\n'
    )


def build_plan(*, points: Dict[str, Dict[str, Any]], args: argparse.Namespace,
               org: str) -> Dict[str, Any]:
    """生成任务计划（纯数据，不连库）。"""
    by_agg, skipped = select_points(
        points,
        max_interval_ms=args.max_interval_ms,
        include=args.include,
        exclude=args.exclude,
        min_rows=args.min_rows,
    )

    tasks: List[Dict[str, Any]] = []
    total_rows = 0
    total_rollup = 0
    lookback = format_duration(LOOKBACK_WINDOWS * parse_duration(args.window))
    for agg in ("mean", "last", "max"):
        items = by_agg.get(agg) or []
        if not items:
            continue
        pairs = [(str(i["deviceId"]), str(i["paramCode"])) for i in items]
        name = f"{TASK_PREFIX}_{args.window}_{agg}"
        flux = build_task_flux(
            name=name, aggregation=agg, pairs=pairs,
            source_bucket=args.source_bucket, target_bucket=args.target_bucket,
            measurement=args.measurement, target_measurement=args.target_measurement,
            window=args.window, offset=args.offset, lookback=lookback, org=org,
            with_max=args.with_max, with_count=not args.no_count,
        )

        rows = sum(int(i["count"]) for i in items)
        per_day = len(items) * 1440
        total_rows += rows
        total_rollup += per_day
        tasks.append({
            "name": name,
            "aggregation": agg,
            "outputField": AGG_FIELD[agg],
            "pointCount": len(items),
            "sourceRowsPerDay": rows,
            "rollupRowsPerDay": per_day,
            "points": items,
            "flux": flux,
        })

    return {
        "generatedAt": now_utc8_text(),
        "window": args.window,
        "offset": args.offset,
        "lookback": format_duration(LOOKBACK_WINDOWS * parse_duration(args.window)),
        "maxIntervalMs": args.max_interval_ms,
        "sourceBucket": args.source_bucket,
        "targetBucket": args.target_bucket,
        "targetMeasurement": args.target_measurement,
        "org": org,
        "model": MEASUREMENT_MODEL,
        "shiftNote": FLUX_SHIFT_EXPR,
        "reservedMeasurements": sorted(RESERVED_MEASUREMENTS),
        "savings": {
            "sourceRowsPerDay": total_rows,
            "rollupRowsPerDay": total_rollup,
            "savedRowsPerDay": total_rows - total_rollup,
            "savedRatio": round((total_rows - total_rollup) / total_rows, 4) if total_rows else 0.0,
        },
        "tasks": tasks,
        "skipped": skipped,
    }


# ---------------------------------------------------------------------------
# 建库 / 建任务
# ---------------------------------------------------------------------------
def _org_id(client) -> str:
    orgs = client.organizations_api().find_organizations(org=client.org)
    if not orgs:
        raise RuntimeError(f"org 不存在：{client.org}")
    return orgs[0].id


def _ensure_bucket(client, name: str, retention_days: int, *, recreate: bool) -> str:
    from influxdb_client import BucketRetentionRules

    buckets_api = client.buckets_api()
    existing = buckets_api.find_bucket_by_name(name)
    if existing is not None and recreate:
        buckets_api.delete_bucket(existing)
        LOG.warning("⚠️ 已删除目标 bucket %s 的全部物化数据（--recreate-target-bucket）", name)
        existing = None
    if existing is not None:
        LOG.info("目标 bucket 已存在：%s", name)
        return "exists"
    buckets_api.create_bucket(
        bucket_name=name,
        org_id=_org_id(client),
        retention_rules=[BucketRetentionRules(type="expire",
                                              every_seconds=retention_days * 86400)],
    )
    LOG.info("已创建目标 bucket：%s（retention=%d 天）", name, retention_days)
    return "created"


def _apply_tasks(client, plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    from influxdb_client import TaskCreateRequest

    tasks_api = client.tasks_api()
    org_id = _org_id(client)
    results: List[Dict[str, Any]] = []

    for spec in plan["tasks"]:
        name = spec["name"]
        old = [t for t in tasks_api.find_tasks(name=name) if t.name == name]
        for t in old:
            tasks_api.delete_task(t.id)
            LOG.warning("删除同名旧任务 %s（id=%s）", name, t.id)
        created = tasks_api.create_task(
            TaskCreateRequest(org_id=org_id, flux=spec["flux"], status="active")
        )
        LOG.info("已创建任务 %s（id=%s，%d 个点位）", name, created.id, spec["pointCount"])
        results.append({"name": name, "id": created.id, "replaced": len(old)})
    return results


def _task_flux_to_range(flux: str, start: str, stop: str) -> str:
    """把 Task 脚本改写成一次性查询：锚定时间范围、去掉 ``to()``。

    Task 里 range 的两端是 ``winBegin`` / ``winEnd``（由 ``now()`` 决定），
    补历史数据必须换成绝对时间；顺带去掉了引用它们的赋值语句 —— 留着虽然
    无害（Flux 不报未使用变量），但会把 ``date`` / ``experimental`` 两个
    import 拖进来，读起来容易误以为补数也用 ``now()``。
    """
    out = re.sub(r"^option task = .*$", "", flux, flags=re.M)
    out = out.replace("range(start: winBegin, stop: winEnd)",
                      f'range(start: {start}, stop: {stop})')
    out = re.sub(r"^win(?:End|Begin) = .*$", "", out, flags=re.M)
    out = out.replace('import "date"\n', "").replace('import "experimental"\n', "")
    # 去掉末尾 to()，改写后的查询只负责「算」，写库交给 write_api
    out = re.sub(r"\n\s*\|> to\(bucket:.*?\)\s*$", "\n", out, flags=re.S)
    return out


#: 允许出现在写入报文里的 tag 列。``from()`` 之后除 ``_`` 开头的内部列外，
#: 其余列都是 tag，但 ``result`` / ``table`` 是查询器加的元数据，不能当 tag 写回去。
_NON_TAG_COLUMNS = {"result", "table"}

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _dt_to_ms(dt: datetime) -> int:
    """datetime → epoch 毫秒，**整数运算**。

    ``int(dt.timestamp() * 1000)`` 会因 float 精度在某些时刻少 1 ms
    （1785513601.001 × 1000 = 1785513601000.9997），窗口边界一错位，
    分钟表就和原始表 join 不上。
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = dt - _EPOCH
    return delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000


def _record_to_write_dict(record) -> Optional[Dict[str, Any]]:
    """FluxRecord → ``write_api`` 能直接吃的 dict。

    不能直接把 ``FluxTable`` / ``FluxRecord`` 丢给 ``write_api.write(record=...)``：
    实测既不报错也不落库（客户端按 Iterable 分支处理，最终什么都没序列化出来），
    静默丢数据是最难查的一类问题，所以这里显式转成
    ``{"measurement","tags","fields","time"}`` 四段结构。
    """
    values = dict(record.values)
    measurement = values.get("_measurement")
    field = values.get("_field")
    value = values.get("_value")
    if not measurement or not field or value is None:
        return None
    tags = {k: str(v) for k, v in values.items()
            if not k.startswith("_") and k not in _NON_TAG_COLUMNS and v is not None}
    t = record.get_time()
    return {
        "measurement": measurement,
        "tags": tags,
        "fields": {field: value},
        "time": _dt_to_ms(t) if t is not None else None,
    }


def _merge_point(store: Dict[Tuple[str, Tuple[Tuple[str, str], ...], int],
                            Dict[str, Any]],
                 item: Dict[str, Any]) -> None:
    """把一条记录并进「同 series + 同时刻」的点里。

    坑：Task 的 Flux 会为 ``paramMean`` 和 ``sampleCount`` 各吐一条 FluxRecord，
    两者 ``_time`` 与 tag 完全相同。早先这里每条记录都 append 成一次写操作，
    于是回补日志报的是 **25,884 行**，实际表里只有 **12,942 行**（服务端在
    TSM 层把同一 point 的两个 field 合成一个点）——审计数字虚高一倍。
    现在按点聚合，写出去的行数就是真实点位数。
    """
    key = (item["measurement"],
           tuple(sorted(item["tags"].items())),
           int(item["time"] or 0))
    hit = store.get(key)
    if hit is None:
        store[key] = item
    else:
        hit["fields"].update(item["fields"])


def _backfill(client, plan: Dict[str, Any], *, start: str, stop: str,
              target_bucket: str, batch_size: int = 5000) -> List[Dict[str, Any]]:
    """把计划里的聚合逻辑在历史区间上跑一遍，结果写入目标 bucket。

    InfluxDB Task 只处理「当前窗口」，不会自动补历史。倒灌历史数据后必须显式
    回补，否则分钟表在历史区间是空的，看板一切换时间范围就断层。
    """
    query_api = client.query_api()
    results: List[Dict[str, Any]] = []
    # 必须用 with 关闭 write_api：BATCHING 模式下最后一批在后台线程里，
    # 进程直接退出会报「cannot schedule new futures after interpreter shutdown」，
    # 而**最后一批数据静默丢失**（实测丢了尾巴）。
    with client.write_api() as write_api:
        for spec in plan["tasks"]:
            flux = _task_flux_to_range(spec["flux"], start, stop)
            buffer: Dict[Tuple[str, Tuple[Tuple[str, str], ...], int],
                         Dict[str, Any]] = {}
            written = 0
            for table in query_api.query(flux):
                for rec in table.records:
                    item = _record_to_write_dict(rec)
                    if item is None:
                        continue
                    _merge_point(buffer, item)
                    if len(buffer) >= batch_size:
                        write_api.write(bucket=target_bucket,
                                        record=list(buffer.values()),
                                        write_precision="ms")
                        written += len(buffer)
                        buffer = {}
            if buffer:
                write_api.write(bucket=target_bucket, record=list(buffer.values()),
                                write_precision="ms")
                written += len(buffer)
            LOG.info("回补 %s：%s ~ %s 写入 %d 行到 %s", spec["name"], start, stop,
                     written, target_bucket)
            results.append({"name": spec["name"], "backfillRows": written,
                            "start": start, "stop": stop})
    return results


def _measurement_tag_keys(client, bucket: str, measurement: str) -> List[str]:
    """读该 measurement 实际出现过的 tag 键。

    ⚠️ 不能用 ``schema.measurementTagKeys``：InfluxDB **2.1.1 OSS 实测它只返回
    ``_start`` / ``_stop``**（``schema.measurementFieldKeys`` 更是返回 0 行）。
    改扫数据本身：``keys()`` 给出全部列名，去掉 ``_`` 开头的基础列剩下的就是 tag。
    """
    q = (
        f'from(bucket: "{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn: (r) => r._measurement == "{measurement}")\n'
        f'  |> keys()\n'
        f'  |> keep(columns: ["_value"])\n'
    )
    keys = set()
    for table in client.query_api().query(q):
        for rec in table.records:
            key = str(rec.get_value())
            if key.startswith("_") or key in ("result", "table"):
                continue
            keys.add(key)
    return sorted(keys)


def _warn_legacy_tags(client, bucket: str, measurement: str,
                      expected: Sequence[str]) -> List[str]:
    """源表里存在非预期 tag 时告警。

    这是 tag 不可变带来的**历史包袱**：改过 tag 集合的 bucket 里，旧序列的 tag
    会一直存在，``from()`` 会把它们当成正常列返回，于是分钟表也会继承这些
    「多余的 tag」，序列基数翻倍。唯一的解法是重建 bucket 重导。
    """
    actual = _measurement_tag_keys(client, bucket, measurement)
    extra = [t for t in actual if t not in expected]
    missing = [t for t in expected if t not in actual]
    if extra:
        LOG.warning("⚠️ 源表 %s 存在非预期 tag：%s", measurement, ", ".join(extra))
        LOG.warning("   这些是改名前的旧序列残留，会被带到分钟表里。"
                    "请用 ingest_csv_to_tsdb.py --recreate-bucket 重建后重导")
    if missing:
        LOG.warning("⚠️ 源表缺少预期 tag：%s", ", ".join(missing))
    if not extra and not missing:
        LOG.info("源表 tag 键与模型一致：%s", ", ".join(actual))
    return extra


def _list_tasks(client) -> List[Dict[str, Any]]:
    tasks_api = client.tasks_api()
    out = []
    for t in tasks_api.find_tasks():
        if not str(t.name or "").startswith(TASK_PREFIX):
            continue
        out.append({
            "name": t.name,
            "id": t.id,
            "status": str(t.status),
            "every": str(getattr(t, "every", "") or ""),
            "offset": str(getattr(t, "offset", "") or ""),
        })
    return out


def _delete_tasks(client) -> List[str]:
    tasks_api = client.tasks_api()
    deleted = []
    for t in tasks_api.find_tasks():
        if str(t.name or "").startswith(TASK_PREFIX):
            tasks_api.delete_task(t.id)
            deleted.append(t.name)
            LOG.warning("已删除任务 %s", t.name)
    return deleted


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = Paths()
    ap = argparse.ArgumentParser(
        description="根据词典反推降采样点位，生成/应用 InfluxDB 1 分钟聚合 Task",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    ap.add_argument("--project-root", default=None)
    ap.add_argument("--dict-dir", default=str(p.dict))
    ap.add_argument("--conf", default=str(p.sink_conf), help="落库配置（取 url/token/org）")

    grp = ap.add_argument_group("降采样定义")
    grp.add_argument("--window", default="1m", help="聚合窗口")
    grp.add_argument("--offset", default="30s",
                     help="任务在每个窗口结束后延迟多久触发（只影响调度时机，"
                          "不影响窗口对齐——窗口由 date.truncate 对齐）")
    grp.add_argument("--max-interval-ms", type=int, default=30_000,
                     help="只对 p50 上报间隔小于此值的点位降采样")
    grp.add_argument("--min-rows", type=int, default=0, help="行数低于此值的点位跳过")
    grp.add_argument("--include", default=None,
                     help="只处理这些点位，逗号分隔（deviceId|paramCode 或 paramCode）")
    grp.add_argument("--exclude", default=None, help="排除这些点位，格式同 --include")
    grp.add_argument("--with-max", action="store_true",
                     help="额外输出 paramMax（负载/压力类点位取分钟峰值有意义）")
    grp.add_argument("--no-count", action="store_true", help="不输出 sampleCount")
    grp.add_argument("--source-bucket", default="changcheng_line_ts")
    grp.add_argument("--target-bucket", default="changcheng_line_ts_1m")
    grp.add_argument("--source-measurement", dest="measurement", default="equipment_ts")
    grp.add_argument("--target-measurement", default="equipment_ts_1m")
    grp.add_argument("--retention-days", type=int, default=1095,
                     help="目标 bucket 保留天数（默认 3 年：分钟表很小，值得留长）")
    grp.add_argument("--recreate-target-bucket", action="store_true",
                     help="⚠️ 删除并重建目标 bucket（会清空已物化数据）")

    act = ap.add_argument_group("执行动作")
    act.add_argument("--dry-run", action="store_true", help="只生成计划，不发请求（默认）")
    act.add_argument("--apply", action="store_true", help="真正创建 bucket 与 task")
    act.add_argument("--list", action="store_true", help="列出本工程的 Task")
    act.add_argument("--delete", action="store_true", help="删除本工程的 Task")
    act.add_argument("--backfill-from", default=None,
                     help="回补起点（RFC3339，如 2026-08-01T00:00:00Z）；Task 不会自动补历史")
    act.add_argument("--backfill-to", default=None, help="回补终点（RFC3339）")
    act.add_argument("--out", default=None, help="计划 JSON 输出路径（默认 tmp/downsample_plan.json）")
    act.add_argument("--log-level", default="INFO")
    return ap.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser(argv)
    setup_logging(getattr(logging, str(args.log_level).upper(), logging.INFO))
    p = Paths(args.project_root)

    dict_path = p.dict / "point_dictionary.json"
    if not dict_path.exists():
        LOG.error("词典不存在：%s（先跑 build_dictionary.py）", dict_path)
        return 2
    points = (load_json(dict_path) or {}).get("points") or {}
    if not points:
        LOG.error("词典里没有点位：%s", dict_path)
        return 2
    LOG.info("词典点位 %d 个", len(points))

    # 读取连接信息（与灌库走同一份配置，避免两处漂移）
    conf_path = Path(args.conf)
    if not conf_path.exists():
        LOG.error("落库配置不存在：%s", conf_path)
        return 2
    from sinks import resolve_env_overrides

    conf = resolve_env_overrides(load_json(conf_path) or {})
    influx = (conf or {}).get("influxdb") or {}
    url = influx.get("url", "http://localhost:8086")
    token = influx.get("token", "")
    org = influx.get("org", "shiyu")

    if not any((args.apply, args.list, args.delete, args.backfill_from)):
        args.dry_run = True

    plan = build_plan(points=points, args=args, org=org)
    out_path = Path(args.out) if args.out else (Paths(args.project_root).tmp
                                                / "downsample_plan.json")
    save_json(out_path, plan)
    LOG.info("计划已写入 %s", out_path)

    LOG.info("窗口 %s / offset %s / 阈值 p50<%dms", args.window, args.offset,
             args.max_interval_ms)
    LOG.info("收益：源 %s 行/天 → 分钟表 %s 行/天（省 %s，%.1f%%）",
             f"{plan['savings']['sourceRowsPerDay']:,}",
             f"{plan['savings']['rollupRowsPerDay']:,}",
             f"{plan['savings']['savedRowsPerDay']:,}",
             plan['savings']['savedRatio'] * 100)
    for spec in plan["tasks"]:
        LOG.info("  任务 %s：%d 个点位，输出 %s（+sampleCount）", spec["name"],
                 spec["pointCount"], spec["outputField"])
    if not plan["tasks"]:
        LOG.warning("没有点位满足降采样条件 —— 检查 --max-interval-ms 是否过小")
    skipped_reasons: Dict[str, int] = {}
    for s in plan["skipped"]:
        skipped_reasons[s["reason"]] = skipped_reasons.get(s["reason"], 0) + 1
    for reason, n in sorted(skipped_reasons.items(), key=lambda x: -x[1]):
        LOG.info("  跳过 %2d 个：%s", n, reason)

    if args.dry_run and not args.apply:
        LOG.info("—— dry-run，未修改 InfluxDB ——")
        for spec in plan["tasks"]:
            LOG.info("\n===== %s =====\n%s", spec["name"], spec["flux"])
        return 0

    # 需要连库
    from influxdb_client import InfluxDBClient
    rc = 0
    with InfluxDBClient(url=url, token=token, org=org, timeout=60_000) as client:
        if args.delete:
            deleted = _delete_tasks(client)
            LOG.info("删除完成：%d 个", len(deleted))
        if args.list:
            for t in _list_tasks(client):
                LOG.info("  %-40s %-8s %s", t["name"], t["status"], t["id"])
        if args.apply:
            _warn_legacy_tags(client, args.source_bucket, args.measurement, TAG_KEYS)
            _ensure_bucket(client, args.target_bucket, args.retention_days,
                           recreate=args.recreate_target_bucket)
            results = _apply_tasks(client, plan)
            plan["applied"] = results
            save_json(out_path, plan)
            rc = 0 if len(results) == len(plan["tasks"]) else 1
        if args.backfill_from:
            # 回补只要求目标 bucket 存在，不要求任务存在
            _warn_legacy_tags(client, args.source_bucket, args.measurement, TAG_KEYS)
            _ensure_bucket(client, args.target_bucket, args.retention_days,
                           recreate=args.recreate_target_bucket)
            plan["backfill"] = _backfill(
                client, plan,
                start=args.backfill_from,
                stop=args.backfill_to or "now()",
                target_bucket=args.target_bucket,
            )
            save_json(out_path, plan)
    return rc


if __name__ == "__main__":
    sys.exit(main())
