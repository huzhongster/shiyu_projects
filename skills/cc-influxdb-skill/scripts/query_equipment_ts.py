#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸 —— 设备时序数据查询 CLI（skill 主力脚本）。

只读。所有时间参数自动规范成 RFC3339（2.1.1 OSS 上整数纳秒会被静默丢弃）。
查询前会查 ``dict/point_dictionary.json``，对「恒定值 / 全无效 / 单位未确认」
的点位打上显式告警，**绝不让下结论的脚本误以为看到了有效变化**。

子命令
------
``raw``     原始点（逐条）
``agg``     窗口聚合（mean/min/max/last/count/stddev）
``rollup``  查询 1 分钟降采样表（``changcheng_line_ts_1m``，字段 paramMean/sampleCount）
``latest``  每个 series 的最新值
``series``  列出全部 series（deviceId/paramCode/dataType + 行数 + 可分析性）
``schema``  打印存储结构（3 tags 断言 + 保留 measurement 的空表状态）

示例
----
    # 昨天全天，某台压铸机的循环时间原始点
    python3 query_equipment_ts.py raw --device SP-YZ-JQ0443 --param PW_T_CYC \\
        --start 2026-08-01 --stop 2026-08-02 --limit 100

    # 5 分钟均值的蓄能器压力
    python3 query_equipment_ts.py agg --param AT_P_NACC_A1 --start 2026-08-01 \\
        --stop 2026-08-02 --window 5m --agg mean --format md

    # 各 series 最新值 + 可分析性判定
    python3 query_equipment_ts.py latest --format md

    # 走降采样表
    python3 query_equipment_ts.py rollup --param PW_T_CYC --start 2026-08-01 --stop 2026-08-02

    # 只看结构（回答「这是几张表？几个 tag？」）
    python3 query_equipment_ts.py schema
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

# --- _shared 引导 -----------------------------------------------------------
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))                                    # 同目录的 cc_influx_client
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))             # skills/_shared
sys.path.insert(0, str(_HERE.parents[0]))                         # skills/cc-influxdb-skill

import cc_dict                                                    # noqa: E402
from cc_env import influx_settings                                # noqa: E402
from cc_paths import paths                                        # noqa: E402
from cc_report import fmt_table                                    # noqa: E402

from cc_influx_client import (                                     # noqa: E402
    build_flux,
    check_device,
    check_param,
    list_series,
    measurement_tags_and_fields,
    one_record,
    open_client,
    query_records,
    time_bounds,
    to_rfc3339,
)

ROLLUP_BUCKET_DEFAULT = "changcheng_line_ts_1m"
ROLLUP_FIELDS = ("paramMean", "sampleCount")

