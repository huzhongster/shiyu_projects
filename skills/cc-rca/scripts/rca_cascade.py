#!/usr/bin/env python3
"""跨参数级联事件检测：把「同一时段多个工艺参数一起偏离」聚成事件簇。

为什么需要它
------------
2026-08-01 裁掉采集冻结前缀之后，6 条压铸机异常点位聚成 4 个事件簇，
其中 ``11:04:43`` 那一簇是 3 个点位**同秒**偏离（``PW_V_CF`` /
``PW_P_IMMAX`` / ``PW_P_IMR0``，L2 与 L4）。这不是 3 个独立问题，
而是**同一次事件在 3 个参数上的投影**。逐点位看会得到 3 份报告，
聚成事件后才能回答"这一刻产线上到底发生了什么"。

（裁前缀之前的「5 条都是 09:42:01」是采集链路解冻那一跳造成的假事件簇，
已随 ``cc_prep.trim()`` 消失；真要复现请加 ``--no-trim-freeze``。）

用法
----
    python3 rca_cascade.py                      # 压铸机（默认）
    python3 rca_cascade.py --device SP-YZ-JQ0648
    python3 rca_cascade.py --window-sec 300 --fmt table
    python3 rca_cascade.py --full-json
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE))

import cc_cli as cli        # noqa: E402
import cc_db as db          # noqa: E402
import _rca as R            # noqa: E402

HEADERS = ["事件", "起始时间(UTC+8)", "跨度", "点位数", "层级覆盖", "最上游点位",
           "同簇点位"]
TS_FMT = "%Y-%m-%d %H:%M:%S"


def _to_ms(text: str | None):
    """把 ``firstAnomalyTime`` 文本转成毫秒时间戳（库内时间已按 UTC+8 展示）。"""
    if not text:
        return None
    for fmt in (TS_FMT, "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return int(datetime.strptime(text, fmt).timestamp() * 1000)
        except ValueError:
            continue
    return None


def _group(items, window_ms: int):
    """单链接聚类：相邻起始时间差 ≤ window 的归为同一事件。"""
    items = sorted(items, key=lambda x: x["ms"])
    groups = []
    for it in items:
        if groups and it["ms"] - groups[-1][-1]["ms"] <= window_ms:
            groups[-1].append(it)
        else:
            groups.append([it])
    return groups


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="把同一时段多参数同时偏离聚成事件簇，并按 L1→L5 排出上游嫌疑",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("用法")[0])
    ap.add_argument("--device", default="SP-YZ-JQ0443",
                    help="设备 ID（默认 SP-YZ-JQ0443 压铸机）")
    ap.add_argument("--window-sec", type=int, default=None,
                    help="同簇时间窗（秒，默认取 conf/cc_thresholds.json 的 cascade_window_sec）")
    ap.add_argument("--methods", help="传给检测引擎的方法子集（all / 逗号分隔）")
    ap.add_argument("--min-hit", type=int, default=None, help="投票命中阈值")
    ap.add_argument("--include-warn", action="store_true",
                    help="把 WARN（弱信号/结构阶跃）也算进事件簇")
    ap.add_argument("--full-json", action="store_true", help="输出完整 JSON")
    cli.add_window_args(ap)
    cli.add_format_args(ap, default="md", extra=("table",))
    args = ap.parse_args(argv)

    dev = db.check_device(args.device)
    win = args.window_sec if args.window_sec is not None else R.cascade_window_sec()

    import _anom as anom                # 延迟导入：只有需要时才拉起检测引擎
    try:
        scan = anom.scan(devices=[dev], start=args.start, stop=args.stop,
                         methods=args.methods, min_hit=args.min_hit)
    except Exception as e:                                # noqa: BLE001
        cli.die(f"检测引擎执行失败：{e}", 3)

    want = {"ANOMALY"} | ({"WARN"} if args.include_warn else set())
    flagged = []
    for r in scan["results"]:
        if r["level"] not in want:
            continue
        node = next((c for c in R.CHAIN if c["param"] == r["paramCode"]), None)
        ms = _to_ms(r.get("firstAnomalyTime"))
        flagged.append({
            "param": r["paramCode"], "name": r.get("paramName") or "",
            "level": r["level"], "reason": r.get("reason"),
            "layer": (node or {}).get("layer"),
            "layerName": (node or {}).get("layerName"),
            "inChain": node is not None,
            "time": r.get("firstAnomalyTime"), "ms": ms,
            "hitMethods": r.get("hitMethods"), "hitCount": r.get("hitCount"),
            "hitRatio": r.get("hitRatio"), "hint": r.get("hint"),
            "structural": r.get("structural"),
        })

    timed = [f for f in flagged if f["ms"] is not None]
    notime = [f for f in flagged if f["ms"] is None]
    groups = _group(timed, win * 1000) if timed else []

    clusters = []
    for i, g in enumerate(groups, 1):
        layers = sorted({x["layer"] for x in g if x["layer"]},
                        key=lambda k: R.LAYER_INDEX.get(k, 9))
        head = next((x for x in sorted(g, key=lambda x: (R.LAYER_INDEX.get(x["layer"] or "", 9),
                                                         x["ms"]))), None)
        span = (max(x["ms"] for x in g) - min(x["ms"] for x in g)) / 1000.0
        clusters.append({
            "id": i, "startMs": min(x["ms"] for x in g),
            "start": min(x["time"] for x in g),
            "end": max(x["time"] for x in g),
            "spanSec": round(span, 1), "size": len(g),
            "layers": layers, "head": head["param"] if head else None,
            "headName": head["name"] if head else None,
            "members": [x["param"] for x in g],
            "crossLayer": len(layers) >= 2,
            "detail": [{k: x[k] for k in ("param", "name", "layer", "level",
                                          "time", "hitMethods", "hitCount",
                                          "hitRatio", "hint")} for x in g],
        })

    if args.full_json:
        cli.emit_object({
            "window": scan["window"], "deviceId": dev,
            "clusterWindowSec": win, "stats": scan["stats"],
            "clusters": clusters,
            "flaggedWithoutTime": notime,
            "scope": R.scope_note(),
        }, fmt="json", out=args.out)
        return 0

    rows = []
    for c in clusters:
        rows.append([
            f"E{c['id']}", c["start"], f"{c['spanSec']:.0f} s", c["size"],
            "+".join(c["layers"]) or "—",
            f"{c['head']} {c['headName'] or ''}".strip() or "—",
            "、".join(c["members"]),
        ])
    for f in notime:
        rows.append(["E?", "—", "—", 1, f["layer"] or "—",
                     f"{f['param']} {f['name']}".strip(), f["param"]])

    notes = [
        f"设备：{dev}；窗口：{scan['window']['start']} → {scan['window']['stop']}（UTC+8 展示）",
        f"检测统计：series {scan['stats']['series']} / 已分析 {scan['stats']['analyzed']} / "
        f"ANOMALY {scan['stats']['anomaly']} / WARN {scan['stats']['warn']} / "
        f"SKIP {scan['stats']['skipped']}",
        f"聚类窗口：{win} s（相邻首个偏离时间差 ≤ {win} s 视为同一事件）",
    ]
    freeze_note = R.freeze_note(scan.get("freeze") or {})
    if freeze_note:
        notes.append("数据准备：" + freeze_note)
    if clusters:
        multi = [c for c in clusters if c["crossLayer"]]
        if multi:
            notes.append("跨层事件：" + "；".join(
                f"E{c['id']} 起于 {c['head']} {c['headName'] or ''}（{c['layers'][0]}），"
                f"覆盖 {'+'.join(c['layers'])} 共 {c['size']} 个点位" for c in multi))
        notes.append("⚠️ 同一簇只说明「同时偏离」，**不等于**已验证因果："
                     "簇内强耦合也可能是被同一个潜在量（如压射能量设置）共同驱动。"
                     "请用 rca_diagnose.py --param <簇内下游点位> 做上游打分验证。")
    else:
        notes.append("没有发现同时偏离的参数——各点位的偏离在时间上彼此独立。")
    if notime:
        notes.append(f"⚠️ {len(notime)} 个点位缺少可解析的首个偏离时间（结构阶跃无具体时刻），"
                     f"单列在表尾。")
    notes.append(f"范围：{R.scope_note()}")

    cli.emit(rows, HEADERS, fmt=args.fmt, out=args.out,
             title="跨参数级联事件簇", notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
