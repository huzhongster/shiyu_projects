#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查单个点位的完整档案（完全离线，只读 dict/，不连数据库）。

用法
----
    # 精确查询（推荐）
    python3 point_lookup.py --device SP-YZ-JQ0443 --param PW_T_CYC

    # 只给 paramCode（全库唯一时可省略 device）
    python3 point_lookup.py --param PW_T_CYC

    # 只给关键词，唯一命中才返回
    python3 point_lookup.py --keyword 循环时间

    # 直接给 Flux filter 片段，方便粘到查询里
    python3 point_lookup.py --param PW_T_CYC --fmt flux

输出内容包含：CSV 原始证据、量纲候选（**未确认**）、规范限（**无**）、
可用性判定（guard）、存储映射（tag/field/series key）、Flux 过滤片段。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_dict as cd                                              # noqa: E402
from cc_cli import (add_format_args, cell, die, emit, emit_object,  # noqa: E402
                    fmt_num, note, warn)


def resolve(args: argparse.Namespace) -> Dict[str, Any]:
    """把命令行参数解析成唯一一个点位。"""
    if args.device and args.param:
        dev = cd.resolve_device(args.device)
        dev_id = dev["deviceId"] if dev else args.device
        p = cd.get_point(dev_id, args.param)
        if p is None:
            die(f"点位不存在：deviceId={dev_id} paramCode={args.param}\n"
                f"      用 list_points.py --device {dev_id} 看该设备全部点位")
        return p

    if args.param:
        hits = [p for p in cd.iter_points()
                if p.get("paramCode") == str(args.param).upper()]
        if not hits:
            die(f"全库没有 paramCode={args.param}")
        if len(hits) > 1:
            devs = ", ".join(sorted(p["deviceId"] for p in hits))
            die(f"paramCode={args.param} 在多个设备上存在：{devs}\n"
                f"      请用 --device 指定")
        return hits[0]

    if args.keyword:
        hits = cd.search(args.keyword)
        if not hits:
            die(f"关键词「{args.keyword}」无命中")
        if len(hits) > 1:
            warn(f"关键词「{args.keyword}」命中 {len(hits)} 个点位，列出候选：")
            emit([[p["deviceId"], p["paramCode"], p.get("propertyName"), p.get("valueMode")]
                  for p in hits],
                 ["deviceId", "paramCode", "属性名", "valueMode"],
                 fmt=args.fmt, title=f"关键词「{args.keyword}」的候选点位")
            raise SystemExit(3)
        return hits[0]

    die("请给出 --device/--param、--param 或 --keyword 之一（见 --help）")
    raise AssertionError("unreachable")


def profile(point: Dict[str, Any]) -> Dict[str, Any]:
    """把点位档案整理成「给 Agent 看的」结构，顺序即阅读顺序。"""
    code = point.get("paramCode")
    stats = point.get("stats") or {}
    tsdb = point.get("tsdb") or {}
    unit = cd.effective_unit(point)
    limits = cd.effective_limits(point)
    meaning = cd.effective_meaning(point)
    g = cd.guard(point)

    return {
        "identity": {
            "deviceId": point.get("deviceId"),
            "deviceName": point.get("deviceName"),
            "paramCode": code,
            "propertyName": point.get("propertyName"),
            "propertyNameRaw": point.get("propertyNameRaw"),
            "category族": point.get("category"),
            "dataType": point.get("dataType"),
            "semantics": point.get("semantics"),
            "aggregation": point.get("aggregation"),
            "decimals": point.get("decimals"),
        },
        "meaning": {
            "value": meaning["value"],
            "confirmed": meaning["confirmed"],
            "source": meaning["source"],
            "提示": "未确认时只能说「按属性名推测」，不得当作工艺定义引用",
        },
        "unit": {
            "confirmedValue": unit["value"],
            "candidate": unit["candidate"],
            "candidateBasis": unit["basis"],
            "source": unit["source"],
            "display": unit["display"],
        },
        "limits": {
            "lsl": limits["lsl"],
            "usl": limits["usl"],
            "target": limits["target"],
            "source": limits["source"],
            "hasSpec": limits["has_spec"],
            "提示": "无规范限 ⇒ 不得判定超标/合格，Cpk 不可算" if not limits["has_spec"] else "已有规范限",
        },
        "usability": {
            "valueMode": point.get("valueMode"),
            "needsLongerWindow": point.get("needsLongerWindow"),
            "dataQuality": point.get("dataQuality"),
            "usableForStatistics": point.get("usableForStatistics"),
            "guardSkip": g["skip"],
            "guardCode": g["code"],
            "guardReason": g["reason"] or "—",
            "guardHint": g["hint"] or "—",
        },
        "observed": {
            "count": stats.get("count"),
            "distinct": stats.get("distinct"),
            "min": stats.get("min"),
            "max": stats.get("max"),
            "mean": stats.get("mean"),
            "invalidRows": point.get("invalidRows"),
            "invalidValues": point.get("invalidValues"),
            "firstLocal": stats.get("firstTsLocal"),
            "lastLocal": stats.get("lastTsLocal"),
            "intervalP50Ms": stats.get("intervalP50Ms"),
            "intervalMaxMs": stats.get("intervalMaxMs"),
            "sampleValues": stats.get("sampleValues"),
        },
        "storage": {
            "bucket": tsdb.get("bucket"),
            "measurement": tsdb.get("measurement"),
            "seriesKeyText": tsdb.get("seriesKeyText"),
            "fieldName": tsdb.get("fieldName"),
            "fieldType": tsdb.get("fieldType"),
            "optionalFields": tsdb.get("optionalFields"),
            "rejectMeasurement": tsdb.get("rejectMeasurement"),
            "fluxFilter": tsdb.get("fluxFilter"),
        },
        "joinDims": point.get("joinDims") or {},
        "enumMapCandidate": point.get("enumMapCandidate") or {},
        "setpointEvidence": point.get("setpointEvidence") or {},
    }


