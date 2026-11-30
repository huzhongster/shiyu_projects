#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""循环时间日报：分布 / 稳定性 / 小时漂移 / 停机估算，一屏看完。

用法示例
--------
    # 默认：唯一带 PW_T_CYC 的设备（11# 布勒压铸机 SP-YZ-JQ0443）
    python3 cycle_report.py --fmt table

    # 指定设备与窗口
    python3 cycle_report.py --device SP-YZ-JQ0443 \
        --start 2026-08-01 --stop "2026-08-02 00:00:00"

    # 想看没裁剪的原始数据（会把 9.68 h 冻结段算进中位数）
    python3 cycle_report.py --no-trim-freeze

输出约定
--------
* 分布与稳定性一律用**剔除长读数后**的口径；长读数是停机累计，会把 cv 拉爆
  （实测全量 cv=2.56 vs 剔除后 0.045，同一个"稳定"过程被读成"失控"）。
* 节拍达成率、OEE 永远是「不可计算」，理由单独列出——绝不输出假的百分数。
* "数据准备"行必须保留：它说明中位数是在哪个窗口上算的。

退出码：0 正常；1 传了 ``--strict`` 且判定漂移或明显不稳；2 参数错误；3 连接失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import _cycle as cy             # noqa: E402
import cc_cli as cli            # noqa: E402

HEADERS = ["指标", "值", "口径 / 说明"]


def _rows(dev, d, ev, ap_proxy, drift, info) -> list:
    rb = d["robust"] or {}
    tot = d["total"] or {}
    q = d["quantiles"]
    rows = [
        ["设备", f"{dev.get('deviceId')} {dev.get('deviceName') or ''}".strip(),
         "点位 " + cy.cycle_param()],
        ["读数窗口", f"{cy.tf(ev_window(d, info)[0])} → {cy.tf(ev_window(d, info)[1])}",
         "裁剪后有效读数的首末时间"],
        ["有效读数", d["n"], f"原始 {info.get('rawSamples')} 个 → 裁剪 "
                             f"{info.get('keptSamples')} 个"],
        ["循环时间中位数", cli.fmt_num(rb.get("median"), 5) + " s",
         "剔除长读数后的稳健口径（定阈值用的是全量中位数 "
         f"{cli.fmt_num(d.get('medianForCap'), 5)} s）"],
        ["p05 / p25 / p75", f"{cli.fmt_num(q.get('p05'), 5)} / "
                            f"{cli.fmt_num(q.get('p25'), 5)} / "
                            f"{cli.fmt_num(q.get('p75'), 5)} s", "同一口径分位"],
        ["p95 / p99", f"{cli.fmt_num(q.get('p95'), 5)} / "
                      f"{cli.fmt_num(q.get('p99'), 5)} s", "同一口径分位"],
        ["最短 / 最长（剔除后）", f"{cli.fmt_num(rb.get('min'), 5)} / "
                                  f"{cli.fmt_num(rb.get('max'), 5)} s",
         f"上限 {cli.fmt_num(d['cap'], 5)} s = 中位数 × {d['capRatio']}"],
        ["稳定性", d["stability"]["label"],
         f"cv({cli.fmt_num(d['stability']['cv'], 4)})，分档 "
         f"{' / '.join(str(x) for x in cy.stability_bands())}"],
        ["全量 cv（含长读数）", cli.fmt_num(tot.get("cv"), 4),
         "只作对照：长读数会把 cv 抬到无意义，切勿据此判稳定性"],
        ["最长单读数", cli.fmt_num(tot.get("max"), 6) + " s",
         f"≈ {cy.dur(tot.get('max'))}；时长寄存器在停机时继续累加"],
        ["长读数", f"{d['nLong']} 个（{cli.fmt_pct(d['longRatio'])}）",
         f"读数 > {cli.fmt_num(d['cap'], 4)} s，按停机处理，不计入节拍分布"],
        ["停机事件", f"{ev['eventCount']} 次", "连续相同读数已合并（见 --max-gap）"],
        ["累计停机估算", cy.dur(ev["totalIdleSec"]),
         f"每次 = 读数 − 全量中位循环时间({cli.fmt_num(ev.get('median'), 5)} s) 后求和"],
        ["最长一次停机", cy.dur(ev["maxEventSec"]), "取单次事件最大值"],
        ["小时漂移", (f"{cli.fmt_num(drift.get('slopePerHour'), 4)} s/h"
                      if drift.get("ok") else "不可判定"),
         (f"r²={cli.fmt_num(drift.get('r2'), 4)}，总变化 "
          f"{cli.fmt_num(drift.get('totalChange'), 4)} s"
          f"（{cli.fmt_pct(drift.get('pctChange'))}），"
          f"判定 {'漂移' if (drift.get('drift') or {}).get('drifted') else '未漂移'}"
          if drift.get("ok") else drift.get("reason") or "—")],
        ["可用率（推断值）",
         (cli.fmt_pct(ap_proxy.get("availability"))
          if ap_proxy.get("ok") else "不可计算"),
         (f"1 − 停机/窗口（窗口 {cy.dur(ap_proxy.get('windowsSec'))}），"
          f"{ap_proxy.get('label')}" if ap_proxy.get("ok")
          else ap_proxy.get("reason") or "—")],
        ["节拍达成率", "不可计算",
         "理论节拍 takt_time_s 未提供（MES 工艺主数据）"],
        ["OEE", "不可计算", "性能/质量受阻，见 oee_readiness.py"],
    ]
    return rows


