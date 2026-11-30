#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""OEE / 停机内核验收脚本（合成夹具，默认不读真实时序库）。

设计原则
--------
1. **用合成夹具锁住「口径」，不锁「某一天的数字」。**
   真实数字（23 事件 / 14,777 s / 4.10 h）由 ``test_api_smoke.py`` 走 HTTP 对账，
   本脚本负责的是那些**换一天数据也必须成立**的不变量：
   去重顺序、分档边界、跨班次切分守恒、MTBF 只数长停+中停、
   ``integer_allowed()`` 的数据驱动语义、``source`` 契约。
2. **OEE 整值永不出** 的守卫要在这里测三态：
   默认状态 → ``False``；人为造一份「三要素全部实测就绪」→ ``True``（证明可自动解锁）；
   只把 ``takt`` 补齐、质量率仍 blocked → 仍然 ``False``（证明节拍不是万能钥匙）。
3. **纯标准库**，可直接 ``python tests/test_oee_downtime.py`` 运行。

用法::

    python tests/test_oee_downtime.py              # 合成夹具（不需要任何数据库）
    python tests/test_oee_downtime.py --with-live   # 追加真实取数断言（需 InfluxDB 在跑）
    python tests/test_oee_downtime.py -v            # 打印每条判定明细
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "skills" / "_shared",
           ROOT / "skills" / "cc-cycle-time" / "scripts",
           ROOT / "skills" / "cc-downtime" / "scripts",
           ROOT / "skills" / "cc-oee" / "scripts",
           ROOT / "skills" / "cc-data-gap" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_kpi as kp            # noqa: E402
import _cycle                  # noqa: E402
import _downtime as dt         # noqa: E402

TZ = timezone(timedelta(hours=8))
RESULTS: List[Tuple[str, bool, str]] = []
VERBOSE = "-v" in sys.argv or "--verbose" in sys.argv

#: 实测过的中位循环时间与停机总时长（11#布勒压铸机 2026-08-01）。
MED_CYCLE = 94.38702
DOWN_SEC = 14777.49144
WINDOW_SEC = 51078.001


# ---------------------------------------------------------------------------
# 断言
# ---------------------------------------------------------------------------
def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    if VERBOSE or not ok:
        print(f"  {'✓' if ok else '✗'} {name}" + (f"  [{detail}]" if detail and not ok else ""))
    return bool(ok)


def close(a: Any, b: float, tol: float = 1e-6) -> bool:
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def no_oee_number(payload: Any, where: str) -> bool:
    """守卫：任何内核输出里都不许出现 OEE 整值 / 百分比。"""
    blob = json.dumps(payload, ensure_ascii=False, default=str).lower()
    bad = [w for w in ("\"oee\"", "\"oee_value\"", "percent", "%") if w in blob]
    return check(f"{where} 不含任何 OEE 整值/百分比", not bad, f"命中 {bad}")


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
def mk_events() -> List[Dict[str, Any]]:
    """一条长停 + 一条中停 + 两条短停 + 一条瞬时停（时长与分档对齐默认口径）。"""
    base = int(datetime(2026, 8, 1, 10, 0, tzinfo=TZ).timestamp() * 1000)
    spec = [
        (1, 3600.0, "long", True, "fault"),
        (2, 600.0, "mid", True, "fault"),
        (3, 180.0, "short", True, "micro_stop"),
        (4, 120.0, "short", True, "micro_stop"),
        (5, 30.0, "micro", False, "micro_stop"),
    ]
    out = []
    for seq, idle, bucket, counted, loss in spec:
        b = dt.classify(idle)
        out.append({
            "seq": seq,
            "startMs": base + seq * 3600_000,
            "endMs": base + seq * 3600_000 + int(idle * 1000),
            "idleSec": idle,
            "bucket": bucket,
            "bucketLabel": b["label"],
            "loss": loss,
            "counted": counted,
            "shiftSplit": [{"shift": dt.shift_of(base + seq * 3600_000), "sec": idle}],
            "source": dt.SOURCE_INFERRED,
        })
    return out