def flux_snippet(point: Dict[str, Any]) -> str:
    dev, par = point.get("deviceId"), point.get("paramCode")
    bucket = (point.get("tsdb") or {}).get("bucket") or cd.storage_model().get("bucket") \
        or "changcheng_line_ts"
    meas = cd.measurement()
    return (
        f'from(bucket: "{bucket}")\n'
        f'  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)\n'
        f'  |> filter(fn: (r) => r._measurement == "{meas}"\n'
        f'                    and r.deviceId == "{dev}"\n'
        f'                    and r.paramCode == "{par}"\n'
        f'                    and r._field == "paramValue")\n'
        f'  |> sort(columns: ["_time"])'
    )


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="point_lookup.py",
        description="查单个点位的完整档案（离线，只读 dict/）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--device", metavar="ID", help="设备 deviceId / 中文名 / 工位号")
    ap.add_argument("--param", metavar="CODE", help="paramCode（大小写不敏感）")
    ap.add_argument("--keyword", metavar="KW", help="模糊关键词（唯一命中才返回）")
    ap.add_argument("--show-raw", action="store_true", help="附带原始 JSON 全量字段")
    add_format_args(ap, extra=("flux",))
    args = ap.parse_args(argv)

    if args.fmt == "flux":
        p = resolve(args)
        sys.stdout.write(flux_snippet(p) + "\n")
        return 0

    point = resolve(args)
    prof = profile(point)

    if args.fmt == "json":
        if args.show_raw:
            prof["_raw"] = point
        emit_object(prof, fmt="json", out=args.out)
        return 0

    g = cd.guard(point)
    notes = [
        f"数据来源：dict/point_dictionary.json（离线），无数据库连接",
        f"时间覆盖：{((point.get('stats') or {}).get('firstTsLocal'))} → "
        f"{((point.get('stats') or {}).get('lastTsLocal'))}",
    ]
    if g["skip"]:
        notes.insert(0, f"⏭️ 该点位**不可**用于波动类统计：{g['code']} — {g['reason']}")
    if not cd.effective_limits(point)["has_spec"]:
        notes.append("无规范限（lsl/usl 均为 null）⇒ 不得做超标判定")

    if args.fmt in ("md", "table", "csv"):
        rows: List[List[Any]] = []

        def add(section: str, k: str, v: Any) -> None:
            rows.append([section, k, v])

        idn = prof["identity"]
        for k, v in idn.items():
            add("身份", k, v)
        add("含义", "meaning", prof["meaning"]["value"])
        add("含义", "确认状态", "已确认" if prof["meaning"]["confirmed"] else "未确认（按属性名推测）")
        add("含义", "来源", prof["meaning"]["source"])
        u = prof["unit"]
        add("量纲", "单位（确认）", u["confirmedValue"] or "null（未确认）")
        add("量纲", "候选单位", u["candidate"] or "—")
        add("量纲", "候选依据", u["candidateBasis"] or "—")
        li = prof["limits"]
        add("规范限", "lsl / usl / target",
            f"{li['lsl']} / {li['usl']} / {li['target']}（source={li['source']}）")
        add("规范限", "可用于过程能力", "是" if li["hasSpec"] else "否")
        us = prof["usability"]
        add("可用性", "valueMode", us["valueMode"])
        add("可用性", "dataQuality", us["dataQuality"])
        add("可用性", "guard 判定",
            "OK" if not us["guardSkip"] else f"{us['guardCode']} — {us['guardReason']}")
        if us["guardHint"] != "—":
            add("可用性", "下一步建议", us["guardHint"])
        ob = prof["observed"]
        add("实测", "样本数", ob["count"])
        add("实测", "去重值个数", ob["distinct"])
        add("实测", "min / mean / max",
            f"{fmt_num(ob['min'])} / {fmt_num(ob['mean'])} / {fmt_num(ob['max'])}")
        add("实测", "无效行", ob["invalidRows"])
        add("实测", "首/末时间（北京）", f"{ob['firstLocal']} → {ob['lastLocal']}")
        add("实测", "采样间隔 P50 / Max",
            f"{fmt_num((ob['intervalP50Ms'] or 0) / 1000)}s / {fmt_num((ob['intervalMaxMs'] or 0) / 1000)}s")
        add("实测", "样本值", ob["sampleValues"])
        st = prof["storage"]
        add("存储", "bucket / measurement", f"{st['bucket']} / {st['measurement']}")
        add("存储", "series key", st["seriesKeyText"])
        add("存储", "取值 field", f"{st['fieldName']} ({st['fieldType']})")
        add("存储", "拒收表", st["rejectMeasurement"])
        jd = prof["joinDims"]
        if jd:
            add("维度", "来自 dict（非 tag）",
                " / ".join(f"{k}={v}" for k, v in jd.items()))
        if prof["enumMapCandidate"]:
            add("枚举", "候选映射", prof["enumMapCandidate"])
        sp = prof["setpointEvidence"]
        if sp:
            add("设定值", "是否设定值", f"{sp.get('isSetpoint')}（{sp.get('basis')}）")

        emit(rows, ["分区", "字段", "值"], fmt=args.fmt, out=args.out,
             title=f"{point.get('deviceId')} / {point.get('paramCode')} 点位档案",
             notes=notes)
        # Flux 片段单独打到 stderr 之外，md/table 模式下追加到 stdout
        if args.fmt == "table":
            print()
            print(flux_snippet(point))
        return 0

    die(f"不支持的格式：{args.fmt}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