def ev_window(d, info):
    """输出用的首末时间（有效读数窗口）。"""
    return info.get("firstMs"), info.get("lastMs")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="循环时间分布 / 稳定性 / 漂移 / 停机估算（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="节拍达成率与 OEE 永远不可计算：缺 takt_time_s 与 NG 计数。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {cy.cycle_param()} 的设备")
    ap.add_argument("--cap-ratio", type=float, metavar="R",
                    help=f"长读数阈值 = 中位数 × R，默认 {cy.idle_cap_ratio()}")
    ap.add_argument("--max-gap", type=float, metavar="SEC",
                    help=f"相邻读数间隔超过此值不算同一段，默认 "
                         f"{cy.DEFAULT_MAX_GAP_SEC:.0f} s")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀（会把冻结值算进中位数）")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="冻结裁剪后的解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构（含逐事件明细），忽略 --fmt")
    ap.add_argument("--strict", action="store_true",
                    help="判定漂移或明显不稳时退出码 1")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        cy.preflight(not args.no_invariants)
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    try:
        dev = cy.pick_device(args.device)
        device = dev["deviceId"]
        pairs, info = cy.load(device, args.start, args.stop,
                              trim_freeze=not args.no_trim_freeze,
                              warmup=args.warmup)
    except RuntimeError as exc:
        cli.die(str(exc), 3)
    except Exception as exc:                       # noqa: BLE001
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    if not pairs:
        cli.die(f"{device} 的 {cy.cycle_param()} 在给定窗口内没有有效读数"
                f"（原始 {info.get('rawSamples')} 个，剔除后 0 个）", 3)

    info["firstMs"] = pairs[0][0]
    info["lastMs"] = pairs[-1][0]

    d = cy.distribution(pairs, ratio=args.cap_ratio)
    rows_h = cy.hourly(pairs, ratio=args.cap_ratio)
    drift = cy.hourly_drift(rows_h)
    ev = cy.stop_events(pairs, ratio=args.cap_ratio,
                        max_gap_sec=args.max_gap or cy.DEFAULT_MAX_GAP_SEC)
    apx = cy.availability_proxy(pairs, stops=ev, ratio=args.cap_ratio)

    unstable = d["stability"]["grade"] in ("BAD", "UNSTABLE")
    drifted = bool((drift.get("drift") or {}).get("drifted"))

    if args.full_json:
        cli.emit_object({
            "device": {"deviceId": device, "deviceName": dev.get("deviceName")},
            "param": cy.cycle_param(),
            "window": {"start": cy.tf(info["firstMs"]), "end": cy.tf(info["lastMs"])},
            "prepare": {"rawSamples": info.get("rawSamples"),
                        "keptSamples": info.get("keptSamples"),
                        "droppedNonPositive": info.get("droppedNonPositive"),
                        "freeze": info.get("freeze") or {}},
            "taktTimeSec": cy.takt_time_s(),
            "distribution": d,
            "hourly": rows_h,
            "drift": drift,
            "stops": ev,
            "availabilityProxy": apx,
            "oee": {"readiness": cy.oee_readiness(),
                    "blockers": cy.oee_blockers()},
        })
        return 1 if (args.strict and (unstable or drifted)) else 0

    notes = [
        "数据准备：" + cy.prep_note(info),
        "口径：中位数/分位/稳定性只看**剔除长读数后**的样本；长读数是停机累计，"
        "混进去会让 cv 从 0.045 变成 2.56。",
        cy.dist_note(d) + "。",
        cy.stop_note(ev) + "。",
        ("小时漂移：" + (f"{drift['firstHour']} 的 {drift['firstMedian']:.2f} s → "
                         f"{drift['lastHour']} 的 {drift['lastMedian']:.2f} s，"
                         f"斜率 {drift['slopePerHour']:+.3f} s/h，r²={drift['r2']:.3f}"
                         if drift.get("ok") else drift.get("reason"))),
        "推断值边界：本项目没有 run-state 信号，「设备在运行」只能由循环读数 > 0 "
        "反推，会高估可用率；短暂停机若没有产生循环读数就识别不到。",
        "不可计算：理论节拍 takt_time_s 缺失 → 没有节拍达成率、没有真实的 "
        "Performance，因此**不给 OEE 整值**。",
        "事件口径：同一个读数会被相邻多个样本重复上报（采样 ~60 s vs 循环 ~94 s），"
        "已按连续相同读数合并，否则停机时长会翻倍。",
    ]

    cli.emit(_rows(dev, d, ev, apx, drift, info), HEADERS, fmt=args.fmt,
             out=args.out, title="循环时间日报", notes=notes)

    if args.strict and (unstable or drifted):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