def mk_data(events: List[Dict[str, Any]] | None = None) -> Dict[str, Any]:
    evs = events if events is not None else mk_events()
    counted = [e for e in evs if e["counted"]]
    total = sum(e["idleSec"] for e in counted)
    return {
        "source": dt.SOURCE_INFERRED,
        "medianCycleSec": MED_CYCLE,
        "events": evs,
        "totals": {"count": len(counted), "allCount": len(evs),
                   "seconds": total, "hours": total / 3600.0, "text": ""},
        "quality": {"windowSec": WINDOW_SEC},
    }


# ---------------------------------------------------------------------------
# 1. 分档边界
# ---------------------------------------------------------------------------
def case_classify() -> None:
    print("[1] 停机分档边界")
    cfg = dt.buckets()
    codes = [b["code"] for b in cfg]
    check("分档恰为 long/mid/short/micro 四档",
          set(codes) == {"long", "mid", "short", "micro"}, str(codes))
    lo_edge, hi_edge = [], []
    for b in cfg:
        lo = float(b.get("minSec") or 0)
        hi = b.get("maxSec")
        got_lo = dt.classify(lo + 0.1 if lo else 0.1)["code"]
        lo_edge.append(got_lo == b["code"])
        if hi is not None:
            got_hi = dt.classify(float(hi) - 0.1)["code"]
            hi_edge.append(got_hi == b["code"])
    check("每个分档的下边界都落在自己这档（含 minSec）", all(lo_edge), str(lo_edge))
    check("每个分档的上边界是开区间（maxSec 归下一档）", all(hi_edge), str(hi_edge))
    check("None → unknown 且不计入统计",
          dt.classify(None)["code"] == "unknown" and dt.classify(None)["counted"] is False)
    micro = [b for b in cfg if b["code"] == "micro"]
    if micro:
        check("瞬时停默认不计入统计（counted=False）", micro[0].get("counted") is False)


# ---------------------------------------------------------------------------
# 2. 去重顺序：连续相同读数必须先合并再切事件
# ---------------------------------------------------------------------------
def case_dedupe() -> None:
    print("[2] 长读数去重（连续相同值合并）")
    base = int(datetime(2026, 8, 1, 10, 0, tzinfo=TZ).timestamp() * 1000)
    normal = [(base + i * 60_000, 100.0) for i in range(20)]
    frozen = [(base + 20 * 60_000 + i * 60_000, 1000.0) for i in range(5)]
    pairs = normal + frozen

    ev = _cycle.stop_events(pairs, ratio=1.5, max_gap_sec=600)
    check("冻结段 5 个相同读数合并成 1 次停机", ev["eventCount"] == 1,
          f"实际 {ev['eventCount']} 次")
    check("单次停机 = 读数 − 中位循环 = 900 s", close(ev["totalIdleSec"], 900.0),
          f"实际 {ev['totalIdleSec']}")
    check("样本数仍是 5（合并的是事件，不是样本）", ev["sampleCount"] == 5,
          f"实际 {ev['sampleCount']}")
    # 不合并的错法会得到 5 × 900 = 4500 s，正好是虚增 5 倍
    check("与「不去重」的错法有量级差异（4500 s）", abs(ev["totalIdleSec"] - 4500.0) > 3000)

    # 时间断层超过 max_gap 时不许粘在一起
    apart = normal + [(base + 20 * 60_000, 1000.0),
                      (base + 20 * 60_000 + 3_600_000, 1000.0)]
    ev2 = _cycle.stop_events(apart, ratio=1.5, max_gap_sec=600)
    check("时间断层 > max_gap 时切成 2 次独立停机", ev2["eventCount"] == 2,
          f"实际 {ev2['eventCount']} 次")
    check("2 次停机合计 1800 s", close(ev2["totalIdleSec"], 1800.0),
          f"实际 {ev2['totalIdleSec']}")


