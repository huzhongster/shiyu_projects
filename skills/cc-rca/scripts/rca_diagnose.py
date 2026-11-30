#!/usr/bin/env python3
"""压铸工艺参数根因分析：给定一个「症状参数」，沿物理链找上游可疑原因。

用法
----
    # 症状：内浇口速度异常
    python3 rca_diagnose.py --device SP-YZ-JQ0443 --param PW_V_MA_I

    # 只给参数，设备自动识别（链上点位唯一）
    python3 rca_diagnose.py --param PW_L_B --fmt table

    # 机器可读
    python3 rca_diagnose.py --param PW_T_SUM --full-json

判定链
------
1. 症状必须在物理链上，且自身数据可分析（否则直接退出，不硬凑结论）；
2. 候选原因只取链上该点位的**上游**（不允许"两两全连"的伪相关挖掘）；
3. 逐模最近邻对齐后计算同时相关与滞后相关（lag 单位为「模」）；
4. 六因子加权（权重归一）→ 可信度分数与等级 A/B/C/D；
5. 强耦合簇检测：候选与症状若同处 |r| ≥ 0.9 的簇，判为**共同上游混杂**并降级。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE))

import cc_cli as cli        # noqa: E402
import cc_db as db          # noqa: E402
import cc_dict as cd        # noqa: E402
import _rca as R            # noqa: E402

HEADERS = ["#", "候选原因", "环节", "层级", "r", "最佳滞后", "方向", "旁证",
           "链路", "可信度", "等级"]
GRADE_MARK = {"A": "🟢", "B": "🟡", "C": "🟠", "D": "🔴"}


def _dir_text(sign: str, r, best_lag) -> str:
    if r is None:
        return "—"
    same = (sign == "+" and r > 0) or (sign == "-" and r < 0)
    if sign == "?":
        base = "方向未定"
    elif same:
        base = "符合机理"
    else:
        base = "与机理相反"
    if best_lag:
        base += f"，滞后 {best_lag} 模"
    return base


def _pick_device(param: str, device: str | None) -> str:
    if device:
        return device
    d = R.describe_point(param)
    if not d.get("deviceId"):
        cli.die(f"点位 `{param}` 不在物理链上，或字典里找不到对应设备。"
                f"可用链上点位：{', '.join(c['param'] for c in R.CHAIN)}", 3)
    return d["deviceId"]


def _cluster_members(clusters, key) -> list:
    """``key`` 所在强耦合簇的全部成员（不在任何簇里返回空列表）。"""
    for comp in clusters:
        if key in comp:
            return sorted(str(k[1]) for k in comp)
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="压铸工艺参数根因分析：沿 L1→L5 物理链给上游可疑原因打分",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("判定链")[0])
    ap.add_argument("--device", help="设备 ID（缺省时按参数在字典中定位）")
    ap.add_argument("--param", required=True, help="症状参数 paramCode")
    ap.add_argument("--tol-s", type=float, default=R.DEFAULT_TOL_S,
                    help="逐模对齐容差（秒，默认 2）")
    ap.add_argument("--max-lag", type=int, default=None,
                    help="最大滞后（模，默认取 conf/cc_thresholds.json）")
    ap.add_argument("--min-r", type=float, default=None,
                    help="视作有效耦合的最小相关系数（默认取配置）")
    ap.add_argument("--top", type=int, default=0, help="只显示前 N 个候选")
    ap.add_argument("--full-json", action="store_true", help="输出完整 JSON")
    ap.add_argument("--no-trim-freeze", action="store_true",
                    help="不裁掉冻结前缀（默认会裁；仅在复现旧结论时使用）")
    ap.add_argument("--strict", action="store_true",
                    help="最高可信度低于 C 时以非零码退出（供自动化门禁用）")
    cli.add_window_args(ap)
    cli.add_format_args(ap, default="md", extra=("table",))
    args = ap.parse_args(argv)

    symptom = db.check_param(args.param)
    node = next((c for c in R.CHAIN if c["param"] == symptom), None)
    if not node:
        cli.die(f"`{symptom}` 不在 L1—L5 物理链上，本技能只对链上点位做根因分析。\n"
                f"可用链上点位：{', '.join(c['param'] for c in R.CHAIN)}", 3)
    dev = db.check_device(_pick_device(symptom, args.device))

    min_r = args.min_r if args.min_r is not None else R.min_abs_corr()
    ml = args.max_lag if args.max_lag is not None else R.max_lag()

    try:
        start, stop = db.resolve_range(start=args.start, stop=args.stop)
        chain_pars = [c["param"] for c in R.CHAIN]
        series, freeze_info = R.load_window(
            [(dev, p) for p in chain_pars], start, stop,
            trim_freeze=not args.no_trim_freeze)
    except Exception as e:                                # noqa: BLE001
        cli.die(f"取数失败：{e}", 3)

    sy = series.get((dev, symptom)) or []
    if not sy:
        cli.die(f"症状点位 {dev}/{symptom} 在窗口内没有数据，无法做根因分析。", 3)

    gd = cd.guard(cd.get_point(dev, symptom) or {})
    if gd.get("skip"):
        cli.die(f"症状点位 {symptom} 不满足统计前提（{gd.get('code')}）："
                f"{gd.get('reason')}\n提示：{gd.get('hint')}", 3)

    cands = R.upstream_of(symptom)
    if not cands:
        cli.die(f"物理链上 `{symptom}` 没有上游候选（该点位属于 L1 能源层），"
                f"无法做上游根因分析。可用：{', '.join(c['param'] for c in R.CHAIN[2:])}", 3)

    # ---- 相关性矩阵与强耦合簇 ----
    present = {k: v for k, v in series.items() if len(v) >= 200}
    rho = R.corr_matrix(present, tol_s=args.tol_s)
    clusters = R.find_clusters(rho, threshold=0.90, min_size=3)
    cluster_of = {}
    for i, comp in enumerate(clusters):
        for k in comp:
            cluster_of[k] = i

    # ---- 逐候选评分 ----
    stats = {}
    for c in cands:
        cs = series.get((dev, c["param"])) or []
        stats[c["param"]] = R.pair_stats(cs, sy, tol_s=args.tol_s,
                                         max_lag_shots=ml) if cs else {"ok": False, "n": 0,
                                                                       "reason": "无数据"}
    absrs = sorted((abs(s["bestR"]) for s in stats.values()
                    if s.get("bestR") is not None), reverse=True)

    hypotheses = []
    for c in cands:
        p = c["param"]
        s = stats[p]
        r = s.get("bestR")
        chain_path = R.path_links(p, symptom) or []
        total_links = max(1, len(chain_path))
        supported = 0
        for e in chain_path:
            key_s, key_d = (dev, e["src"]), (dev, e["dst"])
            ra = rho.get(key_s, {}).get(key_d)
            if ra is None:
                # 短窗口下某个点位可能因样本不足被排除出相关矩阵，此处就地补算，
                # 否则「链路覆盖」会被静默判成 0，凭空压低分数。
                a, b = series.get(key_s) or [], series.get(key_d) or []
                ps = R.pair_stats(a, b, tol_s=args.tol_s) if a and b else {}
                ra = ps.get("bestR")
            if ra is not None and abs(ra) >= min_r:
                supported += 1
        if s.get("ok") and r is not None and abs(r) >= min_r and not chain_path:
            supported = total_links = 1

        layer_ok = (R.LAYER_INDEX.get(c.get("layer") or "", 9)
                    <= R.LAYER_INDEX.get(node["layer"], 9)) and p != symptom
        signals = sum([
            bool(s.get("ok") and r is not None and abs(r) >= min_r),
            bool(s.get("lagShots") is not None and s["lagShots"] <= 2),
            bool(c["sign"] != "?" and r is not None and abs(r) >= min_r
                 and ((c["sign"] == "+" and r > 0) or (c["sign"] == "-" and r < 0))),
            supported > 0,
        ])

        mine = abs(r) if r is not None else 0.0
        others = [x for x in absrs if x < mine - 1e-9]
        excl = (1.0 - others[0] / mine) if (mine > 0 and others) else (
            0.5 if mine > 0 else 0.0)

        shared = (cluster_of.get((dev, p)) is not None
                  and cluster_of.get((dev, p)) == cluster_of.get((dev, symptom)))

        sc = R.score_hypothesis(
            n=s.get("n") or 0, n_signals=signals, best_r=r,
            lag_s=s.get("lagSec"), sign_expected=c["sign"], layer_ok=layer_ok,
            supported_links=supported, total_links=total_links,
            excl_ratio=excl, historical=None, shared_cluster=shared)

        hypotheses.append({
            "param": p, "name": c.get("name"), "layer": c.get("layer"),
            "layerName": c.get("layerName"), "signExpected": c["sign"],
            "why": c["why"], "pair": s, "signals": signals,
            "path": [f"{e['src']}→{e['dst']}" for e in chain_path],
            "linksSupported": supported, "linksTotal": total_links,
            "sharedCluster": shared,
            "candCluster": _cluster_members(clusters, (dev, p)),
            "symptomCluster": _cluster_members(clusters, (dev, symptom)),
            **sc,
        })

    hypotheses.sort(key=lambda h: (-h["score"], h["param"]))
    shown = hypotheses[:args.top] if args.top else hypotheses

    if args.full_json:
        cli.emit_object({
            "window": {"start": start, "stop": stop},
            "deviceId": dev, "symptom": {
                "param": symptom, "name": node["name"], "layer": node["layer"],
                "layerName": node["layerName"], "rows": len(sy)},
            "params": {"tolSec": args.tol_s, "maxLagShots": ml, "minAbsCorr": min_r,
                       "weights": R.weights(), "weightSum": R.WEIGHT_SUM,
                       "grades": R.grades()},
            "hypotheses": hypotheses,
            "clusters": [[str(x[1]) for x in c] for c in clusters],
            "scope": R.scope_note(),
            "freeze": freeze_info,
        }, fmt="json", out=args.out)
        return 0

    rows = []
    for i, h in enumerate(shown, 1):
        pr = h["pair"]
        rows.append([
            i, f"{h['param']} {h['name'] or ''}".strip(), h["layerName"], h["layer"],
            cli.fmt_num(pr.get("bestR"), 3),
            "—" if pr.get("lagShots") is None else f"{pr['lagShots']} 模",
            _dir_text(h["signExpected"], pr.get("bestR"), pr.get("lagShots")),
            f"{h['signals']}/4",
            f"{h['linksSupported']}/{h['linksTotal']}",
            cli.fmt_num(h["score"], 3),
            f"{GRADE_MARK.get(h['grade'], '')} {h['grade']}",
        ])

    notes = [
        f"症状：{dev} / {symptom} {node['name']}（{node['layer']} {node['layerName']}，"
        f"{len(sy)} 条原始记录）",
        f"窗口：{start} → {stop}（UTC+8 展示）",
        f"对齐：逐模最近邻（容差 {args.tol_s} s），滞后单位=模，最大滞后 {ml} 模",
        f"判定门限：|r| ≥ {min_r} 计为有效耦合；等级 A≥{R.grades()['A']} "
        f"B≥{R.grades()['B']} C≥{R.grades()['C']}",
    ]
    fn = R.freeze_note(freeze_info)
    if fn:
        notes.append("数据准备：" + fn)
    if clusters:
        for i, comp in enumerate(clusters):
            names = ", ".join(str(x[1]) for x in comp)
            notes.append(f"强耦合簇 #{i + 1}（|r| ≥ 0.90）：{names} → 簇内互为混杂，"
                         f"不可互相当根因")
    best = hypotheses[0] if hypotheses else None
    if best:
        notes.append(f"最高可信度：{best['param']} {best['name']} "
                     f"{GRADE_MARK.get(best['grade'], '')} {best['grade']} "
                     f"（{best['score']:.3f}）")
        if best.get("capped"):
            notes.append(f"等级调整：{best['capped']}")
    if all(h["grade"] == "D" for h in hypotheses):
        notes.append("⚠️ 所有候选都是 D 级：数据里没有找到可支撑的因果证据。"
                     "这不是「没有根因」，而是「现有数据不足以判断根因」——"
                     "需要更多天数据或更多传感器。")
    co = R.co_outcomes_of(symptom)
    if co:
        notes.append("同层共变（不是候选原因，仅供参考）：" + "；".join(
            f"{c['param']} {c.get('name') or ''}（实测 r={c.get('rMeasured')}，{c['why']}）"
            for c in co))
    notes.append(f"范围：{R.scope_note()}")

    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title=f"根因候选排序（症状 {symptom} {node['name']}）", notes=notes)

    if args.strict and (not hypotheses or hypotheses[0]["score"] < R.grades()["C"]):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
