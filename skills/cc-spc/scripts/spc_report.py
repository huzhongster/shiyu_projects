#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单点位控制图报告：先把「该用哪种图」定下来，再谈判异。

为什么不是「直接算均值 ±3σ」
---------------------------
2026-08-01 的实测：

* ``PW_T_CYC`` 有显著线性漂移（−1.0 s/h，r² 0.83）。用经典 I-MR，
  350 个点里 **78.9 %** 落在均值 ±3σ 之外——那不是失控，是把漂移当成了失控。
* ``AT_P_NACC_A1`` 由平台 + 跳变构成：短期 σ（移动极差）1.18，整体稳健 σ
  15.51。用短期 σ 建限，26 252 个点里 **98.7 %** 超限。
* 全序列滞后 1 自相关 0.62~0.98，Western Electric 的 WE2/WE5/WE6 几乎恒真
  （实测 AT_P_NACC_A1 触发 2 751 / 1 093 段），所以默认只启用 WE1。

这个脚本把「图种选择 → 限值 → 判异 → 稳定性判定」按顺序摆出来，
并把**被否决的口径**也列成对照，方便说明「为什么不是那个数」。

用法示例
--------
    python3 spc_report.py --fmt table
    python3 spc_report.py --param PW_V_CF --fmt table
    python3 spc_report.py --param PW_T_CYC --rules WE1,WE2 --top 5
    python3 spc_report.py --param PW_T_CYC --no-trim-freeze --no-dedupe
    python3 spc_report.py --param PW_L_B --full-json --strict

退出码：0 正常；1 ``--strict`` 且有违规段；2 参数错误/不变量 FAIL；3 取数失败。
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

H_VERDICT = ["项目", "内容"]
H_ALT = ["口径", "中心线", "σ", "LCL", "UCL", "超限点", "超限占比"]
H_RULE = ["准则", "名称", "段数", "被判点数", "首段", "末段"]
H_TOP = ["准则", "开始", "结束", "点数", "说明"]


def _ooc(points, cl, sigma, *, k=3.0):
    """超限点数量与占比（``sigma`` 为空时返回 0 / None）。"""
    if not points or not sigma:
        return 0, None
    n = sum(1 for _, v in points if abs(v - cl) > k * sigma)
    return n, n / len(points)


def _alt_rows(pairs, chosen: str):
    """三种口径的对照，标出实际选中的那个。"""
    vals = [v for _, v in pairs]
    rows = []

    i = sp.imr(vals)
    n, p = _ooc(pairs, i.get("cl"), i.get("sigma"))
    rows.append([("经典 I-MR" if chosen != "imr" else "经典 I-MR ✔"),
                 cli.fmt_num(i.get("cl"), 6), cli.fmt_num(i.get("sigma"), 4),
                 cli.fmt_num(i.get("lcl"), 6), cli.fmt_num(i.get("ucl"), 6),
                 n, cli.fmt_pct(p)])

    rc = sp.robust_chart(vals)
    pts = list(pairs)
    n2, p2 = _ooc(pts, rc.get("cl"), rc.get("sigma"))
    basis = rc.get("basis") or {}
    tag = "稳健图" if chosen != "robust" else "稳健图 ✔"
    if basis.get("levelShift"):
        tag += "（整体σ）"
    rows.append([tag, cli.fmt_num(rc.get("cl"), 6),
                 cli.fmt_num(rc.get("sigma"), 4),
                 cli.fmt_num(rc.get("lcl"), 6), cli.fmt_num(rc.get("ucl"), 6),
                 n2, cli.fmt_pct(p2)])

    res = sp.residual_chart(pairs)
    rp = res.get("points") or []
    n3, p3 = _ooc(rp, 0.0, res.get("sigma"))
    rows.append([("残差图" if chosen != "residual" else "残差图 ✔"),
                 cli.fmt_num(0.0, 6), cli.fmt_num(res.get("sigma"), 4),
                 cli.fmt_num(res.get("lcl"), 6), cli.fmt_num(res.get("ucl"), 6),
                 n3, cli.fmt_pct(p3)])
    return rows


