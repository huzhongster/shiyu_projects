#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单点位深度分析：逐方法明细 + 偏离样本清单 + 趋势漂移。

用法示例
--------
    python3 anomaly_detail.py --device SP-YZ-JQ0443 --param PW_T_CYC
    python3 anomaly_detail.py --device SP-YZ-JQ0443 --param AT_P_NACC_A1 \
        --methods mad,change_point,cusum --top 15 --fmt table

输出三段：
1. **点位档案**：单位（未确认会写 ``unit-unconfirmed``）、可用性、样本量；
2. **方法明细**：每种方法的门限、命中数、关键参数；
3. **偏离样本**：按偏离程度排序的原始样本（带 UTC+8 时间戳）+ 趋势漂移判定。

注意：只有一个点位的孤立偏离只能报「现象」，不能单独当根因。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE))

import cc_cli as cli            # noqa: E402
import cc_db as db              # noqa: E402
import cc_dict as cd            # noqa: E402
import cc_stats as st           # noqa: E402
from _anom import (             # noqa: E402
    ALL_METHODS, LEVEL_ANOMALY, LEVEL_OK, LEVEL_SKIP, LEVEL_WARN, MARK,
    analyze_values, default_methods, guard_reason, method_text,
    min_methods_hit, min_samples, pick_methods, st_text,
)

METHOD_HEADERS = ["方法", "语义", "命中", "命中率", "关键参数", "说明"]


def _archive_rows(point, res) -> list:
    u = cd.effective_unit(point)
    lim = cd.effective_limits(point)
    s = point.get("stats") or {}
    rows = [
        ["设备", f"{point.get('deviceId')} / {point.get('deviceName') or '—'}"],
        ["点位", f"{point.get('paramCode')} / {point.get('propertyName') or '—'}"],
        ["单位", f"{u.get('display')}"
                 + (f"（候选 {u.get('candidate')}，未确认，禁止当单位用）"
                    if not u.get("confirmed") and u.get("candidate") else "")],
        ["规格限", f"LSL={lim.get('lsl')} USL={lim.get('usl')}"
                   f"{'（未提供，能力指数不可算）' if lim.get('lsl') is None and lim.get('usl') is None else ''}"],
        ["采样特征", f"valueMode={point.get('valueMode')} "
                     f"dataType={point.get('dataType')} "
                     f"间隔P50={s.get('intervalP50Ms')}ms "
                     f"P95={s.get('intervalP95Ms')}ms"],
        ["字典记录", f"全天 {s.get('count')} 行 / 不同取值 {s.get('distinct')} "
                     f"/ 全天最小 {st.fmt(s.get('min'))} 最大 {st.fmt(s.get('max'))}"],
        ["本次样本", f"{res.get('n')} 个"],
    ]
    g = guard_reason(point)
    if g is not None:
        rows.append(["前置守卫", f"SKIP（{g.get('code')}）：{g.get('reason')}"])
    else:
        rows.append(["前置守卫", "通过（点位可进波动类分析）"])
    shape = res.get("shape")
    if shape:
        rows.append(["分布形状", f"{shape.get('kind')}（取值 {shape.get('distinct')} "
                                 f"个，前 3 档占 {shape.get('top3Ratio') or 0:.0%}）；"
                                 f"{shape.get('hint')}"])
    return rows


def _method_rows(res) -> list:
    out = []
    for m in res.get("methods") or []:
        deg = bool(m.get("degraded"))
        mark = "⚠️" if deg else MARK.get(m.get("level"), "")
        label = f"{mark} {m['method']}"
        if deg or m.get("structural"):
            label += "（不投票）"
        out.append([
            label,
            "阶跃/漂移" if m.get("structural") else "离群点",
            m.get("count"),
            cli.fmt_pct(m.get("ratio")) if m.get("ratio") is not None else "—",
            cli.truncate(m.get("degradedReason") or m.get("detail") or "—", 46),
            cli.truncate(method_text(m["method"]), 22),
        ])
    return out


