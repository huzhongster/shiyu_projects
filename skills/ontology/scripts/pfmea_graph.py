# -*- coding: utf-8 -*-
"""PFMEA 因果知识查询/溯源工具（根因分析与因果溯源业务）。

数据源: data/pfmea_knowledge.json（由 parse_pfmea.py 从 Rev_A_Updated_20170111.xls 生成）

用法:
  python pfmea_graph.py --backward "熔深"          # 反向溯源: 现象/失效模式 → 候选原因(按 S×O 排序)
  python pfmea_graph.py --forward "焊接参数"       # 正向预测: 原因 → 下游失效模式 + 后果
  python pfmea_graph.py --step OP130               # 指定过程步骤的失效模式清单
  python pfmea_graph.py --top 10                   # RPN 最高 N 条因果规则
  python pfmea_graph.py --layer 参数层             # 按根因分层过滤规则
  python pfmea_graph.py --stats                    # 知识库统计
  通用: --json 输出 JSON（供 SubAgent 消费） / --variants 2nd_40IB 按变体过滤

输出: 因果链 cause → failureMode → effect，附 S/O/D/RPN 与特殊特性等级。
"""

import argparse
import json
import sys
from pathlib import Path

_DATA = Path(__file__).resolve().parent.parent / "data" / "pfmea_knowledge.json"

LAYER_ZH = {"hardware": "硬件层", "parameter": "参数层", "condition": "工况层", "operation": "运维层"}
LAYER_EN = {v: k for k, v in LAYER_ZH.items()}


def load():
    with open(_DATA, encoding="utf-8") as f:
        return json.load(f)


def match_score(text: str, kw: str) -> int:
    """关键词匹配打分：子串命中 2 分，分词命中 1 分。"""
    t, k = text.lower(), kw.lower()
    score = 0
    if k in t:
        score += 2
    for part in k.replace("/", " ").split():
        if len(part) >= 2 and part in t:
            score += 1
    return score


def backward(kb, kw: str, variants=None, limit=15):
    """反向溯源：给定现象/失效模式关键词 → 候选原因（按 S×O 先验概率排序）。

    关键词命中优先级：缺陷码（ERR01/ERR02/ERR03 精确匹配 FM.mappedDefect）> 文本匹配。
    """
    kw_l = kw.lower()
    fm_map = {f["id"]: f for f in kb["failureModes"]}
    rows = []
    for r in kb["rules"]:
        if variants and not (set(r["variants"]) & set(variants)):
            continue
        sc = match_score(r["failureMode"] + r["effect"], kw) + match_score(r["cause"], kw)
        fm = fm_map.get(r["failureModeId"]) or {}
        md = (fm.get("mappedDefect") or "").lower()
        if md and md == kw_l:
            sc += 10  # 缺陷码精确命中，优先返回
        if sc > 0:
            rows.append((sc, r))
    rows.sort(key=lambda x: (-x[0], -x[1]["rpn"]))
    out = []
    for sc, r in rows[:limit]:
        cause = next((c for c in kb["causes"] if c["id"] == r["causeId"]), {})
        out.append({
            "cause": r["cause"], "causeId": r["causeId"], "layer": LAYER_ZH.get(cause.get("layer"), "?"),
            "failureMode": r["failureMode"], "effect": r["effect"], "step": r["step"],
            "sev": r["sev"], "occ": r["occ"], "detect": r["detect"], "rpn": r["rpn"],
            "class": r["class"], "match": sc, "variants": r["variants"],
        })
    return out


def forward(kb, kw: str, variants=None, limit=15):
    """正向预测：给定原因/变量关键词 → 下游失效模式与后果。"""
    rows = []
    for r in kb["rules"]:
        if variants and not (set(r["variants"]) & set(variants)):
            continue
        sc = match_score(r["cause"], kw)
        if sc > 0:
            rows.append((sc, r))
    rows.sort(key=lambda x: (-x[0], -x[1]["rpn"]))
    out = []
    for sc, r in rows[:limit]:
        out.append({
            "cause": r["cause"], "failureMode": r["failureMode"], "effect": r["effect"],
            "step": r["step"], "sev": r["sev"], "occ": r["occ"], "detect": r["detect"],
            "rpn": r["rpn"], "class": r["class"], "match": sc, "variants": r["variants"],
        })
    return out


