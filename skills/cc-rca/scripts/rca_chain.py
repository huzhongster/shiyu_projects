#!/usr/bin/env python3
"""物理链一览：L1 能源 → L2 压射运动 → L3 充型 → L4 增压/凝固 → L5 产出。

纯离线（只读 ``dict/`` 数据字典，不连 InfluxDB），给分析 Agent 建立
「这个厂有哪些设备、压铸机的参数怎么串起来」的全局认知，再用
``rca_diagnose.py`` 针对具体症状打分。

用法
----
    python3 rca_chain.py                 # 节点表（默认）
    python3 rca_chain.py --edges         # 因果边表（含实测相关系数）
    python3 rca_chain.py --topology      # 产线拓扑
    python3 rca_chain.py --point PW_V_CF # 单点位的上下游
    python3 rca_chain.py --fmt json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE))

import cc_cli as cli        # noqa: E402
import _rca as R            # noqa: E402

NODE_HEADERS = ["层级", "环节", "参数", "名称", "角色", "在库", "取值模式", "记录数", "为什么在这一层"]
EDGE_HEADERS = ["上游", "下游", "方向", "权重", "实测 r", "实测符号一致", "性质", "机理"]
TOPO_HEADERS = ["产线", "设备 ID", "设备名", "作用"]


def _node_rows():
    rows = []
    for c in R.chain_rows():
        rows.append([
            c["layer"], c["layerName"], c["param"], c["name"], c["role"],
            "是" if c["rows"] else "否",
            c["valueMode"] or "—",
            cli.fmt_num(c["rows"], 0) if c["rows"] is not None else "—",
            c["why"],
        ])
    return rows


def _edge_rows():
    rows = []
    for e in R.EDGES:
        src = R.describe_point(e["src"])
        dst = R.describe_point(e["dst"])
        r = e.get("rMeasured")
        sign = e["sign"]
        if r is None:
            agree = "未测"
        elif sign == "?":
            agree = "—"
        else:
            agree = "是" if ((sign == "+") == (r > 0)) else "否"
        nature = "同层共变（非因果）" if e.get("coOutcome") else "因果候选"
        rows.append([
            f"{e['src']} {src.get('name') or ''}".strip(),
            f"{e['dst']} {dst.get('name') or ''}".strip(),
            {"+": "正相关", "-": "负相关", "?": "方向未定"}[sign],
            cli.fmt_num(e["weight"], 2),
            cli.fmt_num(r, 3) if r is not None else "—",
            agree, nature, e["why"],
        ])
    return rows


def _topo_rows():
    return [[t["line"], t["device"], t["name"], t["role"]] for t in R.TOPOLOGY]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="压铸工艺物理链一览（节点 / 因果边 / 产线拓扑 / 单点位上下游）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__.split("用法")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--edges", action="store_true", help="输出因果边表")
    g.add_argument("--topology", action="store_true", help="输出产线拓扑")
    g.add_argument("--point", metavar="PARAM", help="输出单个点位的上游/下游/同层共变")
    g.add_argument("--all", action="store_true", help="节点 + 因果边 + 拓扑 一次输出")
    cli.add_format_args(ap, default="md", extra=("table",))
    args = ap.parse_args(argv)

    notes = [
        "层级含义：L1 能源/储能 → L2 压射运动 → L3 充型 → L4 增压/凝固 → L5 产出。"
        "偏离通常沿层级向下游传播，因此「最早偏离且在上游」的参数优先做候选原因。",
        "「实测 r」是在 2026-08-01 单日数据上，用逐模最近邻对齐（容差 2 s）算出的 "
        "Pearson 相关系数；单日样本，仅作方向校验，不可当长期系数引用。",
        "「方向未定（?）」表示机理上成立但实测相关性弱（< 0.5），"
        "这类边只参与链路完整性判断，不参与符号一致性加分。",
    ]

    if args.point:
        p = args.point.upper()
        node = R.describe_point(p)
        if not node.get("inChain"):
            cli.die(f"`{p}` 不在物理链内。可选：{', '.join(c['param'] for c in R.CHAIN)}")
        up = R.upstream_of(p)
        down = R.downstream_of(p)
        co = R.co_outcomes_of(p)
        chunks = [
            ("点位档案",
             [["字段", "值"], [
                 ["参数", p],
                 ["名称", node.get("name") or "—"],
                 ["层级", f"{node.get('layer')} {node.get('layerName') or ''}".strip()],
                 ["角色", node.get("role") or "—"],
                 ["设备", node.get("deviceId") or "—"],
                 ["记录数", cli.fmt_num(node.get("rows"), 0)
                  if node.get("rows") is not None else "—"],
                 ["取值模式", node.get("valueMode") or "—"],
             ]]),
            ("上游候选（做根因分析时从这里挑）",
             [["参数", "名称", "层级", "方向", "权重", "实测 r", "机理"],
              [[u["param"], u.get("name") or "—", u.get("layer") or "—",
                {"+": "正相关", "-": "负相关", "?": "方向未定"}[u["sign"]],
                cli.fmt_num(u["weight"], 2),
                cli.fmt_num(u.get("rMeasured"), 3) if u.get("rMeasured") is not None else "—",
                u["why"]] for u in up] or [["—"] * 7]]),
            ("下游影响（该参数偏离后会波及谁）",
             [["参数", "名称", "层级", "方向", "权重", "机理"],
              [[d["param"], d.get("name") or "—", d.get("layer") or "—",
                {"+": "正相关", "-": "负相关", "?": "方向未定"}[d["sign"]],
                cli.fmt_num(d["weight"], 2), d["why"]] for d in down] or [["—"] * 6]]),
        ]
        if co:
            chunks.append(("同层共变（同步变化，不是原因）",
                           [["参数", "名称", "层级", "实测 r", "说明"],
                            [[c["param"], c.get("name") or "—", c.get("layer") or "—",
                              cli.fmt_num(c.get("rMeasured"), 3),
                              c["why"]] for c in co]]))
        report = "\n\n".join(
            cli.render(rows, headers, fmt=args.fmt, title=title)
            for title, (headers, rows) in chunks)
        report += "\n\n" + "\n".join(f"> {n}" for n in notes)
        print(report)
        if args.out:
            Path(args.out).write_text(report + "\n", encoding="utf-8")
        return 0

    if args.all:
        print(cli.render(_node_rows(), NODE_HEADERS, fmt=args.fmt,
                         title="工艺链节点"))
        print()
        print(cli.render(_edge_rows(), EDGE_HEADERS, fmt=args.fmt,
                         title="因果边"))
        print()
        print(cli.render(_topo_rows(), TOPO_HEADERS, fmt=args.fmt,
                         title="产线拓扑"))
        print("\n" + "\n".join(f"> {n}" for n in notes))
        return 0

    if args.edges:
        cli.emit(_edge_rows(), EDGE_HEADERS, fmt=args.fmt, out=args.out,
                 title="工艺因果边（含实测相关系数）", notes=notes)
        return 0

    if args.topology:
        cli.emit(_topo_rows(), TOPO_HEADERS, fmt=args.fmt, out=args.out,
                 title="产线拓扑")
        return 0

    cli.emit(_node_rows(), NODE_HEADERS, fmt=args.fmt, out=args.out,
             title="工艺链节点（L1→L5）", notes=notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