def _sample_rows(values, ts, res, top: int) -> list:
    """把各方法命中的下标合并，按 |稳健 z| 降序取前 top 个。"""
    med = res.get("summary", {}).get("median")
    mad = res.get("summary", {}).get("mad")
    hits = set()
    for m in res.get("methods") or []:
        if m.get("structural"):
            continue
        hits.update(int(i) for i in (m.get("indices") or []))
    structural = set()
    for m in res.get("methods") or []:
        if m.get("structural"):
            structural.update(int(i) for i in (m.get("indices") or []))

    def score(i):
        v = values[i]
        if med and mad:
            return abs((v - med) / (mad / 0.6745)) if mad else 0.0
        return abs(v - (st.mean(values) or 0.0))

    rows = []
    for i in sorted(hits, key=score, reverse=True)[:top]:
        by = [m["method"] for m in res.get("methods") or []
              if i in (m.get("indices") or [])]
        rows.append([st_text(ts[i]), cli.fmt_num(values[i]),
                     f"{score(i):.0f}σ", "，".join(by), "离群"])
    for i in sorted(structural)[:max(1, top // 3)]:
        rows.append([st_text(ts[i]), cli.fmt_num(values[i]),
                     "—", "change_point / cusum", "阶跃位置"])
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="单点位多方法异常深度分析（只读）")
    cli.add_window_args(ap)
    ap.add_argument("--device", required=True, metavar="ID", help="设备号")
    ap.add_argument("--param", required=True, metavar="CODE", help="点位参数码")
    ap.add_argument("--methods", metavar="LIST",
                    help=f"逗号分隔或 all；默认 {','.join(default_methods())}；"
                         f"可选 {','.join(ALL_METHODS)}")
    ap.add_argument("--min-hit", type=int, metavar="N",
                    help=f"判定异常所需命中的方法数，默认 {min_methods_hit()}")
    ap.add_argument("--top", type=int, default=10, metavar="N",
                    help="最多列出多少个偏离样本，默认 10")
    ap.add_argument("--no-drift", action="store_true", help="不输出趋势漂移段")
    ap.add_argument("--full-json", action="store_true",
                    help="输出完整结构，忽略 --fmt")
    cli.add_format_args(ap, default="md")
    args = ap.parse_args(argv)

    try:
        methods = pick_methods(args.methods)
    except ValueError as exc:
        cli.die(str(exc), 2)

    device, param = db.check_device(args.device), db.check_param(args.param)
    point = cd.get_point(device, param)
    if not point:
        cli.die(f"字典里没有 {device}/{param}，先用 cc-point-catalog 查点位", 2)

    try:
        s, e = db.resolve_range(None, args.start, args.stop)
        ts_vals = db.fetch_one(device, param, s, e)
    except Exception as exc:
        cli.die(f"取数失败：{type(exc).__name__}: {exc}", 3)

    ts = [t for t, _ in ts_vals]
    vs = [v for _, v in ts_vals]

    g = guard_reason(point)
    res = analyze_values(vs, ts, methods=methods, min_hit=args.min_hit,
                         point=point) if not g else {
        "n": len(vs), "level": LEVEL_SKIP, "methods": [], "hitMethods": [],
        "hitMethodCount": 0, "anomalySamples": 0, "hitRatio": None,
        "reason": g.get("code"), "hint": g.get("reason") or "", "summary": {},
    }

    drift = {}
    if not args.no_drift and len(vs) >= min_samples():
        drift = st.drift(ts, vs)

    if args.full_json:
        cli.emit_object({
            "window": {"start": s, "stop": e},
            "deviceId": device, "paramCode": param,
            "paramName": point.get("propertyName"),
            "unit": cd.effective_unit(point),
            "limits": cd.effective_limits(point),
            "methods": methods, "result": res, "drift": drift,
            "samples": [{"time": st_text(t), "value": v} for t, v in ts_vals[:5]],
        })
        return 0

    if res["level"] == "SKIP":
        verdict = f"判定：⏭️ SKIP（未进入检测，原因 {res.get('reason') or '—'}）"
    else:
        verdict = (
            f"判定：{MARK.get(res['level'], '')} {res['level']}"
            f"（参与投票 {res.get('hitMethodCount') or 0} 种方法，需 "
            f"{args.min_hit or min_methods_hit()} 种）"
        )
    notes = [
        f"窗口：{s} → {e}（UTC+8 展示）",
        verdict,
        f"结论：{res.get('hint') or '—'}",
    ]
    if res.get("domainHint"):
        notes.append(f"领域提醒：{res['domainHint']}")

    print()
    cli.emit(_archive_rows(point, res), ["项", "值"], fmt=args.fmt,
             title=f"点位档案 {device}/{param}")

    if res.get("methods"):
        print()
        cli.emit(_method_rows(res), METHOD_HEADERS, fmt=args.fmt,
                 title="方法明细")

        if res.get("anomalySamples"):
            srows = _sample_rows(vs, ts, res, max(1, args.top))
            print()
            cli.emit(srows, ["时间(UTC+8)", "数值", "偏离倍数", "命中方法", "类型"],
                     fmt=args.fmt, title="偏离样本（按偏离程度降序）")

        if res.get("summary"):
            sm = res["summary"]
            print()
            cli.emit([
                ["样本量", sm.get("n")],
                ["最小 / 最大", f"{st.fmt(sm.get('min'))} / {st.fmt(sm.get('max'))}"],
                ["均值 / 标准差", f"{st.fmt(sm.get('mean'))} / {st.fmt(sm.get('std'))}"],
                ["中位数 / MAD", f"{st.fmt(sm.get('median'))} / {st.fmt(sm.get('mad'))}"],
                ["P05 / P95", f"{st.fmt(sm.get('p05'))} / {st.fmt(sm.get('p95'))}"],
                ["变异系数 CV", cli.fmt_pct(sm.get("cv"), 2)],
                ["不同取值数", sm.get("distinct")],
            ], ["统计量", "值"], fmt=args.fmt, title="描述统计")

    if drift:
        print()
        cli.emit([
            ["线性斜率", f"{st.fmt(drift.get('slope'), 6)} /ms"],
            ["总变化量", st.fmt(drift.get("total_change"))],
            ["相对变化", cli.fmt_pct(drift.get("pct_change"))],
            ["拟合 R²", st.fmt(drift.get("r2"))],
            ["漂移强度", f"{st.fmt(drift.get('drift_sigma'), 2)} σ"],
            ["判定", "❌ 显著漂移" if drift.get("drifted")
                     else "✅ 未见显著漂移"],
        ], ["项", "值"], fmt=args.fmt, title="趋势漂移")

    sys.stderr.write("\n" + "\n".join(notes) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
