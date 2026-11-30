#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""过程能力 / 控制图「就绪度」体检：能不能算 Cpk，缺什么。

本项目的硬约束
--------------
78 个点位的 ``lsl`` / ``usl`` / ``target`` **全部为 null**，``limitSource`` 全是
``pending``。规范限没进字典之前，Cp / Cpk / Pp / Ppk 一律**不可计算**——
用实测数据的 min/max 或 μ±3σ 反推出来的数不是规范限，据此算出的 Cpk 是自证式
循环，不能写进任何报告。

这个脚本把「缺什么」逐项列清楚，并给出三条**参考线**（明确标注仅为监控参考），
让上游在拿到真规范限之前有一个可用的对照。

用法示例
--------
    python3 capability_readiness.py --fmt table
    python3 capability_readiness.py --param PW_T_CYC --fmt table
    python3 capability_readiness.py --param PW_V_CF --full-json
    python3 capability_readiness.py --require-spec

退出码：0 正常；1 ``--require-spec`` 且缺规范限；2 参数错误；3 取数失败。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import _spc as sp              # noqa: E402
import cc_dict as cd          # noqa: E402
import cc_cli as cli          # noqa: E402

H_CHECK = ["检查项", "状态", "说明"]
H_LIMIT = ["参考线口径", "中心", "σ", "下限", "上限", "用途"]


