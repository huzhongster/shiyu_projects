#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 KPI 反查缺口：出不了这个数，到底卡在哪几项采集上。

这是整份"数据缺口"能力里最常用的一个脚本——因为它直接回答
「我现在想知道 X，还差什么」。

示例::

    python3 scripts/gap_for_kpi.py --kpi oee
    python3 scripts/gap_for_kpi.py --kpi oee --fmt json
    python3 scripts/gap_for_kpi.py --kpi all --fmt table      # 25 个 KPI 一览
    python3 scripts/gap_for_kpi.py --list                     # 有哪些 KPI 可查

``--kpi oee`` 的结论里有一条硬信息：``integer_output_allowed=false``——
表示**不允许**输出 OEE 整值，原因写在 ``reason`` 里。这一位由
``skills/_shared/cc_kpi.integer_allowed()`` 决定，脚本不参与判断。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
for _p in (_HERE.parents[1] / "_shared",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _gap as gap         # noqa: E402
import cc_cli as cli       # noqa: E402
import cc_kpi as kp        # noqa: E402
import cc_manifest as mf   # noqa: E402

HEADERS = ["序号", "清单项", "优先级", "状态", "接入方式", "单位", "缺什么"]


def _row(r) -> list:
    return [r["no"], r["name"], r["pri"], mf.status_zh(r["status"]),
            r["action"], r["unit"], r["reason"]]


def one(kpi_id: str, fmt: str, out: str) -> int:
    d = gap.gaps_for_kpi(kpi_id)
    k = d["kpi"]
    notes = [
        f"{k['label']}（{k['id']}）：{kp.status_zh(k['status'])}，数据来源 {k['source']}",
        "整值输出：" + ("允许" if k["integer_output_allowed"] else "禁止")
        + ("" if k["integer_output_allowed"] else f"——{k['integer_output_reason']}"),
    ]
    if d["satisfied"]:
        notes.append("已经有：" + "、".join(
            f"#{s['no']} {s['name']}" for s in d["satisfied"]))
    if d["requirements"]:
        notes.append(f"还缺 {len(d['requirements'])} 项，按优先级排（P0 先补）：")
    for cid, c in d["blocking_components"].items():
        notes.append(f"  · {c['label']}：{kp.status_zh(c['status'])}（{c['source']}）")
    for u in d["unlock"]:
        notes.append(f"  → {u}")

    if fmt == "json":
        cli.emit_object({"kpi": k, "requirements": d["requirements"],
                         "satisfied": d["satisfied"], "unlock": d["unlock"],
                         "components": d["blocking_components"],
                         "notes": notes}, fmt="json", out=out)
        return 0
    cli.emit([_row(r) for r in d["requirements"]], HEADERS, fmt=fmt, out=out,
             title=f"{k['label']} 的数据缺口", notes=notes)
    return 0


def all_kpi(fmt: str, out: str) -> int:
    headers = ["KPI", "名称", "就绪度", "来源", "负责技能", "整值", "首个缺口"]
    rows = []
    notes = []
    for kid in kp.all_ids():
        s = kp.status(kid, with_components=False)
        rows.append([
            kid, s["label"], kp.status_zh(s["status"]), s["source"], s["owner"],
            "允许" if s["integer_output_allowed"] else "禁止",
            (s["missing"] or ["—"])[0],
        ])
    cnt = {"ready": 0, "partial": 0, "blocked": 0}
    for kid in kp.all_ids():
        cnt[kp.status(kid, with_components=False)["status"]] += 1
    notes.append(f"共 {len(rows)} 个 KPI：就绪 {cnt['ready']} · "
                 f"部分就绪 {cnt['partial']} · 阻塞 {cnt['blocked']}")
    notes.append("来源 measured=实测；proxy=代理（结论封顶「部分就绪」）；none=没有数据")
    sw = kp.stale_warning()
    if sw:
        notes.append("⚠ " + sw)
    cli.emit(rows, headers, fmt=fmt, out=out, title="KPI 就绪度一览", notes=notes)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="按 KPI 反查还缺哪些采集项",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    cli.add_format_args(ap, default="table")
    ap.add_argument("--kpi", default="oee",
                    help="KPI 编号（默认 oee）；给 all 看全部")
    ap.add_argument("--list", action="store_true", help="列出所有可查的 KPI 并退出")
    args = ap.parse_args(argv)

    if args.list:
        for kid in kp.all_ids():
            d = kp.get(kid)
            print(f"{kid:<22} {d['label']:<16} {d['formula']}")
        return 0

    if str(args.kpi).lower() == "all":
        return all_kpi(args.fmt, args.out)
    if not kp.exists(args.kpi):
        cli.die(f"未注册的 KPI：{args.kpi}；可用：{', '.join(kp.all_ids())}")
    return one(args.kpi, args.fmt, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
