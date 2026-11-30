#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""班次分析日报：班次实例 / 覆盖率 / A-B 对比 / 结论闸门。

用法示例
--------
    # 默认：唯一带 PW_T_CYC 的设备（11# 布勒压铸机 SP-YZ-JQ0443），全天窗口
    python3 shift_report.py --fmt table

    # 只看某几个点位
    python3 shift_report.py --param PW_T_CYC --param PW_V_CF --param PW_P_IMMAX

    # 想看没裁剪冻结前缀的原始数据（B 班前半段会重新"出现"，但那是冻结值）
    python3 shift_report.py --no-trim-freeze --fmt table

输出约定
--------
* 先出**覆盖率**再出对比：某个班次实例如果没有样本，它就不能参与对比，这一点
  必须写在表里，而不是悄悄少一行。
* 只有「天数 / 样本 / 覆盖率 / 漂移混淆」四道闸门全部通过，才允许出现差异结论；
  否则一律「仅观察性描述」。当前项目只有 2026-08-01 一天数据，默认就是观察性。
* 循环时间用**剔除长读数后**的口径（长读数是停机累计，会把均值与 σ 拉爆）。

退出码：0 正常；1 传了 ``--strict`` 且既有结论又有参数被判定「需关注」；
2 参数错误/不变量 FAIL；3 取数失败。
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

H_INST = ["班次实例", "班别", "时段", "窗口覆盖率", "分析窗口",
          "循环样本", "循环中位数 s", "数据覆盖"]
H_CMP = ["点位", "名称", "A 班样本", "A 班均值", "B 班样本", "B 班均值",
         "差值", "差值%", "差异量 σ", "判定"]
H_VERDICT = ["项", "内容"]


def _name(device: str, param: str) -> str:
    try:
        p = cd.get_point(device, param) or {}
    except Exception:                                  # noqa: BLE001
        p = {}
    return p.get("propertyName") or p.get("meaning") or ""


def _inst_rows(insts, rows, cp) -> list:
    cyc = {r["instanceKey"]: r for r in rows if r["param"] == cp}
    out = []
    for i in insts:
        r = cyc.get(i["key"]) or {}
        out.append([
            i["key"], i["name"], i["label"],
            cli.fmt_pct(i["coverage"], 0),
            f"{sh.tf(i['anaStartMs'])} → {sh.tf(i['anaEndMs'])}",
            r.get("n", 0),
            cli.fmt_num(r.get("median"), 5),
            cli.fmt_pct(r.get("dataCoverage"), 0) if r.get("n") else "—",
        ])
    return out