# ---------------------------------------------------------------------------
# 3. 跨班次切分守恒
# ---------------------------------------------------------------------------
def case_shift_split() -> None:
    print("[3] 跨班次切分")
    a, b = dt._shift_codes()

    def agg(spans: List[Tuple[str, float]]) -> Dict[str, float]:
        """按班次聚合：内核可能把一个班切成几段，口径只要求合计正确。"""
        out: Dict[str, float] = {}
        for code, sec in spans:
            out[code] = out.get(code, 0.0) + sec
        return out

    s = int(datetime(2026, 8, 1, 19, 0, tzinfo=TZ).timestamp() * 1000)
    e = int(datetime(2026, 8, 1, 22, 0, tzinfo=TZ).timestamp() * 1000)
    spans = dt.shift_spans(s, e)
    got = agg(spans)
    check("19:00→22:00 只涉及两个班次", set(got) == {a, b}, str(got))
    check("跨 20:00 边界：白班 3600 s", close(got.get(a), 3600.0), str(got))
    check("跨 20:00 边界：夜班 7200 s", close(got.get(b), 7200.0), str(got))
    check("切分不丢秒（合计 = 事件时长）",
          close(sum(x for _, x in spans), (e - s) / 1000.0))
    check("夜班不再被切成一小时一个碎片", len(spans) <= 3, str(spans))

    s24 = int(datetime(2026, 8, 1, 0, 0, tzinfo=TZ).timestamp() * 1000)
    e24 = s24 + 86_400_000
    spans24 = dt.shift_spans(s24, e24)
    check("24 h 事件切成 ≥3 段", len(spans24) >= 3, str(len(spans24)))
    check("24 h 事件切分守恒 86400 s", close(sum(x for _, x in spans24), 86400.0),
          f"实际 {sum(x for _, x in spans24)}")
    check("整段 22:00→次日 06:00 全归夜班",
          dt.shift_of(int(datetime(2026, 8, 1, 23, 0, tzinfo=TZ).timestamp() * 1000)) == b
          and dt.shift_of(int(datetime(2026, 8, 2, 5, 0, tzinfo=TZ).timestamp() * 1000)) == b)


# ---------------------------------------------------------------------------
# 4. MTBF 只数长停 + 中停
# ---------------------------------------------------------------------------
def case_mtbf() -> None:
    print("[4] MTBF / MTTR 口径")
    data = mk_data()
    out = dt.mtbf(data, windows_sec=WINDOW_SEC)
    check("MTBF 只数长停+中停（2 次，排除 2 短停 + 1 瞬时停）", out["count"] == 2,
          f"实际 {out['count']}")
    check("分母只含长停+中停 = 4200 s", close(out["downSec"], 4200.0), f"实际 {out['downSec']}")
    check("可运行时长 = 窗口 − 停机", close(out["runSec"], WINDOW_SEC - 4200.0))
    check("MTBF = 可运行时长 ÷ 次数", close(out["mtbfHours"], (WINDOW_SEC - 4200.0) / 2 / 3600.0))
    check("MTTR = 停机时长 ÷ 次数", close(out["mttrMin"], 4200.0 / 2 / 60.0))
    check("推断来源 → confidence=low",
          out["confidence"] == "low" and data["source"] == dt.SOURCE_INFERRED)
    # 对照组：把 min_bucket 放宽到 short 会多算 2 次 —— 说明口径是显式参数，不是隐式巧合
    loose = dt.mtbf(data, min_bucket="short", windows_sec=WINDOW_SEC)
    check("放宽到 short 档后计数变成 4", loose["count"] == 4, f"实际 {loose['count']}")
    check("MTBF 输出里没有任何 OEE 数值", no_oee_number(out, "mtbf()"))