C_DIM = "\033[2m"
C_WARN = "\033[33m"
C_ERR = "\033[31m"
C_OK = "\033[32m"
C_OFF = "\033[0m"


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------
def _jsonable(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        d = {}
        for k, v in r.items():
            d[k] = v.isoformat() if hasattr(v, "isoformat") else v
        out.append(d)
    return out


def emit(columns: Sequence[str], rows: Sequence[Sequence[Any]], *,
         fmt: str = "md", out: Optional[str] = None,
         title: str = "", notes: Optional[Sequence[str]] = None) -> int:
    """按 fmt 输出；返回写出的行数。"""
    notes = list(notes or [])
    if fmt == "csv":
        text_lines = []
        if title:
            text_lines.append(f"# {title}")
        for n in notes:
            text_lines.append(f"# {n}")
        import io
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(columns)
        w.writerows(rows)
        text = "\n".join(text_lines) + ("\n" if text_lines else "") + buf.getvalue()
    elif fmt == "json":
        payload: Dict[str, Any] = {"count": len(rows), "columns": list(columns),
                                   "rows": [dict(zip(columns, r)) for r in rows]}
        if title:
            payload["title"] = title
        if notes:
            payload["notes"] = notes
        text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    else:
        parts = []
        if title:
            parts.append(f"### {title}\n")
        parts.append(fmt_table(list(rows), list(columns)))
        if notes:
            parts.append("")
            for n in notes:
                parts.append(f"> {n}")
        text = "\n".join(parts)

    if out:
        p = Path(out).expanduser()
        if not p.is_absolute():
            p = paths().root / p
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")
        print(f"已写出 {len(rows)} 行 → {p}", file=sys.stderr)
    else:
        print(text)
    return len(rows)


# ---------------------------------------------------------------------------
# 词典辅助
# ---------------------------------------------------------------------------
def point_context(device: Optional[str], param: str) -> Dict[str, Any]:
    """返回该点位的词典信息 + 单位/量程/含义确认状态 + guard 判定。"""
    pt = cc_dict.get_point(device, param) if device else None
    if pt is None:
        # 未指定 device 时，按 paramCode 唯一反查
        cands = [p for p in cc_dict.iter_points() if str(p.get("paramCode")).upper() == param.upper()]
        pt = cands[0] if len(cands) == 1 else None
    if pt is None:
        return {"found": False, "paramCode": param}
    return {
        "found": True,
        "paramCode": pt.get("paramCode"),
        "deviceId": pt.get("deviceId"),
        "propertyName": pt.get("propertyName"),
        "dataType": pt.get("dataType"),
        "valueMode": pt.get("valueMode"),
        "rows": pt.get("rows"),
        "unit": cc_dict.effective_unit(pt),
        "limits": cc_dict.effective_limits(pt),
        "meaning": cc_dict.effective_meaning(pt),
        "guard": cc_dict.guard(pt),
    }


def context_notes(ctx: Dict[str, Any]) -> List[str]:
    """把点位确认状态翻成给人看的提示行。"""
    notes: List[str] = []
    if not ctx.get("found"):
        return [f"⚠️ 词典中未找到点位 {ctx.get('paramCode')}，以下结果无法核对语义。"]
    if ctx.get("valueMode") in cc_dict.NON_VARYING_MODES:
        notes.append(
            f"⚠️ 该点位全天恒定（valueMode={ctx['valueMode']}），"
            f"数值只能说明「设备读数没变化」，不能用于波动/异常判定。")
    u = ctx.get("unit") or {}
    if not u.get("confirmed"):
        notes.append(
            f"⚠️ 单位未确认（display={u.get('display')}；候选={u.get('candidate')}，"
            f"依据={u.get('basis')}）——结论中**不得**附加单位。")
    lm = ctx.get("limits") or {}
    if not lm.get("has_spec"):
        notes.append("⚠️ 无量程/规格上下限（lsl/usl 均为 null），不可判定「超标」。")
    if not (ctx.get("meaning") or {}).get("confirmed"):
        notes.append(
            f"⚠️ 含义未确认（属性名推测为「{ctx.get('propertyName')}」）——"
            f"引用时请注明「按属性名推测」。")
    g = ctx.get("guard") or {}
    if g.get("skip"):
        notes.append(f"⏭️ 统计保护触发：{g.get('reason')}。{g.get('hint')}")
    return notes


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def _resolve_bounds(args) -> tuple:
    start = args.start or "-24h"
    stop = args.stop
    return to_rfc3339(start), (to_rfc3339(stop) if stop else None)


def cmd_raw(args) -> int:
    st = influx_settings()
    bucket = args.bucket or st.bucket
    start, stop = _resolve_bounds(args)
    dev = check_device(args.device)
    param = check_param(args.param)

    ctx = point_context(dev, param) if param else {"found": False, "paramCode": param}
    notes = context_notes(ctx) if param else []

    # --with-fields 时不加 _field 过滤，一次取回同一数据点的全部 field 再本地透视。
    # 注意：此时 --limit 计的是 record 数（一个数据点 = 4 条 record）。
    flux = build_flux(bucket=bucket, measurement=args.measurement or st.measurement,
                      start=start, stop=stop, devices=[dev] if dev else None,
                      params=[param] if param else None,
                      field=None if args.with_fields else "paramValue",
                      limit=args.limit, offset=args.offset or None)
    if args.verbose:
        print(flux, file=sys.stderr)
    with open_client() as c:
        rows = query_records(c, flux)

    if args.with_fields:
        pivot: Dict[tuple, Dict[str, Any]] = {}
        for r in rows:
            k = (r.get("deviceId"), r.get("paramCode"), r.get("_ts_ms"))
            d = pivot.setdefault(k, {
                "_time": r.get("_time"), "deviceId": r.get("deviceId"),
                "paramCode": r.get("paramCode"), "dataType": r.get("dataType")})
            fld = r.get("_field")
            if fld:
                d[str(fld)] = r.get("_value")
        cols = ["_time", "deviceId", "paramCode", "dataType",
                "paramValue", "shift", "batchId", "arriveLagMs"]
        data = [[pivot[k].get(c) for c in cols]
                for k in sorted(pivot, key=lambda x: (str(x[0]), str(x[1]), x[2] or 0))]
        notes.append("shift / batchId / arriveLagMs 是同一数据点上的其它 field；"
                     "shift 为 field 而非 tag，切换班次不会新增 series。")
    else:
        cols = ["_time", "deviceId", "paramCode", "dataType", "_value"]
        data = [[r.get(k) for k in cols] for r in rows]
        notes.append("本命令默认只取 paramValue；想看 shift/batchId/arriveLagMs 请加 --with-fields。")

    title = f"原始点 {param or '（全部点位）'} · {start} → {stop or 'now'}"
    emit(cols, data, fmt=args.format, out=args.out, title=title, notes=notes)
    return 0


def cmd_agg(args) -> int:
    st = influx_settings()
    bucket = args.bucket or st.bucket
    start, stop = _resolve_bounds(args)
    dev = check_device(args.device)
    param = check_param(args.param)
    if not param:
        print("[ERROR] agg 需要 --param（避免把 78 个点位混成一个窗口）", file=sys.stderr)
        return 2
    if not args.window:
        print("[ERROR] agg 需要 --window，例如 5m / 1h", file=sys.stderr)
        return 2

    ctx = point_context(dev, param)
    notes = context_notes(ctx)

    flux = build_flux(bucket=bucket, measurement=args.measurement or st.measurement,
                      start=start, stop=stop, devices=[dev] if dev else None,
                      params=[param], window=args.window, agg=args.agg)
    if args.verbose:
        print(flux, file=sys.stderr)
    with open_client() as c:
        rows = query_records(c, flux)

    cols = ["_time", "deviceId", "paramCode", f"_{args.agg}"]
    data = []
    for r in rows:
        data.append([r.get("_time"), r.get("deviceId"), r.get("paramCode"), r.get("_value")])
    title = f"窗口聚合 {args.agg} / {args.window} · {param} · {start} → {stop or 'now'}"
    emit(cols, data, fmt=args.format, out=args.out, title=title, notes=notes)
    return 0


def cmd_rollup(args) -> int:
    st = influx_settings()
    bucket = args.bucket or args.rollup_bucket or ROLLUP_BUCKET_DEFAULT
    # 降采样表的 measurement 名固定为 "<原始 measurement>_1m"（见 create_downsample_tasks.py）
    measurement = args.measurement or (
        st.measurement if bucket == st.bucket else f"{st.measurement}_1m")
    start, stop = _resolve_bounds(args)
    dev = check_device(args.device)
    param = check_param(args.param)

    notes: List[str] = []
    if param:
        notes = context_notes(point_context(dev, param))

    field = args.rollup_field or "paramMean"
    if field not in ROLLUP_FIELDS:
        print(f"[ERROR] --rollup-field 只能是 {list(ROLLUP_FIELDS)}", file=sys.stderr)
        return 2

    flux = build_flux(bucket=bucket, measurement=measurement,
                      start=start, stop=stop, devices=[dev] if dev else None,
                      params=[param] if param else None, field=field,
                      limit=args.limit)
    if args.verbose:
        print(flux, file=sys.stderr)
    with open_client() as c:
        try:
            rows = query_records(c, flux)
        except Exception as exc:                       # noqa: BLE001
            print(f"[ERROR] 降采样表查询失败：{exc}", file=sys.stderr)
            print("        请确认 Task 已创建并成功运行，或改用 raw/agg 直接查原始表。",
                  file=sys.stderr)
            return 2
        if not rows:
            notes.append(_rollup_gap_note(c, bucket, measurement, dev, param))

    cols = ["_time", "deviceId", "paramCode", "dataType", "_value"]
    data = [[r.get(k) for k in cols] for r in rows]
    title = (f"降采样 1m · {bucket}/{measurement} · {param or '（全部点位）'} · "
             f"{start} → {stop or 'now'}")
    emit(cols, data, fmt=args.format, out=args.out, title=title, notes=notes)
    return 0


def _rollup_gap_note(client, bucket: str, measurement: str,
                     dev: Optional[str], param: Optional[str]) -> str:
    """区分「点位没纳入降采样」和「已纳入但该时段没数据」—— 两种情况处置完全不同。"""
    try:
        covered = list_series(client, bucket, measurement)
    except Exception:                                   # noqa: BLE001
        covered = []
    keys = {(s.get("deviceId"), str(s.get("paramCode"))) for s in covered}
    n = len(keys)
    if not keys:
        return (f"⚠️ 降采样表 {bucket}/{measurement} 为空 —— 请确认 Task 已 --apply 并成功运行；"
                f"先用 `agg --window 1m` 直接对原始表聚合作为回退。")
    if param:
        hit = any((dev is None or d == dev) and p == param for d, p in keys)
        if not hit:
            return (f"⚠️ 点位 {param} **未纳入降采样表**（该表只覆盖 {n} 个高频 series，"
                    f"筛选条件是采样间隔 ≤ 30s，见 create_downsample_tasks.py 的 "
                    f"--max-interval-ms）。对此类慢采样点请直接 `agg --window` 查原始表，"
                    f"1 分钟降采样对它本来就没有增益。")
        return (f"⚠️ 点位 {param} 已纳入降采样表，但该时间区间内无数据 —— "
                f"Task 只回溯它被创建之后的时段，更早的历史需手工回补。")
    return (f"⚠️ 降采样表在指定区间无数据（表内共 {n} 个 series）—— "
            f"Task 只回溯创建之后的时段，更早历史需手工回补。")


def cmd_latest(args) -> int:
    st = influx_settings()
    bucket = args.bucket or st.bucket
    start, stop = _resolve_bounds(args)
    dev = check_device(args.device)
    param = check_param(args.param)

    flux = build_flux(bucket=bucket, measurement=args.measurement or st.measurement,
                      start=start, stop=stop, devices=[dev] if dev else None,
                      params=[param] if param else None)
    with open_client() as c:
        rows = query_records(c, flux)

    # 按 (deviceId, paramCode) 取 _ts_ms 最大的一条
    best: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        k = (r.get("deviceId"), r.get("paramCode"))
        cur = best.get(k)
        if cur is None or (r.get("_ts_ms") or 0) > (cur.get("_ts_ms") or 0):
            best[k] = r

    data = []
    for key in sorted(best, key=lambda x: (str(x[0]), str(x[1]))):
        r = best[key]
        ctx = point_context(r.get("deviceId"), r.get("paramCode"))
        g = ctx.get("guard") or {}
        u = ctx.get("unit") or {}
        data.append([
            r.get("deviceId"), r.get("paramCode"), r.get("dataType"),
            r.get("_value"), r.get("_time"),
            u.get("display") or "—",
            "SKIP" if g.get("skip") else "OK",
            (g.get("code") or "—"),
        ])
    cols = ["deviceId", "paramCode", "dataType", "最新值", "时间", "单位", "可分析", "guard"]
    title = f"各 series 最新值 · {start} → {stop or 'now'}"
    notes = ["单位列显示 `unit-unconfirmed` 表示词典未确认单位，结论中不得写单位。",
             "可分析=SKIP 的点位（恒定值/全无效）不参与异常与趋势判定。"]
    emit(cols, data, fmt=args.format, out=args.out, title=title, notes=notes)
    return 0


def cmd_series(args) -> int:
    st = influx_settings()
    bucket = args.bucket or st.bucket
    measurement = args.measurement or st.measurement
    with open_client() as c:
        rows = list_series(c, bucket, measurement)

    data = []
    for s in rows:
        ctx = point_context(s.get("deviceId"), str(s.get("paramCode")))
        g = ctx.get("guard") or {}
        pt = cc_dict.get_point(s.get("deviceId"), str(s.get("paramCode")))
        data.append([
            s.get("deviceId"), s.get("paramCode"), s.get("dataType"), s.get("rows"),
            (pt or {}).get("valueMode") or "—",
            (pt or {}).get("propertyName") or "—",
            "SKIP" if g.get("skip") else "OK",
            (g.get("code") or "—"),
        ])
    cols = ["deviceId", "paramCode", "dataType", "行数", "valueMode", "propertyName", "可分析", "guard"]
    title = f"series 清单 · {bucket}/{measurement}"
    notes = [f"共 {len(data)} 个 series；tag 只有 deviceId / paramCode / dataType 三个，"
             f"shift 是 field（改它不会新增 series）。"]
    emit(cols, data, fmt=args.format, out=args.out, title=title, notes=notes)
    return 0


def cmd_schema(args) -> int:
    st = influx_settings()
    bucket = args.bucket or st.bucket
    lines: List[str] = []
    notes: List[str] = []

    with open_client() as c:
        info = measurement_tags_and_fields(c, bucket, st.measurement)
        rej = measurement_tags_and_fields(c, bucket, st.reject_measurement)
        tb = time_bounds(c, bucket, st.measurement)
        # 保留 measurement 是否仍为空
        reserved = {}
        for name in ("equipment_status", "equipment_alarm"):
            rec = one_record(
                c,
                f'from(bucket: "{bucket}") |> range(start: 0) '
                f'|> filter(fn: (r) => r._measurement == "{name}") '
                '|> count() |> keep(columns: ["_value"]) |> group() |> sum() '
                '|> keep(columns: ["_value"])')
            reserved[name] = int((rec or {}).get("_value") or 0)

    expected = list(cc_dict.tag_keys())
    got = list(info["tags"])
    # 用集合比较：Flux 返回的键名是排序后的，顺序本身无意义
    ok_tags = set(got) == set(expected)
    lines.append(f"- bucket：`{bucket}`（org `{st.org}`）")
    lines.append(f"- 主表：`{st.measurement}`（tag {len(info['tags'])} 个，field {len(info['fields'])} 个）")
    lines.append(f"  - tags：`{info['tags']}` {'✓ 与设计一致' if ok_tags else '✗ 与设计不符'}")
    lines.append(f"  - fields：`{info['fields']}`")
    lines.append(f"- 拒收表：`{st.reject_measurement}`（tags `{rej['tags']}` / fields `{rej['fields']}`）")
    lines.append(f"- 数据区间：{tb['first']} → {tb['last']}（{tb.get('spanHours')} h，"
                 f"{tb['rows']} 个数据点）")
    for name, n in reserved.items():
        lines.append(f"- 保留表：`{name}` 当前 {n} 行"
                     f"{'（尚未接入，相关分析必须声明缺失）' if n == 0 else ''}")

    if not ok_tags:
        notes.append(f"⚠️ tag 结构与设计（{expected}）不一致，请先跑 cc-data-quality 的 invariant_check。")
    if any(n == 0 for n in reserved.values()):
        notes.append("⚠️ equipment_status / equipment_alarm 无数据 ⇒ 运行状态与报警类分析不可用，"
                     "结论必须声明「缺少设备状态/报警信号」。")

    body = "### 存储结构\n\n" + "\n".join(lines) + "\n"
    if notes:
        body += "\n" + "\n".join(f"> {n}" for n in notes) + "\n"
    if args.out:
        p = Path(args.out).expanduser()
        if not p.is_absolute():
            p = paths().root / p
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        print(f"已写出 → {p}", file=sys.stderr)
    else:
        print(body)
    return 0 if ok_tags else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    st = influx_settings()
    ap = argparse.ArgumentParser(
        prog="query_equipment_ts.py",
        description="长城压铸设备时序数据查询（只读，Flux 直查 InfluxDB 2.x）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, *, need_window=False):
        p.add_argument("--device", "--deviceId", dest="device", default=None,
                       help="deviceId，例如 SP-YZ-JQ0443")
        p.add_argument("--param", "--paramCode", dest="param", default=None,
                       help="paramCode，例如 PW_T_CYC")
        p.add_argument("--start", default="-24h",
                       help="起始时间：-24h / 2026-08-01 / 2026-08-01T08:00:00+08:00（默认 -24h）")
        p.add_argument("--stop", default=None, help="结束时间，格式同 --start")
        p.add_argument("--bucket", default=None, help=f"默认 {st.bucket}")
        p.add_argument("--measurement", default=None, help=f"默认 {st.measurement}")
        p.add_argument("--limit", type=int, default=1000, help="行数上限（默认 1000）")
        p.add_argument("--format", choices=["md", "csv", "json"], default="md",
                       help="输出格式（默认 md）")
        p.add_argument("--out", default=None, help="输出文件路径（相对项目根）")
        p.add_argument("--verbose", action="store_true", help="把生成的 Flux 打到 stderr")

    p = sub.add_parser("raw", help="原始点（逐条）")
    common(p)
    p.add_argument("--offset", type=int, default=0, help="跳过前 N 条（分页）")
    p.add_argument("--with-fields", action="store_true",
                   help="一并取回 shift/batchId/arriveLagMs 并透视成列（--limit 此时计 record 数）")
    p.set_defaults(func=cmd_raw)

    p = sub.add_parser("agg", help="窗口聚合")
    common(p)
    p.add_argument("--window", default="5m", help="窗口，例如 1m / 5m / 1h（默认 5m）")
    p.add_argument("--agg", default="mean",
                   choices=["mean", "min", "max", "last", "first", "sum", "count", "median", "stddev"],
                   help="聚合函数（默认 mean）")
    p.set_defaults(func=cmd_agg)

    p = sub.add_parser("rollup", help="查询 1 分钟降采样表")
    common(p)
    p.add_argument("--rollup-bucket", default=None, help=f"默认 {ROLLUP_BUCKET_DEFAULT}")
    p.add_argument("--rollup-field", default="paramMean", choices=list(ROLLUP_FIELDS),
                   help="降采样字段（默认 paramMean）")
    p.set_defaults(func=cmd_rollup)

    p = sub.add_parser("latest", help="各 series 最新值")
    common(p)
    p.set_defaults(func=cmd_latest)

    p = sub.add_parser("series", help="列出全部 series")
    p.add_argument("--bucket", default=None)
    p.add_argument("--measurement", default=None)
    p.add_argument("--format", choices=["md", "csv", "json"], default="md")
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_series)

    p = sub.add_parser("schema", help="打印存储结构（tag/field/区间/保留表）")
    p.add_argument("--bucket", default=None)
    p.add_argument("--out", default=None)
    p.set_defaults(func=cmd_schema)

    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ValueError as exc:
        print(f"[ERROR] 参数非法：{exc}", file=sys.stderr)
        return 2
    except RuntimeError as exc:                    # 连接/凭据类
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 3
    except Exception as exc:                       # noqa: BLE001
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