def _rules_for(ids: str | None, enable_all: bool):
    cfg = sp.rules_cfg()
    if enable_all:
        return [dict(r, enabled=True) for r in cfg]
    if not ids:
        return cfg
    want = {x.strip().upper() for x in ids.split(",") if x.strip()}
    unknown = want - {str(r.get("id")).upper() for r in cfg}
    if unknown:
        cli.die(f"未知准则：{', '.join(sorted(unknown))}", 2)
    return [dict(r, enabled=str(r.get("id")).upper() in want) for r in cfg]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="单点位控制图报告（图种选择 + 控制限 + 判异，只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="默认只启用 WE1（超限）；--rules 可显式打开其它准则。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {sp.cycle_param()} 的设备")
    ap.add_argument("--param", metavar="CODE",
                    help=f"点位代码，默认 {sp.cycle_param()}")
    ap.add_argument("--subgroup", type=int, metavar="N",
                    help=f"Xbar-R 子组大小，默认 {sp.subgroup_size()}")
    ap.add_argument("--k", type=float, metavar="SIGMA",
                    help="控制限倍率，默认 3.0")
    ap.add_argument("--rules", metavar="IDS",
                    help="只启用这些准则（逗号分隔，如 WE1,WE2）；默认读配置")
    ap.add_argument("--all", action="store_true",
                    help="启用全部 8 条 Western Electric 准则（命中率会很高）")
    ap.add_argument("--top", type=int, metavar="N",
                    help="违规明细最多列几段，默认 10")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="不压连续重复上报（会让 σ 塌成 0、控制限无效）")
    ap.add_argument("--warmup", type=float, metavar="SEC",
                    help="冻结裁剪后的解冻缓冲秒数，默认取配置")
    ap.add_argument("--no-invariants", action="store_true",
                    help="跳过存储不变量前置检查")
    ap.add_argument("--strict", action="store_true",
                    help="有违规段时以退出码 1 结束")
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
            cli.die(f"该点位不能做波动分析：{gr.get('reason')}"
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
        cli.die(f"{device} / {param} 在该窗口内没有可用读数"
                f"（原始 {info.get('rawCount', 0)} 条，裁剪后 0 条）", 3)
    if len(pairs) < sp.min_subgroups():
        cli.note(f"警告：可用样本仅 {len(pairs)} 个，少于 "
                 f"{sp.min_subgroups()}，控制限不可靠。")

    k = float(args.k or 3.0)
    choice = sp.chart_choice(pairs)
    g = sp.chart_for(pairs, k=k, choice=choice)
    if not g or not g.get("sigma"):
        cli.die("无法建图：σ 估计为 0 或样本不足（尝试 --no-dedupe 之外的参数）", 2)

    rules = _rules_for(args.rules, args.all)
    vios = sp.we_rules(g["points"], cl=g["cl"], sigma=g["sigma"], rules=rules)
    summ = sp.violation_summary(vios)
    sv = sp.stability_verdict(vios, g["n"])
    rho = sp.autocorr1([v for _, v in g["points"]])
    ac_note = sp.autocorr_note([v for _, v in g["points"]], rho=rho)

    enabled = [str(r.get("id")) for r in rules if r.get("enabled", True)]
    unit_info = cd.effective_unit(point) or {}
    unit = unit_info.get("value")
    trending = (g.get("trend") or {})

    if g["kind"] == "residual":
        sigma_src = "残差标准误（√(SSE/(n−2))）"
    elif g["kind"] == "robust":
        basis = g.get("basis") or {}
        sigma_src = ("整体稳健σ（1.4826×MAD）" if basis.get("levelShift")
                     else "差分稳健σ（中位移动极差/0.9539）")
    else:
        sigma_src = "移动极差估计（平均移动极差/1.128）"

    verdict = [
        ["点位", f"{device} / {param}（{point.get('propertyName') or param}"
                 f"{'，单位 ' + unit if unit else '，单位未确认'}）"],
        ["样本", f"{g['n']} 个参与建图（裁剪前原始 {info.get('rawCount', 0)} 条，"
                 + ("未压重复上报，移动极差含大量 0，控制限偏窄"
                    if args.no_dedupe
                    else f"压掉连续重复上报 {info.get('dupRemoved', 0)} 个") + "）"],
        ["图种", f"{g['label']}"],
        ["为什么", choice.get("reason") or "—"],
        ["中心线", cli.fmt_num(g["cl"], 6)],
        ["σ", f"{cli.fmt_num(g['sigma'], 4)}（{sigma_src}）"],
        ["控制限", f"LCL {cli.fmt_num(g['lcl'], 6)} ／ UCL {cli.fmt_num(g['ucl'], 6)}"
                   f"（±{k:g}σ）"],
    ]
    if g["kind"] == "residual":
        verdict.append(["趋势", f"{trending.get('slopePerHour'):+.4g} 每小时，r² "
                                f"{trending.get('r2'):.3f}，全程 "
                                f"{trending.get('totalChange'):+.4g}"
                                f"{'（判定漂移）' if trending.get('drifted') else ''}"])
        verdict.append(["残差局部σ", f"{cli.fmt_num(g.get('sigmaLocal'), 4)}"
                                    "（仅供参考：只反映相邻读数抖动，不能拿来建限）"])
    verdict += [
        ["启用准则", ", ".join(enabled) if enabled else "无"],
        ["判异结果", f"{len(vios)} 段，{sv['density']:.1%} 的点被命中 → "
                     f"{sv['verdict']}"],
        ["稳定判定", sv["text"]],
        ["自相关", f"{rho:.3f}" if rho is not None else "样本不足，无法估计"],
        ["判据口径", ac_note or "滞后 1 自相关未超阈值，准则的独立性前提基本成立。"],
    ]

    rule_rows = [[s["rule"], s["name"], s["count"], s["hits"],
                  sp.tf_sec(s["firstMs"]), sp.tf_sec(s["lastMs"])]
                 for s in summ]
    top = int(args.top if args.top is not None else 10)
    ordered = sorted(vios, key=lambda v: (-(v.get("hitCount") or 0),
                                          v["startMs"]))
    top_rows = [[v["rule"], sp.tf_sec(v["startMs"]), sp.tf_sec(v["endMs"]),
                 v.get("hitCount"), v.get("detail") or ""]
                for v in ordered[:top]]

    notes = [
        "数据准备：" + sp.prep_note(info),
        "图种选择顺序：漂移（r² ≥ 0.5 且漂移量 ≥ 2σ）→ 水平跳变（整体σ > 2×短期σ）"
        " → 双峰 → 经典 I-MR；上表「备选口径」列出三种口径各自的超限占比。",
        "去重口径：采样周期短于过程变化周期，同一读数会被重复上报。"
        "不压重复时移动极差被大量 0 主导——实测 PW_T_CYC 不去重时 960 个移动极差"
        "里 611 个为 0、中位移动极差为 0（稳健σ 无法估计），平均移动极差从 "
        "0.4002 s 掉到 0.1455 s，经典 I-MR 超限点从 276/350 涨到 873/961。",
        "Western Electric 准则的独立性前提在强自相关序列上不成立，"
        "所以默认只启用 WE1；--rules / --all 可显式打开其它准则。",
    ]
    if str(param).upper().startswith("RE_"):
        notes.append(f"注意：{param} 是设定值（RE_ 前缀），设定值本身由工艺给定、"
                     "不做统计过程控制，这里只是把它的变化当事件看；"
                     "SPC 的对象应是实测值（PW_/AT_ 前缀）。")
    if unit is None:
        notes.append("该点位 unit 未确认（字典里为 null），σ 与限值只有数值意义。")

    blocks = [
        (H_VERDICT, verdict, f"控制图结论（{device} / {param}）", notes),
        (H_ALT, _alt_rows(pairs, g["kind"]), "备选口径对照（硬用会怎样）", None),
        (H_RULE, rule_rows, "判异摘要（按准则聚合）",
         None if rule_rows else ["未触发任何启用中的准则。"]),
        (H_TOP, top_rows, f"违规明细（前 {top} 段，按点数排序）",
         None if top_rows else ["无违规段。"]),
    ]

    if args.full_json:
        cli.emit_object({
            "device": device, "param": param,
            "point": {"propertyName": point.get("propertyName"),
                      "unit": unit, "dataType": point.get("dataType")},
            "prepare": {k2: v for k2, v in info.items()
                        if k2 not in ("rawSeries",)},
            "chart": {k2: g.get(k2) for k2 in
                      ("kind", "label", "cl", "sigma", "ucl", "lcl", "n")},
            "choice": {"kind": choice.get("kind"),
                       "reason": choice.get("reason"),
                       "trend": choice.get("trend"),
                       "basis": choice.get("basis"),
                       "modality": choice.get("modality")},
            "rules": enabled, "autocorr1": rho,
            "violations": {"count": len(vios), "summary": summ,
                           "density": sv["density"],
                           "verdict": sv["verdict"], "text": sv["text"]},
        }, fmt="json", out=args.out, title="spc_report")
        return 0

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

    if args.strict and vios:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