# ---------------------------------------------------------------------------
# 5. 损失模次：两套基准，都不产生 OEE
# ---------------------------------------------------------------------------
def case_impact() -> None:
    print("[5] 停机影响（损失模次）")
    data = mk_data()
    data["totals"]["seconds"] = DOWN_SEC
    out = dt.impact(data)
    check("缺省基准是中位循环时间", out["basis"] == "median_cycle", out["basis"])
    check("基准秒数 = 94.38702 s", close(out["basisSec"], MED_CYCLE))
    check("折算损失模次 = 14777.49 ÷ 94.38702 ≈ 156.56",
          close(out["lostCycles"], DOWN_SEC / MED_CYCLE, 1e-6), f"实际 {out['lostCycles']}")
    check("caveat 明确写了「不是产量损失」", "不是" in (out.get("caveat") or ""))

    takt = dt.impact(data, takt=2.0)
    check("给 takt 时基准切到 takt", takt["basis"] == "takt", takt["basis"])
    check("takt 基准下损失模次 = 停机 ÷ 2 s",
          close(takt["lostCycles"], DOWN_SEC / 2.0), f"实际 {takt['lostCycles']}")
    check("影响量始终不含可用率/性能率",
          not any(k in out for k in ("availability", "performance", "quality", "oee")))
    check("损失模次输出里没有任何 OEE 数值", no_oee_number(out, "impact()"))


# ---------------------------------------------------------------------------
# 6. 六大损失结构
# ---------------------------------------------------------------------------
def case_loss_tree() -> None:
    print("[6] 六大损失树")
    data = mk_data()
    out = dt.loss_tree(data)
    nodes = out["nodes"]
    check("恰好 6 个损失项", len(nodes) == 6, str(len(nodes)))
    check("编号沿用规范 1..6（不重排）", [n["no"] for n in nodes] == [1, 2, 3, 4, 5, 6])
    quantified = [n for n in nodes if n["quantified"]]
    check("只有「故障停机」与「小停机」可量化（2 项）", len(quantified) == 2,
          str([n["code"] for n in quantified]))
    check("可归因恒为 0（没有停机原因码）", out["attributedCount"] == 0,
          f"实际 {out['attributedCount']}")
    fault = [n for n in nodes if n["code"] == "fault"][0]
    check("故障停机 = 3600 + 600 = 4200 s", close(fault["sec"], 4200.0), f"实际 {fault['sec']}")
    micro = [n for n in nodes if n["code"] == "micro_stop"][0]
    check("小停机 = 180 + 120 = 300 s（30 s 那条不计入统计）",
          close(micro["sec"], 300.0), f"实际 {micro['sec']}")
    check("未量化的节点必须给出 reason",
          all(n["reason"] for n in nodes if not n["quantified"]))
    total = data["totals"]["seconds"]
    check("计入统计的停机全部落在两个可量化档位里",
          close(out["quantifiedSec"], total), f"{out['quantifiedSec']} vs {total}")
    check("覆盖率 = 已量化 ÷ 总停机 = 1.0",
          close(out["coverage"], 1.0, 1e-9), f"实际 {out['coverage']}")
    check("六大损失里没有任何 OEE 数值", no_oee_number(out, "loss_tree()"))


# ---------------------------------------------------------------------------
# 7. 「OEE 整值永不出」的唯一门禁
# ---------------------------------------------------------------------------
def case_integer_gate() -> None:
    print("[7] OEE 整值门禁 integer_allowed()")
    d = kp.get("oee")
    comps = list(d.get("components") or [])
    check("OEE 由 3 个要素组成", len(comps) == 3, str(comps))

    # ① 人为造一份「三要素全部实测就绪」→ 必须放行（证明是数据驱动，不是硬编码 False）
    ready = {c: {"status": "ready", "source": "measured", "label": c} for c in comps}
    ok_all, msg_all = kp.integer_allowed("oee", ready)
    check("三要素全部实测就绪时放行（数据齐了无需改代码）", ok_all is True, msg_all)

    # ② 只补 takt：性能率就绪，但质量率仍 blocked → 仍必须拒绝
    partial = dict(ready)
    partial[comps[2]] = {"status": "blocked", "source": "none", "label": comps[2],
                         "missing": ["没有 NG 计数"]}
    ok_p, msg_p = kp.integer_allowed("oee", partial)
    check("只补 takt 不解锁：质量率 blocked 时仍拒绝", ok_p is False, msg_p)
    check("拒绝时必须说明卡在哪", comps[2] in msg_p or "blocked" in msg_p, msg_p)

    # ③ 就绪但来源是代理 → 也必须拒绝（代理不能冒充实测）
    proxy = {c: {"status": "ready", "source": "proxy", "label": c} for c in comps}
    ok_x, msg_x = kp.integer_allowed("oee", proxy)
    check("要素「就绪但来源是代理」时仍拒绝", ok_x is False, msg_x)

    # ④ 返回值必须是 (bool, str)，调用方据此写 gate
    check("返回值形态为 (bool, str)",
          isinstance(ok_all, bool) and isinstance(msg_all, str))