def by_step(kb, step: str, variants=None):
    fms = [f for f in kb["failureModes"] if f["step"] == step]
    if variants:
        fms = [f for f in fms if set(f["variants"]) & set(variants)]
    fms.sort(key=lambda f: -f["rpn"])
    return fms


def top_rules(kb, n=10, variants=None):
    rs = [r for r in kb["rules"] if not variants or (set(r["variants"]) & set(variants))]
    rs.sort(key=lambda r: -r["rpn"])
    return rs[:n]


def filter_layer(kb, layer_zh: str, variants=None):
    key = LAYER_EN.get(layer_zh, layer_zh)
    rs = [r for r in kb["rules"] if not variants or (set(r["variants"]) & set(variants))]
    out = []
    for r in rs:
        cause = next((c for c in kb["causes"] if c["id"] == r["causeId"]), {})
        if cause.get("layer") == key:
            out.append(r)
    return out


def fmt_rule(r) -> str:
    cls = f" [{r['class']}]" if r.get("class") else ""
    return (f"  RPN={r['rpn']:>3} S={r['sev']} O={r['occ']} D={r['detect']}{cls} | "
            f"{r['cause'][:34]:36s} → {r['failureMode'][:30]:32s} → {r['effect'][:26]} @ {r['step']}")


def render(title, rows, rule_key=None):
    print(f"\n=== {title} ({len(rows)} 条) ===")
    if rule_key:
        for r in rows:
            print(fmt_rule(r))
    else:
        for r in rows:
            print(f"  {r}")


def stats(kb):
    from collections import Counter
    print(f"步骤数={len(kb['steps'])} 变体数={len(kb['variants'])} "
          f"失效模式={len(kb['failureModes'])} 原因={len(kb['causes'])} 规则={len(kb['rules'])}")
    layers = Counter(c["layer"] for c in kb["causes"])
    print("原因分层:", ", ".join(f"{LAYER_ZH.get(k, k)}={v}" for k, v in layers.most_common()))
    steps = Counter(f["step"] for f in kb["failureModes"])
    print("步骤分布:", ", ".join(f"{k}={v}" for k, v in sorted(steps.items())))


def main():
    ap = argparse.ArgumentParser(description="PFMEA 因果知识查询/溯源工具")
    ap.add_argument("--backward", help="反向溯源关键词（现象/失效模式/后果）")
    ap.add_argument("--forward", help="正向预测关键词（原因/变量）")
    ap.add_argument("--step", help="按过程步骤过滤（如 OP130）")
    ap.add_argument("--top", type=int, help="RPN 最高 N 条规则")
    ap.add_argument("--layer", help="按根因分层过滤（硬件层/参数层/工况层/运维层）")
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--variants", help="按变体过滤（逗号分隔，如 2nd_40IB,3rd_IB_LH_RH）")
    ap.add_argument("--limit", type=int, default=15)
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args()

    kb = load()
    variants = args.variants.split(",") if args.variants else None

    if args.stats:
        stats(kb)
        return

    if args.backward:
        rows = backward(kb, args.backward, variants, args.limit)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            render(f"反向溯源: 「{args.backward}」候选原因（按匹配度×S×O 排序）", rows, rule_key=True)
        return

    if args.forward:
        rows = forward(kb, args.forward, variants, args.limit)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            render(f"正向预测: 「{args.forward}」下游失效模式", rows, rule_key=True)
        return

    if args.step:
        rows = by_step(kb, args.step, variants)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            render(f"步骤 {args.step} 失效模式（按 RPN 排序）", rows)
        return

    if args.layer:
        rows = filter_layer(kb, args.layer, variants)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            render(f"原因分层「{args.layer}」因果规则", rows, rule_key=True)
        return

    if args.top:
        rows = top_rules(kb, args.top, variants)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
        else:
            render(f"RPN 最高 {args.top} 条因果规则", rows, rule_key=True)
        return

    ap.print_help()


if __name__ == "__main__":
    main()
