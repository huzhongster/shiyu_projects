# -*- coding: utf-8 -*-
"""Agent 通用分析引擎 —— 纯标准库实现，零第三方依赖。

该引擎被本类别下所有 Agent 复用：
    1. 从三数据源（TDengine / MySQL / CSV）读取测点数据；
    2. 调用 Agent 专属规则（rules.json）做异常检测与根因分层；
    3. 输出结构化诊断报告（JSON + Markdown）。

用法::

    python run.py --table <table> --agent-rules rules.json --out out/
    python run.py --table weld_spot --start "2026-10-01 00:00:00" --end "2026-10-01 08:00:00"
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import statistics
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datasource import DataSourceError, get_source, load_config  # noqa: E402


# ==========================================================================
# 通用统计原语
# ==========================================================================
def mean(xs: List[float]) -> Optional[float]:
    return statistics.fmean(xs) if xs else None


def stdev(xs: List[float]) -> Optional[float]:
    return statistics.stdev(xs) if len(xs) > 1 else 0.0


def percentile(xs: List[float], p: float) -> Optional[float]:
    if not xs:
        return None
    s = sorted(xs)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def slope(xs: List[float]) -> Optional[float]:
    """最小二乘斜率（对索引回归），用于趋势/漂移判定。"""
    n = len(xs)
    if n < 2:
        return None
    mx = (n - 1) / 2.0
    my = statistics.fmean(xs)
    num = sum((i - mx) * (v - my) for i, v in enumerate(xs))
    den = sum((i - mx) ** 2 for i in range(n))
    return num / den if den else 0.0


def cpk(xs: List[float], lsl: float, usl: float) -> Optional[float]:
    """过程能力指数 Cpk = min(USL-μ, μ-LSL) / (3σ)。"""
    if not xs or len(xs) < 2 or usl <= lsl:
        return None
    sd = stdev(xs) or 0.0
    if sd == 0:
        return None
    m = mean(xs)
    return min(usl - m, m - lsl) / (3 * sd)


def detect_drift(xs: List[float], window: int = 20, tol: float = 0.0) -> Dict[str, Any]:
    """滑动窗口均值漂移检测：后窗均值相对前窗偏移。返回偏移量与是否漂移。"""
    if len(xs) < 2 * window:
        return {"drift": False, "delta": None, "reason": "样本不足（<2*窗口）"}
    pre, post = xs[-2 * window:-window], xs[-window:]
    mp, mq = mean(pre), mean(post)
    delta = q = None
    if mp not in (None, 0):
        q = (mq - mp) / abs(mp)
        delta = q
    return {
        "drift": bool(q is not None and q > tol) if q is not None else False,
        "delta": delta, "pre_mean": mp, "post_mean": mq,
        "window": window, "reason": "后窗均值相对前窗偏移 %.4f" % (q if q is not None else 0),
    }


def detect_outliers(xs: List[float], k: float = 3.0) -> Dict[str, Any]:
    """3σ 离群点（用于报警代码暴增、参数跳变）。"""
    if len(xs) < 5:
        return {"count": 0, "index": []}
    m, sd = mean(xs), stdev(xs) or 0.0
    if sd == 0:
        return {"count": 0, "index": []}
    idx = [i for i, v in enumerate(xs) if abs(v - m) > k * sd]
    return {"count": len(idx), "index": idx[:50], "mean": m, "stdev": sd, "k": k}


def health_score(signals: List[Dict[str, Any]]) -> int:
    """把各信号命中情况折算成 0-100 健康分（命中越多越高风险 -> 分越低）。

    signals 每项：{"name":..., "hit": bool, "weight": 0-1}
    """
    if not signals:
        return 100
    penalty = sum((s.get("weight", 0.2) * 100) for s in signals if s.get("hit"))
    return max(0, min(100, int(round(100 - penalty))))


def grade(score: int) -> str:
    if score >= 90:
        return "健康"
    if score >= 75:
        return "关注"
    if score >= 60:
        return "预警"
    return "严重"


# ==========================================================================
# 规则执行引擎
# ==========================================================================
class RuleEngine:
    """按 rules.json 描述执行：指标统计 -> 阈值判定 -> 根因分层。

    rules.json 结构::

        {
          "agent": "焊接质量全链路Agent",
          "metrics": [
            {"col": "current", "label": "焊接电流", "unit": "A",
             "lsl": 8.0, "usl": 12.0, "target": 10.0, "weight": 0.3,
             "drift_window": 20, "drift_tol": 0.05}
          ],
          "root_causes": [
            {"id": "RC1", "title": "电极帽磨损",
             "when": {"metric": "current", "op": "trend_up", "value": 0.02},
             "evidence": "电流均值上行 + 焊点强度下行",
             "action": "按电极帽磨损台账核对打点数，超限即更换",
             "confidence": 0.85}
          ],
          "actions": {"预警": ["..."]}
        }
    """

    OPS = {
        "gt": lambda a, b: a > b,
        "ge": lambda a, b: a >= b,
        "lt": lambda a, b: a < b,
        "le": lambda a, b: a <= b,
        "eq": lambda a, b: a == b,
        "trend_up": lambda a, b: a > b,
        "trend_down": lambda a, b: a < b,
    }

    def __init__(self, rules: Dict[str, Any]):
        self.rules = rules

    # -- 指标层 -----------------------------------------------------------
    def analyze_metrics(self, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for spec in self.rules.get("metrics", []):
            col = spec["col"]
            xs = [float(r[col]) for r in rows
                  if col in r and isinstance(r[col], (int, float))]
            if not xs:
                out.append({"col": col, "label": spec.get("label", col),
                            "status": "无数据", "weight": spec.get("weight", 0.2)})
                continue
            rec: Dict[str, Any] = {
                "col": col,
                "label": spec.get("label", col),
                "unit": spec.get("unit", ""),
                "n": len(xs),
                "mean": round(mean(xs), 4),
                "min": round(min(xs), 4),
                "max": round(max(xs), 4),
                "stdev": round(stdev(xs) or 0.0, 4),
                "p50": round(percentile(xs, .5), 4),
                "p95": round(percentile(xs, .95), 4),
                "slope": round(slope(xs) or 0.0, 6),
                "weight": spec.get("weight", 0.2),
            }
            lsl, usl = spec.get("lsl"), spec.get("usl")
            if lsl is not None and usl is not None:
                rec["cpk"] = round(cpk(xs, lsl, usl), 3) if cpk(xs, lsl, usl) else None
                rec["lsl"], rec["usl"] = lsl, usl
            # 漂移
            if spec.get("drift_window"):
                d = detect_drift(xs, spec["drift_window"], spec.get("drift_tol", 0.0))
                rec["drift"] = d
            # 越限判定
            hits = []
            if usl is not None and max(xs) > usl:
                hits.append("超上限 %.4g>%s" % (max(xs), usl))
            if lsl is not None and min(xs) < lsl:
                hits.append("破下限 %.4g<%s" % (min(xs), lsl))
            if rec.get("cpk") is not None and rec["cpk"] < 1.33:
                hits.append("Cpk=%.2f<1.33" % rec["cpk"])
            if rec.get("drift", {}).get("drift"):
                hits.append("漂移")
            rec["hits"] = hits
            rec["status"] = "异常" if hits else "正常"
            rec["hit"] = bool(hits)
            out.append(rec)
        return out

    # -- 根因层 -----------------------------------------------------------
    def infer_root_causes(self, metrics: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        by_col = {m["col"]: m for m in metrics}
        found = []
        for rc in self.rules.get("root_causes", []):
            cond = rc.get("when", {})
            col = cond.get("metric")
            op = cond.get("op", "gt")
            th = cond.get("value")
            m = by_col.get(col)
            if not m or m.get("status") == "无数据":
                continue
            if op in ("trend_up", "trend_down"):
                actual = m.get("slope")
            else:
                actual = m.get("max" if op in ("gt", "ge") else
                               ("min" if op in ("lt", "le") else "mean"))
            if actual is None or th is None:
                continue
            fn = self.OPS.get(op)
            if fn and fn(actual, th):
                item = dict(rc)
                item["observed"] = actual
                item["metric_label"] = m.get("label", col)
                item["status"] = m.get("status")
                found.append(item)
        found.sort(key=lambda x: -float(x.get("confidence", 0.5)))
        return found

    # -- 汇总 -------------------------------------------------------------
    def run(self, rows: List[Dict[str, Any]], source: str) -> Dict[str, Any]:
        metrics = self.analyze_metrics(rows)
        causes = self.infer_root_causes(metrics)
        signals = [{"name": m["label"], "hit": bool(m.get("hit")),
                    "weight": m.get("weight", 0.2)} for m in metrics]
        score = health_score(signals)
        g = grade(score)
        return {
            "agent": self.rules.get("agent", "未命名Agent"),
            "generated_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data_source": source,
            "row_count": len(rows),
            "health_score": score,
            "grade": g,
            "metrics": metrics,
            "root_causes": causes,
            "recommended_actions": self.rules.get("actions", {}).get(g, []),
        }


# ==========================================================================
# 报告渲染
# ==========================================================================
def render_markdown(report: Dict[str, Any]) -> str:
    L = []
    L.append("# %s · 诊断报告" % report["agent"])
    L.append("")
    L.append("- 生成时间：%s" % report["generated_at"])
    L.append("- 数据源：%s" % report["data_source"])
    L.append("- 样本行数：%d" % report["row_count"])
    L.append("- 健康分：**%d / 100**（%s）" % (report["health_score"], report["grade"]))
    L.append("")
    L.append("## 一、指标概览")
    L.append("")
    L.append("| 指标 | 均值 | 最小 | 最大 | σ | P95 | Cpk | 状态 | 命中 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for m in report["metrics"]:
        if m.get("status") == "无数据":
            L.append("| %s | - | - | - | - | - | - | 无数据 | - |" % m.get("label"))
            continue
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            m.get("label"), m.get("mean"), m.get("min"), m.get("max"),
            m.get("stdev"), m.get("p95"), m.get("cpk") or "-",
            m.get("status"), "；".join(m.get("hits") or []) or "-"))
    L.append("")
    L.append("## 二、根因分层")
    L.append("")
    if not report["root_causes"]:
        L.append("未命中已知根因规则，各项指标在受控范围内。")
    else:
        L.append("| 序号 | 根因 | 置信度 | 判据 | 建议动作 |")
        L.append("|---|---|---|---|---|")
        for i, rc in enumerate(report["root_causes"], 1):
            L.append("| %d | %s | %.2f | %s（实测 %s） | %s |" % (
                i, rc.get("title"), float(rc.get("confidence", 0.5)),
                rc.get("evidence", ""), rc.get("observed"), rc.get("action", "")))
    L.append("")
    L.append("## 三、建议动作")
    L.append("")
    if report["recommended_actions"]:
        for a in report["recommended_actions"]:
            L.append("- %s" % a)
    else:
        L.append("- 维持当前工艺窗口，按常规点检频次执行。")
    L.append("")
    return "\n".join(L)


# ==========================================================================
# CLI
# ==========================================================================
def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="通用 Agent 分析入口（TDengine / MySQL / CSV）")
    ap.add_argument("--table", required=False, help="数据表 / 测点集合名（CSV 时为文件名去扩展名）")
    ap.add_argument("--rules", default="rules.json", help="规则文件路径")
    ap.add_argument("--config", default=None, help="datasource.json 路径（默认自动查找）")
    ap.add_argument("--columns", default=None, help="逗号分隔的列（默认全部）")
    ap.add_argument("--time-col", default=None, help="时间列名")
    ap.add_argument("--start", default=None, help="起始时间")
    ap.add_argument("--end", default=None, help="结束时间")
    ap.add_argument("--out", default="out", help="输出目录")
    args = ap.parse_args(argv)

    here = os.path.dirname(os.path.abspath(__file__))
    # rules.json 与 datasource.json 位于 skill 根目录（scripts/ 的上一级）
    skill_root = os.path.dirname(here)

    def _resolve(name):
        if os.path.isabs(name):
            return name
        for base in (here, skill_root, os.getcwd()):
            p = os.path.join(base, name)
            if os.path.exists(p):
                return p
        return os.path.join(skill_root, name)

    rules_path = _resolve(args.rules)
    if not os.path.exists(rules_path):
        print("找不到规则文件：%s" % rules_path, file=sys.stderr)
        return 2
    with open(rules_path, "r", encoding="utf-8") as f:
        rules = json.load(f)

    table = args.table or rules.get("table")
    if not table:
        print("请用 --table 指定数据表，或在 rules.json 里写死 table", file=sys.stderr)
        return 2

    cfg = load_config(args.config)
    try:
        src = get_source(cfg)
        cols = [c.strip() for c in args.columns.split(",")] if args.columns else None
        res = src.query(table, cols, args.time_col, args.start, args.end)
    except DataSourceError as e:
        print("[数据源错误] %s" % e, file=sys.stderr)
        return 3

    report = RuleEngine(rules).run(res.rows, res.source)
    if not os.path.isabs(args.out):
        args.out = os.path.join(skill_root, args.out)
    os.makedirs(args.out, exist_ok=True)
    stem = "%s_%s" % (rules.get("agent", "agent").replace(" ", ""), _dt.datetime.now().strftime("%Y%m%d_%H%M%S"))
    jp = os.path.join(args.out, stem + ".json")
    mp = os.path.join(args.out, stem + ".md")
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    with open(mp, "w", encoding="utf-8") as f:
        f.write(render_markdown(report))
    print("数据源：%s | 样本：%d | 健康分：%d(%s)"
          % (res.source, report["row_count"], report["health_score"], report["grade"]))
    print("报告：%s" % mp)
    if res.meta.get("warnings"):
        for w in res.meta["warnings"]:
            print("[提示] %s" % w)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        raise SystemExit(130)
    except DataSourceError as e:
        print("[数据源错误] %s" % e, file=sys.stderr)
        raise SystemExit(3)
    except Exception as e:  # 兜底：给出可读提示，同时保留异常类型便于排障
        print("[运行失败] %s: %s" % (type(e).__name__, e), file=sys.stderr)
        print("提示：先用 `python scripts/datasource.py` 验通数据源，"
              "或用 `--config` 指定 datasource.json。", file=sys.stderr)
        raise SystemExit(4)