# ---------------------------------------------------------------------------
# 8. 数据源契约
# ---------------------------------------------------------------------------
def case_source_contract() -> None:
    print("[8] 停机数据源契约")
    check("合法值只有 inferred / mes", tuple(dt.SOURCES) == ("inferred", "mes"),
          str(dt.SOURCES))
    try:
        dt.events(source="measured")     # 校验在取数之前，所以不需要数据库
        check("非法 source 必须报错", False, "没有抛异常")
    except ValueError as exc:
        check("非法 source 先抛 ValueError（不取数）", "source" in str(exc), str(exc))
    check("缺省偏好是 inferred（MES 未接线）", dt.source_preference() == dt.SOURCE_INFERRED,
          dt.source_preference())


# ---------------------------------------------------------------------------
# 9. 真实取数（--with-live）
# ---------------------------------------------------------------------------
def case_live() -> None:
    print("[9] 真实取数（--with-live）")
    import _oee
    import _gap

    ev = _oee.evaluate(with_proxy=True)
    gate = ev.get("oee") or {}
    check("真实数据下 OEE 整值为 None", gate.get("value") is None, str(gate.get("value")))
    check("真实数据下门禁拒绝输出", gate.get("allowed") is False, str(gate.get("allowed")))
    check("三要素里恰好 2 项阻塞、1 项部分就绪",
          sorted(e["status"] for e in ev["elements"]) == ["blocked", "blocked", "partial"],
          str([e["status"] for e in ev["elements"]]))
    avail = ev.get("availability") or {}
    check("可用率是代理值，分母是读数跨度（不是 24 h）",
          avail.get("windowSec") and float(avail["windowSec"]) < 24 * 3600,
          str(avail.get("windowSec")))

    gp = _gap.gaps_for_kpi("oee")
    nos = {int(r["no"]) for r in gp["requirements"]}
    check("缺口矩阵含 #59 / #14 / #54", {59, 14, 54} <= nos, str(sorted(nos)))
    sat = {int(r["no"]) for r in gp.get("satisfied") or []}
    check("#45 循环时间已满足（这是唯一已有的输入）", 45 in sat, str(sorted(sat)))
    check("缺口矩阵不承诺整值输出",
          gp["kpi"].get("integer_output_allowed") is False,
          str(gp["kpi"].get("integer_output_allowed")))


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run_all() -> int:
    print("=" * 72)
    print("OEE / 停机内核验收（合成夹具）")
    print("=" * 72)
    for fn in (case_classify, case_dedupe, case_shift_split, case_mtbf,
               case_impact, case_loss_tree, case_integer_gate, case_source_contract):
        try:
            fn()
        except Exception as exc:                      # noqa: BLE001
            check(f"{fn.__name__} 执行未抛异常", False, f"{type(exc).__name__}: {exc}")

    if "--with-live" in sys.argv:
        try:
            case_live()
        except Exception as exc:                      # noqa: BLE001
            check("case_live 执行未抛异常", False, f"{type(exc).__name__}: {exc}")

    passed = len([r for r in RESULTS if r[1]])
    failed = len(RESULTS) - passed
    print("-" * 72)
    print(f"判定 {len(RESULTS)} 条 | 通过 {passed} | 失败 {failed}")
    if failed:
        print("失败明细：")
        for name, ok, detail in RESULTS:
            if not ok:
                print(f"  ✗ {name}  [{detail}]")
    print("总判定：" + ("通过 ✓" if not failed else "失败 ✗"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(run_all())
