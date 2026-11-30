#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判异明细：把每个违规段展开，或按准则聚合看命中结构。

为什么不默认把 8 条准则全打开
-----------------------------
Western Electric 准则假设样本相互独立。本项目 2026-08-01 的实测滞后 1 自相关：

    PW_T_CYC 0.763 ／ PW_V_CF 0.713 ／ PW_L_B 0.800 ／ PW_T_SUM 0.659
    RE_S_I_A 0.623 ／ AT_P_NACC_A1 0.979

在这种强自相关下，WE2（连续 9 点同侧）、WE5（3 点中 2 点超 2σ）、WE6（5 点中
4 点超 1σ）几乎恒真：实测 AT_P_NACC_A1 打开时会分别触发 2 751 / 1 093 / 2 374
段，占满 26 252 个点。所以默认只启用 WE1（超限），其余用 ``--all`` 显式打开，
并把命中密度当「序列不平稳」的证据看，而不是当失控报警。

用法示例
--------
    python3 spc_rules.py --fmt table
    python3 spc_rules.py --param PW_V_CF --detail
    python3 spc_rules.py --param PW_T_CYC --all --summary
    python3 spc_rules.py --param PW_T_CYC --kind imr --detail --top 5
    python3 spc_rules.py --param PW_L_B --full-json --strict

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

H_HEAD = ["项目", "内容"]
H_SUM = ["准则", "名称", "段数", "被判点数", "首段", "末段"]
H_DET = ["准则", "开始", "结束", "点数", "说明"]

KINDS = ("auto", "imr", "robust", "residual")


def _rules_for(ids, enable_all):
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
        description="Western Electric 判异明细（只读）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="默认只启用 WE1；--all 打开全部 8 条（命中率会非常高）。")
    cli.add_window_args(ap)
    ap.add_argument("--device", metavar="ID",
                    help=f"设备号；默认自动选带 {sp.cycle_param()} 的设备")
    ap.add_argument("--param", metavar="CODE",
                    help=f"点位代码，默认 {sp.cycle_param()}")
    ap.add_argument("--kind", choices=KINDS, default="auto",
                    help="强制图种；auto 按序列特征自动选择（默认）")
    ap.add_argument("--k", type=float, metavar="SIGMA",
                    help="控制限倍率，默认 3.0")
    ap.add_argument("--rules", metavar="IDS",
                    help="只启用这些准则（逗号分隔，如 WE1,WE2）；默认读配置")
    ap.add_argument("--all", action="store_true",
                    help="启用全部 8 条准则")
    ap.add_argument("--detail", action="store_true",
                    help="输出逐段明细（默认只输出按准则聚合的摘要）")
    ap.add_argument("--summary", action="store_true",
                    help="强制只输出摘要（与 --detail 同时给时以 --detail 为准）")
    ap.add_argument("--top", type=int, metavar="N",
                    help="明细最多列几段，按点数降序；默认 20，0 表示不限")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁剪采集冻结前缀")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="不压连续重复上报")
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
                f"（原始 {info.get('rawCount', 0)} 条）", 3)

    k = float(args.k or 3.0)
    choice = sp.chart_choice(pairs)
    if args.kind != "auto":
        choice = {"kind": args.kind, "reason": f"由 --kind {args.kind} 强制指定"}
    g = sp.chart_for(pairs, k=k, choice=choice)
    if not g or not g.get("sigma"):
        cli.die("无法建图：σ 估计为 0 或样本不足", 2)

    rules = _rules_for(args.rules, args.all)
    vios = sp.we_rules(g["points"], cl=g["cl"], sigma=g["sigma"], rules=rules)
    summ = sp.violation_summary(vios)
    sv = sp.stability_verdict(vios, g["n"])
    enabled = [str(r.get("id")) for r in rules if r.get("enabled", True)]

    head = [
        ["点位", f"{device} / {param}"],
        ["图种", f"{g['label']}"],
        ["中心线 / σ", f"{cli.fmt_num(g['cl'], 6)} ／ {cli.fmt_num(g['sigma'], 4)}"],
        ["控制限", f"LCL {cli.fmt_num(g['lcl'], 6)} ／ UCL {cli.fmt_num(g['ucl'], 6)}"],
        ["启用准则", ", ".join(enabled) if enabled else "无"],
        ["参与点数", g["n"]],
        ["命中密度", f"{sv['density']:.1%} → {sv['verdict']}"],
        ["判读", sv["text"]],
    ]

    sum_rows = [[s["rule"], s["name"], s["count"], s["hits"],
                 sp.tf_sec(s["firstMs"]), sp.tf_sec(s["lastMs"])]
                for s in summ]

    lim = args.top if args.top is not None else 20
    ordered = sorted(vios, key=lambda v: (-(v.get("hitCount") or 0), v["startMs"]))
    if lim:
        ordered = ordered[:lim]
    det_rows = [[v["rule"], sp.tf_sec(v["startMs"]), sp.tf_sec(v["endMs"]),
                 v.get("hitCount"), v.get("detail") or ""] for v in ordered]

    notes = [
        "数据准备：" + sp.prep_note(info),
        "判据口径：WE1 只依赖单点与限值；WE2~WE8 依赖样本独立，"
        "强自相关序列上命中率高不代表失控。",
    ]
    if args.all:
        notes.append("已打开全部 8 条准则：请把命中密度当「序列不平稳」的证据，"
                     "不要逐段当报警处理。")
    if args.kind != "auto":
        notes.append(f"图种被 --kind 强制为 {args.kind}，可能与本数据的特征不符，"
                     "仅用于对照实验。")
    if str(param).upper().startswith("RE_"):
        notes.append(f"注意：{param} 是设定值（RE_ 前缀），设定值不做 SPC，"
                     "这里只是把它当事件序列看。")

    if args.full_json:
        cli.emit_object({
            "device": device, "param": param,
            "chart": {"kind": g["kind"], "cl": g["cl"], "sigma": g["sigma"],
                      "ucl": g["ucl"], "lcl": g["lcl"], "n": g["n"]},
            "rules": enabled, "autocorr1": sp.autocorr1([v for _, v in g["points"]]),
            "violations": {"count": len(vios), "summary": summ,
                           "density": sv["density"], "verdict": sv["verdict"],
                           "detail": det_rows},
            "prepare": {k2: v for k2, v in info.items() if k2 != "rawSeries"},
        }, fmt="json", out=args.out, title="spc_rules")
        return 0

    blocks = [(H_HEAD, head, f"判异结论（{device} / {param}）", notes),
              (H_SUM, sum_rows, "按准则聚合",
               None if sum_rows else ["未触发任何启用中的准则。"])]
    if args.detail:
        blocks.append((H_DET, det_rows,
                       f"逐段明细（{'前 ' + str(lim) + ' 段，' if lim else '全部，'}"
                       "按点数降序）",
                       None if det_rows else ["无违规段。"]))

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
