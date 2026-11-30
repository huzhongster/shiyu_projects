#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单点位班次对比下钻：逐实例分布 + A/B 合并对比 + 漂移混淆 + 结论闸门。

和 ``shift_report.py`` 的区别
-----------------------------
日报一次扫全设备所有可测点位，只看均值级别的差异；本脚本针对**一个点位**给出
每个班次实例自己的分布（均值/中位数/σ/cv/p95/极值/长读数），用来回答「这个点位
在 A 班的 12 小时里是怎么变的，B 班那 4 小时又是怎么变的」。

用法示例
--------
    python3 shift_compare.py --fmt table                       # 默认 PW_T_CYC
    python3 shift_compare.py --param PW_V_CF --fmt table
    python3 shift_compare.py --param PW_T_CYC --full-json

退出码：0 正常；1 传了 ``--strict`` 且既有结论又有差异；2 参数错误/不变量 FAIL；
3 取数失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import _shift as sh             # noqa: E402
import cc_dict as cd            # noqa: E402
import cc_cli as cli            # noqa: E402

H_INST = ["班次实例", "班别", "样本", "均值", "中位数", "标准差", "cv",
          "p95", "最小", "最大", "长读数", "数据覆盖"]
H_CMP = ["项", "内容"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="单点位班次对比下钻（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="结论闸门（天数/样本/覆盖率/漂移混淆）不过时只输出观察性描述。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {sh.cycle_param()} 的设备")
    ap.add_argument("--param", metavar="CODE",
                    help=f"要对比的点位，默认 {sh.cycle_param()}")
    ap.add_argument("--guard", type=int, metavar="MIN",
                    help=f"班次边界前后排除的分钟数，默认 {sh.guard_min()}")
    ap.add_argument("--min-days", type=int, metavar="N",
                    help=f"少于 N 天只出观察性描述，默认 {sh.min_days()}")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀（会把冻结值算进班次统计）")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="冻结裁剪后的解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构，忽略 --fmt")
    ap.add_argument("--strict", action="store_true",
                    help="既有结论又有差异时退出码 1")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        sh.preflight(not args.no_invariants)
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    cp = sh.cycle_param()
    param = (args.param or cp).upper()
    try:
        dev = sh.pick_device(args.device)
        device = dev["deviceId"]
        point = cd.get_point(device, param)
        if not point:
            cli.die(f"设备 {device} 上没有点位 {param}", 2)
        series, info = sh.load(device, args.start, args.stop, params=[param],
                              trim_freeze=not args.no_trim_freeze,
                              warmup=args.warmup)
    except RuntimeError as exc:
        cli.die(str(exc), 3)
    except Exception as exc:                            # noqa: BLE001
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    pairs = series.get((device, param)) or []
    if not pairs:
        cli.die(f"{device} 的 {param} 在窗口内没有有效读数", 3)

    is_cycle = (param == cp)
    cap = sh.cap_of(pairs) if is_cycle else None
    e0 = info.get("rawFirstMs") or pairs[0][0]
    e1 = info.get("rawLastMs") or pairs[-1][0]
    insts = sh.instances(e0, e1, guard=args.guard)
    rows_stats = sh.per_instance({(device, param): pairs}, insts, cycle_cap=cap)
    by_key = {r["instanceKey"]: r for r in rows_stats}

    a = sh.side([r for r in rows_stats if r["code"] == "A"], "A")
    b = sh.side([r for r in rows_stats if r["code"] == "B"], "B")
    c = sh.compare(a, b, use_pct=is_cycle)

    used = set(a["instances"]) | set(b["instances"])
    merged = [(ts, v) for ts, v in pairs
              if any(i["anaStartMs"] <= ts < i["anaEndMs"]
                     for i in insts if i["key"] in used)]
    conf = sh.drift_confound(merged, a, b, delta=c.get("delta"), cap=cap)
    days = len(sh.local_dates(pairs))
    g = sh.gate(days=days, a=a, b=b, confound=conf, min_days_ov=args.min_days)

    inst_rows = []
    for i in insts:
        st = by_key.get(i["key"]) or {}
        inst_rows.append([
            i["key"], i["name"], st.get("n") or 0,
            cli.fmt_num(st.get("mean"), 5), cli.fmt_num(st.get("median"), 5),
            cli.fmt_num(st.get("std"), 4),
            cli.fmt_num(st.get("cv"), 3),
            cli.fmt_num(st.get("p95"), 5),
            cli.fmt_num(st.get("min"), 5), cli.fmt_num(st.get("max"), 5),
            st.get("nLong") or 0,
            cli.fmt_pct(st.get("dataCoverage"), 0) if st.get("n") else "—",
        ])

    if args.full_json:
        cli.emit_object({
            "device": {"deviceId": device, "deviceName": dev.get("deviceName")},
            "param": {"code": param,
                      "name": point.get("propertyName") or point.get("meaning"),
                      "unit": cd.effective_unit(point),
                      "isCycleParam": is_cycle},
            "prepare": info,
            "instances": insts,
            "instanceStats": rows_stats,
            "capSec": cap,
            "sides": {"A": a, "B": b},
            "compare": c,
            "driftConfound": conf,
            "gate": g,
        })
        if args.strict and g["conclusive"] and c.get("flag") == "attention":
            return 1
        return 0

    unit_info = cd.effective_unit(point) or {}
    unit = unit_info.get("value") or ""
    meaning = (cd.effective_meaning(point) or {}).get("value") or ""
    unit_s = f" {unit}" if unit else ""

    cmp_rows = [
        ["点位", f"{param} {point.get('propertyName') or ''}".strip()
                 + (f"（{meaning}）" if meaning else "")],
        ["单位", unit or "未确认（字典 unit 为 null，候选见 point_lookup）"],
        ["A 班", f"{a['n']} 个样本，{len(a['instances'])} 个实例，均值 "
                 f"{cli.fmt_num(a.get('mean'), 5)}{unit_s}，中位数 "
                 f"{cli.fmt_num(a.get('median'), 5)}{unit_s}，窗口覆盖 "
                 f"{cli.fmt_pct(a.get('shiftCoverage'), 0)}，样本覆盖 "
                 f"{cli.fmt_pct(a.get('coverage'), 0)}"],
        ["B 班", f"{b['n']} 个样本，{len(b['instances'])} 个实例，均值 "
                 f"{cli.fmt_num(b.get('mean'), 5)}{unit_s}，中位数 "
                 f"{cli.fmt_num(b.get('median'), 5)}{unit_s}，窗口覆盖 "
                 f"{cli.fmt_pct(b.get('shiftCoverage'), 0)}，样本覆盖 "
                 f"{cli.fmt_pct(b.get('coverage'), 0)}"],
        ["差值 A−B", (f"{cli.fmt_num(c.get('delta'), 5)}{unit_s}（"
                      f"{c['deltaPct'] * 100:+.2f}% / {c['deltaSigma']:+.2f}σ，"
                      f"合并 σ {cli.fmt_num(c.get('pooledSigma'), 4)}）"
                      if c.get("delta") is not None else "—")],
        ["阈值判定", c.get("reason") or "—"],
        ["漂移混淆", conf.get("note") or "—"],
        ["数据天数", f"{days} 天（本地日期），闸门要求 ≥ {g['minDays']} 天"],
        ["结论级别", sh.gate_line(g)],
        ["能说什么", "各班次实例的分布与覆盖率" if not g["conclusive"]
                     else "A/B 差异的方向与幅度"],
    ]

    notes = [
        "数据准备：" + sh.prep_note(info),
        sh.instance_note(insts) + "。",
        sh.coverage_note(insts, rows_stats, param=param) + "。",
    ]
    if is_cycle:
        notes.append("口径：循环时间已剔除长读数（> "
                     f"{cli.fmt_num(cap, 5)} s），长读数是停机累计。")
    notes += [
        "字段口径：shift 是 field 不是 tag；batchId 每行唯一，不能当批次分组键。",
        sh.gate_line(g) + "。",
    ]

    if args.out:
        text = "\n\n".join(cli.render(rs, hs, fmt=args.fmt, title=t, notes=nt)
                           .rstrip("\n")
                           for hs, rs, t, nt in [
                               (H_INST, inst_rows,
                                f"逐实例分布（{device} / {param}）", None),
                               (H_CMP, cmp_rows, "A / B 合并对比", None)])
        Path(args.out).expanduser().write_text(text + "\n", encoding="utf-8")
        print(f"[written] {args.out}", file=sys.stderr)
    else:
        for hs, rs, t in [(H_INST, inst_rows, f"逐实例分布（{device} / {param}）"),
                          (H_CMP, cmp_rows, "A / B 合并对比")]:
            sys.stdout.write(cli.render(rs, hs, fmt=args.fmt, title=t))
            sys.stdout.write("\n")
        for n in notes:
            cli.note(n)

    if args.strict and g["conclusive"] and c.get("flag") == "attention":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