def _yn(ok, yes="满足", no="不满足"):
    return ("✔ " + yes) if ok else ("✗ " + no)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="过程能力就绪度体检（规范限/单位/分布/平稳性，只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="没有规范限时 Cpk 恒为 null；参考线只作监控用，不得入库。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {sp.cycle_param()} 的设备")
    ap.add_argument("--param", metavar="CODE",
                    help=f"点位代码，默认 {sp.cycle_param()}")
    ap.add_argument("--k", type=float, metavar="SIGMA",
                    help=f"参考线的 σ 倍率，默认 {sp.suggested_k()}")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="不压连续重复上报")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="冻结裁剪后的解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--require-spec", action="store_true",
                    help="缺规范限时以退出码 1 结束（CI 里可用来盯字典补齐进度）")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构，忽略 --fmt")
    cli.add_format_args(ap, default="md")

    args = ap.parse_args(argv)

    try:
        dev = sp.pick_device(args.device)
        device = dev["deviceId"]
    except RuntimeError as exc:
        cli.die(str(exc), 2)

    param = (args.param or sp.cycle_param()).upper()
    point = cd.get_point(device, param)
    if not point:
        cli.die(f"设备 {device} 没有点位 {param}", 2)
    if not args.no_invariants:
        gr = cd.guard(point, min_samples=sp.min_subgroups())
        if gr.get("skip"):
            cli.die(f"该点位不能做能力评估：{gr.get('reason')}"
                    f"（{gr.get('hint')}）", 2)
    try:
        pairs, info = sp.load(device, param, args.start, args.stop,
                              trim_freeze=not args.no_trim_freeze,
                              warmup=args.warmup,
                              dedupe_dups=not args.no_dedupe)
    except RuntimeError as exc:
        cli.die(str(exc), 2)
    except Exception as exc:                      # noqa: BLE001
        cli.die(f"取数失败：{exc}", 3)

    if not pairs:
        cli.die(f"{device} / {param} 在该窗口内没有可用读数", 3)

    vals = [v for _, v in pairs]
    spec = cd.effective_limits(point)
    unit_info = cd.effective_unit(point) or {}
    mean_info = cd.effective_meaning(point) or {}
    cap = sp.capability(vals, lsl=spec.get("lsl"), usl=spec.get("usl"))
    sug = sp.suggested_limits(vals, k=args.k if args.k else None)
    choice = sp.chart_choice(pairs)
    mod = choice.get("modality") or {}
    basis = choice.get("basis") or {}
    trend = choice.get("trend") or {}
    rho = sp.autocorr1(vals)
    if rho is None:
        rho_txt = "样本不足，无法估计"
    else:
        rho_txt = (f"{rho:.3f}（阈值 {sp.autocorr_warn():g}，"
                   "超阈值时常规 SPC 判据不可靠）")

    stable_txt = "稳定（无显著漂移/水平跳变）"
    if choice.get("kind") == "residual":
        stable_txt = (f"存在线性趋势 {trend.get('slopePerHour'):+.4g}/h，"
                      f"r² {trend.get('r2'):.3f}")
    elif basis.get("levelShift"):
        stable_txt = (f"水平跳变：整体稳健σ {basis.get('spread'):.4g} 是短期 σ "
                      f"{basis.get('local'):.4g} 的 {basis.get('ratio'):.1f} 倍")
    elif mod.get("bimodal"):
        stable_txt = ("分布双峰：" + " / ".join(
            f"{p['center']:.4g}" for p in (mod.get("peaks") or [])))

    rows = [
        ["规范限 lsl / usl",
         _yn(spec.get("has_spec"), "已给出", "缺失"),
         (f"lsl {spec.get('lsl')} / usl {spec.get('usl')}"
          if spec.get("has_spec")
          else "字典里 lsl/usl 均为 null——能力指数没有分母，无法计算")],
        ["规范限来源", spec.get("source") or "pending",
         "limitSource=pending 表示规范限还没录入；不得用实测数据顶替"],
        ["目标值 target",
         _yn(spec.get("has_target"), "已给出", "缺失"),
         str(spec.get("target")) if spec.get("has_target")
         else "target 为 null，无法做「偏离目标」类判读"],
        ["单位 unit",
         _yn(bool(unit_info.get("value")), "已确认", "未确认"),
         (f"{unit_info.get('value')}（来源 {unit_info.get('source')}）"
          if unit_info.get("value")
          else "unit 为 null；σ 与限值只有数值意义，不能与图纸/工艺卡比对")],
        ["点位含义",
         _yn(bool(mean_info.get("confirmed")), "已确认", "未确认"),
         str(mean_info.get("value") or "—")],
        ["可用样本",
         _yn(len(vals) >= sp.min_subgroups(), "充足", "不足"),
         f"{len(vals)} 个（去重后，要求 ≥ {sp.min_subgroups()}）；"
         f"裁剪前原始 {info.get('rawCount', 0)} 条，压掉连续重复上报 "
         f"{info.get('dupRemoved', 0)} 个"],
        ["分布形态",
         "双峰" if mod.get("bimodal") else "单峰",
         (mod.get("reason") or "—") + "；双峰数据不能直接算 Cpk"],
        ["平稳性", "稳定" if not (trend.get("drifted") or basis.get("levelShift")
                                 or mod.get("bimodal")) else "不平稳",
         stable_txt],
        ["自相关（滞后1）",
         _yn(rho is not None and abs(rho) <= sp.autocorr_warn(), "可接受", "偏强"),
         rho_txt],
        ["Cp / Cpk", "不可计算" if not cap.get("computable") else "可计算",
         cap.get("reason") or sp.grade_line(cap)],
        ["Pp / Ppk", "不可计算" if not cap.get("computable") else "可计算",
         cap.get("reason") or sp.grade_line(cap)],
    ]

    def _lim(d):
        if not d or d.get("sigma") is None:
            return ["—", "—", "—", "—", "σ 不可估计"]
        return [cli.fmt_num(d.get("center"), 6), cli.fmt_num(d.get("sigma"), 4),
                cli.fmt_num(d.get("lower"), 6), cli.fmt_num(d.get("upper"), 6), ""]

    lim_rows = []
    r = _lim(sug.get("classic"))
    lim_rows.append(["均值 ± k×整体σ"] + r[:4] +
                    ["含全部变异，最宽的参考带"])
    r2 = _lim(sug.get("robust"))
    lim_rows.append(["中位数 ± k×差分稳健σ"] + r2[:4] +
                    ["抗跳变，适合连续监控"])
    r3 = _lim(sug.get("spread"))
    lim_rows.append(["中位数 ± k×整体稳健σ"] + r3[:4] +
                    ["平台+跳变序列用这条"])
    emp = sug.get("empirical") or {}
    lim_rows.append(["经验分位（0.135% / 99.865%）",
                     cli.fmt_num(emp.get("p50"), 6), "—",
                     cli.fmt_num(emp.get("p0_135"), 6),
                     cli.fmt_num(emp.get("p99_865"), 6),
                     "不假设分布，但它就是数据的首尾"])

    can, cannot = [], []
    can.append("给出该点位的实测分布、中位数、分位数与 σ 估计")
    can.append("给出监控用参考线与超限事件时间")
    cannot.append("给出 Cp / Cpk / Pp / Ppk —— 缺规范限")
    cannot.append("给出合格率 / 不良率 —— 缺规范限")
    cannot.append("把参考线当规范限写回字典 —— 会造成自证式 Cpk")
    if mod.get("bimodal"):
        cannot.append("用单一正态假设描述该点位 —— 实测为双峰分布")
    if trend.get("drifted") or basis.get("levelShift"):
        cannot.append("拿全窗口 σ 算能力指数 —— 过程不平稳，能力指数无意义")

    concl = [["能说什么", "；".join(can)],
             ["不能说什么", "；".join(cannot)],
             ["补齐后才能得到什么",
              "拿到 lsl/usl 后可用 capability_readiness.py 直接输出 Cpk/Ppk；"
              "在此之前所有能力类问题一律回答「规范限未录入，不可计算」"]]

    notes = [
        "数据准备：" + sp.prep_note(info),
        sug.get("disclaimer") or "建议限仅供监控参考。",
        f"参考线的 σ 倍率 k = {sug.get('k'):g}"
        f"（配置 spc.capability.suggested_limits.k）。",
    ]
    if str(param).upper().startswith("RE_"):
        notes.append(f"注意：{param} 是设定值（RE_ 前缀），设定值不做能力评估。")

    if args.full_json:
        cli.emit_object({
            "device": device, "param": param,
            "point": {"propertyName": point.get("propertyName"),
                      "dataType": point.get("dataType"),
                      "unit": unit_info, "meaning": mean_info},
            "spec": spec, "capability": cap,
            "suggested_limits": sug, "chart": choice,
            "autocorr1": rho,
            "prepare": {k2: v for k2, v in info.items() if k2 != "rawSeries"},
        }, fmt="json", out=args.out, title="capability_readiness")
        return 1 if (args.require_spec and not spec.get("has_spec")) else 0

    blocks = [(H_CHECK, rows, f"就绪度体检（{device} / {param}）", notes),
              (H_LIMIT, lim_rows, "监控参考线（不是规范限）", None),
              (["项目", "内容"], concl, "结论边界", None)]

    if args.out:
        text = "\n\n".join(
            cli.render(rs, hs, fmt=args.fmt, title=t, notes=nt).rstrip("\n")
            for hs, rs, t, nt in blocks)
        Path(args.out).expanduser().write_text(text + "\n", encoding="utf-8")
        print(f"[written] {args.out}", file=sys.stderr)
    else:
        for hs, rs, t, nt in blocks:
            sys.stdout.write(cli.render(rs, hs, fmt=args.fmt, title=t, notes=nt))
            sys.stdout.write("\n")

    if args.require_spec and not spec.get("has_spec"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