def _cmp_rows(device, params, rows, *, series=None, insts=None, cap=None):
    """返回 ``(对比表行, 每个点位的漂移混淆折算)``。"""
    cp = sh.cycle_param()
    out = []
    confs = {}
    for par in params:
        sel = [r for r in rows if r["param"] == par]
        a = sh.side(sel, "A")
        b = sh.side(sel, "B")
        c = sh.compare(a, b, use_pct=(par == cp))

        conf = None
        if series is not None and insts is not None:
            used = set(a["instances"]) | set(b["instances"])
            pairs = [(ts, v) for ts, v in (series.get((device, par)) or [])
                     if any(i["anaStartMs"] <= ts < i["anaEndMs"]
                            for i in insts if i["key"] in used)]
            conf = sh.drift_confound(pairs, a, b, delta=c.get("delta"),
                                     cap=(cap if par == cp else None))
            confs[par] = conf

        if par == cp:
            verdict = {"attention": "需关注", "ok": "未见差异"}.get(c["flag"],
                                                                 "样本不足")
        else:
            verdict = {"attention": "差异显著", "ok": "未见差异"}.get(c["flag"],
                                                                   "样本不足")
        if verdict in ("需关注", "差异显著") and conf and conf.get("confounded"):
            verdict += "（疑漂移）"
        out.append([
            par, cli.truncate(_name(device, par), 28),
            a.get("n") or 0, cli.fmt_num(a.get("mean"), 5),
            b.get("n") or 0, cli.fmt_num(b.get("mean"), 5),
            cli.fmt_num(c.get("delta"), 4),
            (f"{c['deltaPct'] * 100:+.2f}%" if c.get("deltaPct") is not None
             else "—"),
            (f"{c['deltaSigma']:+.2f}" if c.get("deltaSigma") is not None
             else "—"),
            verdict,
        ])
    out.sort(key=lambda r: (r[0] != cp,
                            -abs(float(r[8])) if r[8] != "—" else 0.0))
    return out, confs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="班次实例 / 覆盖率 / A-B 对比 / 结论闸门（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="没有产量、不良数、停机原因：A/B 差异只能说明读数不同，"
               "不能说明哪班更好。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {sh.cycle_param()} 的设备")
    ap.add_argument("--param", action="append", metavar="CODE",
                    help="只对比指定点位（可重复）；默认取该设备全部可测点位")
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
                    help="既有结论又有参数被判定需关注时退出码 1")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        sh.preflight(not args.no_invariants)
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    try:
        dev = sh.pick_device(args.device)
        device = dev["deviceId"]
        if args.param:
            params = [p for p in dict.fromkeys(args.param)]
            missing = [p for p in params if not cd.get_point(device, p)]
            if missing:
                cli.die(f"设备 {device} 上没有点位：{', '.join(missing)}", 2)
        else:
            params = [p["paramCode"] for p in sh.measurable_points(device)]
        series, info = sh.load(device, args.start, args.stop, params=params,
                               trim_freeze=not args.no_trim_freeze,
                               warmup=args.warmup)
    except RuntimeError as exc:
        cli.die(str(exc), 3)
    except Exception as exc:                            # noqa: BLE001
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    cp = sh.cycle_param()
    cyc_key = (device, cp)
    cyc_pairs = series.get(cyc_key) or []
    if not cyc_pairs:
        cli.die(f"{device} 的 {cp} 在窗口内没有有效读数", 3)

    t0, t1 = cyc_pairs[0][0], cyc_pairs[-1][0]
    # 班次实例按**裁剪前**的数据窗口枚举：整段落在冻结前缀里的班次必须出现在表里
    # （样本 0），否则读者会以为那天只有两个班次。
    e0 = info.get("rawFirstMs") or t0
    e1 = info.get("rawLastMs") or t1
    insts = sh.instances(e0, e1, guard=args.guard)
    cap = sh.cap_of(cyc_pairs)
    rows = sh.per_instance(series, insts, params=params, cycle_cap=cap)

    cyc_rows = [r for r in rows if r["param"] == cp]
    a = sh.side(cyc_rows, "A")
    b = sh.side(cyc_rows, "B")
    cmp_cyc = sh.compare(a, b)

    used = set(a["instances"]) | set(b["instances"])
    merged_pairs = [(ts, v) for ts, v in cyc_pairs
                    if any(i["anaStartMs"] <= ts < i["anaEndMs"]
                           for i in insts if i["key"] in used)]
    conf = sh.drift_confound(merged_pairs, a, b, delta=cmp_cyc.get("delta"),
                             cap=cap)

    days = len(sh.local_dates(cyc_pairs))
    g = sh.gate(days=days, a=a, b=b, confound=conf, min_days_ov=args.min_days)

    cmp_rows, confs = _cmp_rows(device, params, rows, series=series,
                                insts=insts, cap=cap)
    attention = [r for r in cmp_rows
                 if not r[9].startswith(("未见差异", "样本不足"))]

    if args.full_json:
        cli.emit_object({
            "device": {"deviceId": device, "deviceName": dev.get("deviceName")},
            "window": {"start": sh.tf_full(t0), "end": sh.tf_full(t1)},
            "prepare": info,
            "shiftDefs": sh.shift_defs(),
            "instances": insts,
            "cycleParam": cp,
            "cycleCapSec": cap,
            "sides": {"A": a, "B": b},
            "cycleCompare": cmp_cyc,
            "driftConfound": conf,
            "driftConfoundByParam": confs,
            "gate": g,
            "rows": rows,
        })
        if args.strict and g["conclusive"] and attention:
            return 1
        return 0

    if conf.get("slopePerHour") is not None and conf.get("gapHours") is not None:
        drift_text = (f"全日斜率 {conf['slopePerHour']:+.3f} s/h"
                      f"（r²={conf['r2'] if conf['r2'] is not None else float('nan'):.3f}，"
                      f"n={conf['n']}），两侧平均时刻相差 {conf['gapHours']:+.2f} h；"
                      f"{conf.get('note') or ''}")
    else:
        drift_text = conf.get("note") or "未做混淆折算"

    verdict_rows = [
        ["设备", f"{device} {dev.get('deviceName') or ''}".strip()],
        ["窗口", f"{sh.tf_full(t0)} → {sh.tf_full(t1)}"],
        ["班次定义", "；".join(f"{c} {d['name']} {d['start']}–{d['end']}"
                              for c, d in sorted(sh.shift_defs().items()))],
        ["数据天数", f"{days} 天（本地日期），闸门要求 ≥ {g['minDays']} 天"],
        ["结论级别", sh.gate_line(g)],
        ["A 班合并", f"{a['n']} 个样本（{len(a['instances'])} 个实例，窗口覆盖 "
                     f"{cli.fmt_pct(a.get('shiftCoverage'), 0)}，样本覆盖 "
                     f"{cli.fmt_pct(a['coverage'], 0)}），中位数 "
                     f"{cli.fmt_num(a.get('median'), 5)} s"],
        ["B 班合并", f"{b['n']} 个样本（{len(b['instances'])} 个实例，窗口覆盖 "
                     f"{cli.fmt_pct(b.get('shiftCoverage'), 0)}，样本覆盖 "
                     f"{cli.fmt_pct(b['coverage'], 0)}），中位数 "
                     f"{cli.fmt_num(b.get('median'), 5)} s"],
        ["循环时间 A−B", f"{cli.fmt_num(cmp_cyc.get('delta'), 4)} s（"
                         f"{cmp_cyc['deltaPct'] * 100:+.2f}% / "
                         f"{cmp_cyc['deltaSigma']:+.2f}σ）"
                         if cmp_cyc.get("deltaPct") is not None else "—"],
        ["漂移混淆折算", drift_text],
        ["能说什么", "各实例的循环时间分布与覆盖率" if not g["conclusive"]
                     else "A/B 班差异方向与幅度"],
        ["不能说什么", "哪班更好；是否由班次造成；产量与不良（库里没有）"],
    ]

    notes = [
        "数据准备：" + sh.prep_note(info),
        sh.instance_note(insts) + "。实例按班次开始时刻编号，夜班跨零点不会被并组。",
        sh.coverage_note(insts, rows, param=cp) + "。",
        "口径：循环时间已剔除长读数（> "
        f"{cli.fmt_num(cap, 5)} s = 中位数 × {sh.idle_cap_ratio()}），"
        "长读数是停机累计，混进来会让均值与 σ 失真。",
        "字段口径：shift 是 field 不是 tag（入库时按北京时间判定，2026-08-01 全量"
        "与按 _time 重算一致）；batchId 每行唯一，不能当批次分组键。",
        "边界护栏：班次边界前后各排除 "
        f"{args.guard if args.guard is not None else sh.guard_min()} 分钟，"
        "避免跨界样本被错误归班。",
        sh.gate_line(g) + "。",
    ]

    blocks = [
        (H_INST, _inst_rows(insts, rows, cp), "班次实例与覆盖率", None),
        (H_CMP, cmp_rows, "A / B 班对比（按差异量降序，循环时间置顶）",
         ["差值 = A 均值 − B 均值；差异量 = 差值 / 合并标准差。"
          f"循环时间阈值 差值% ≥ {sh.cycle_diff_pct() * 100:.0f}% 或 "
          f"{sh.param_diff_sigma():.1f}σ；其它点位只看 {sh.param_diff_sigma():.1f}σ"
          "（无可靠量纲/公差，百分比差异没有判据意义）。",
          "标「疑漂移」= 该点位自身的全日线性趋势（r² 达标）折算后已能解释 "
          "≥ 50% 的差值，差值更可能来自时段而不是班次。",
          ("当前结论级别是**观察性**：表里的「需关注 / 差异显著」只表示数字跨过了"
           "阈值，不表示班次效应成立。" if not g["conclusive"] else
           "结论级别到位：阈值判定与混淆折算均通过，可作为班次差异结论使用。")]),
        (H_VERDICT, verdict_rows, "结论", None),
    ]

    if args.out:
        text = "\n\n".join(cli.render(rs, hs, fmt=args.fmt, title=t,
                                      notes=nt).rstrip("\n")
                           for hs, rs, t, nt in blocks) + "\n"
        p = Path(args.out).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"[written] {p}", file=sys.stderr)
    else:
        first = True
        for hs, rs, t, nt in blocks:
            if not first:
                sys.stdout.write("\n")
            sys.stdout.write(cli.render(rs, hs, fmt=args.fmt, title=t, notes=nt))
            first = False
        for n in notes:
            cli.note(n)

    if args.strict and g["conclusive"] and attention:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
