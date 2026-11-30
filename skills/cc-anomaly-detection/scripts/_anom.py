#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cc-anomaly-detection 的共用实现：多方法离群 / 突变 / 漂移检测。

设计要点
--------
1. **绝不把「跳过」说成「0 异常」**。点位不满足统计前提（取值恒定、
   全无效、样本不足）时必须返回 ``SKIP``，并在输出里显式列出被跳过的点位
   与原因。这是本技能最容易被误用成「设备一切正常」的地方。
2. **多方法投票**。单一方法在任何真实信号上都会有盲区：
   - Z 分数有掩蔽效应（极端值自己把 std 抬高）；
   - IQR 对偏态分布过度敏感；
   - 阶跃信号用离群点是看不出来的（每个点都在正常带内）。
   所以默认跑 ``mad / iqr / rolling / change_point / zscore / cusum`` 六种，
   由 ``anomaly.aggregate.min_methods_hit`` 决定「几种方法都报」才判异常。
3. **离群 ≠ 异常**。压铸是周期生产，一个循环里有充型、增压、开模等阶段，
   同一参数在循环内本来就大幅变化。本技能报出的是「统计上偏离自身分布的
   样本」，要结合工艺判断，不能直接当缺陷。
4. 所有阈值来自 ``conf/cc_thresholds.json`` 的 ``anomaly`` 段，不写死。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import cc_db as db
import cc_dict as cd
import cc_stats as st

try:                                    # 兼容被当脚本目录 import 的场景
    import cc_prep
except Exception:                       # pragma: no cover
    cc_prep = None                      # type: ignore

try:                                    # 兼容被当脚本目录 import 的场景
    from cc_paths import paths
except Exception:                       # pragma: no cover
    paths = None                        # type: ignore

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
LEVEL_ANOMALY = "ANOMALY"
LEVEL_OK = "OK"
LEVEL_SKIP = "SKIP"
LEVEL_WARN = "WARN"

MARK = {LEVEL_ANOMALY: "❌", LEVEL_WARN: "⚠️", LEVEL_OK: "✅", LEVEL_SKIP: "⏭️"}

#: 支持的全部方法（``ewma`` 不在默认顺序里，需要显式点名）
ALL_METHODS = ("mad", "iqr", "rolling", "change_point", "zscore", "cusum", "ewma")

#: 只有「阶跃/漂移」语义的方法，命中时不当离群点计数
STRUCTURAL_METHODS = ("change_point", "cusum")

_METHOD_TEXT = {
    "mad": "稳健 Z 分数（中位数/MAD）",
    "iqr": "Tukey 栅栏（IQR）",
    "rolling": "滚动中位数残差",
    "change_point": "均值突变（阶跃）",
    "zscore": "普通 Z 分数",
    "cusum": "双侧 CUSUM（累积漂移）",
    "ewma": "EWMA 残差",
}


# --------------------------------------------------------------------------
# 阈值
# --------------------------------------------------------------------------
def cfg() -> Dict[str, Any]:
    """读 ``conf/cc_thresholds.json`` 的 ``anomaly`` + ``global`` 段。"""
    out: Dict[str, Any] = {"anomaly": {}, "global": {}}
    if paths is None:
        return out
    import json

    f = paths().thresholds
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return out
    out["anomaly"] = raw.get("anomaly") or {}
    out["global"] = raw.get("global") or {}
    return out


def _num(block: Dict[str, Any], key: str, default: float) -> float:
    v = (block or {}).get(key)
    try:
        return float(v) if v is not None else float(default)
    except (TypeError, ValueError):
        return float(default)


def min_samples() -> int:
    return int(_num(cfg()["global"], "min_samples", 30))


def default_methods() -> List[str]:
    """``anomaly.methods_order`` 过滤掉不认识的项。"""
    order = cfg()["anomaly"].get("methods_order") or list(ALL_METHODS[:6])
    got = [m for m in order if m in ALL_METHODS]
    return got or list(ALL_METHODS[:6])


def min_methods_hit() -> int:
    agg = cfg()["anomaly"].get("aggregate") or {}
    return max(1, int(_num(agg, "min_methods_hit", 2)))


def max_flag_ratio() -> float:
    """方法标记率上限。超过它说明该方法在描述分布形状，不是在找离群点。"""
    agg = cfg()["anomaly"].get("aggregate") or {}
    return _num(agg, "max_flag_ratio", 0.10)


def materiality_sigma() -> float:
    cp = cfg()["anomaly"].get("change_point") or {}
    return _num(cp, "materiality_sigma", 0.5)


def shape_cfg() -> Dict[str, Any]:
    return cfg()["anomaly"].get("shape") or {}


def shape_of(xs: Sequence[float]) -> Dict[str, Any]:
    """判断序列的分布形状是否适合做离群检测。

    现场数据有两类"假信号"，直接跑离群算法会得到完全错误的结论：

    * **二值信号**（如 ``FEED_OVERRIDE`` 只有 0 / 100）——任何"偏离中位数"
      的样本都是另一个合法状态，不是异常；
    * **离散档位信号**（如 CNC 轴负载只有 0..66 的整数百分比，3 个值就覆盖
      了 80% 的样本）——Tukey 栅栏只会切掉分布的长尾。

    返回 ``{kind, distinct, top3Ratio, ok, hint}``；``kind`` 为
    ``continuous`` / ``binary`` / ``discrete``。
    """
    sc = shape_cfg()
    bmax = int(_num(sc, "binary_max_distinct", 2))
    dmax = int(_num(sc, "discrete_max_distinct", 50))
    tr = _num(sc, "discrete_top3_ratio", 0.8)

    n = len(xs)
    counts: Dict[float, int] = {}
    for v in xs:
        counts[v] = counts.get(v, 0) + 1
    distinct = len(counts)
    top = sorted(counts.values(), reverse=True)[:3]
    top3 = (sum(top) / n) if n else 0.0

    if distinct <= bmax:
        return {"kind": "binary", "distinct": distinct, "top3Ratio": top3,
                "ok": False,
                "hint": f"只有 {distinct} 个取值，属状态/档位信号，"
                        "离散群检测无意义；应做状态占比或序列分析"}
    if distinct <= dmax and top3 >= tr:
        return {"kind": "discrete", "distinct": distinct, "top3Ratio": top3,
                "ok": False,
                "hint": f"取值高度集中（{distinct} 个档位，前 3 档占 "
                        f"{top3:.0%}），离群法只会切掉长尾；"
                        "应做工况分段或档位占比分析"}
    return {"kind": "continuous", "distinct": distinct, "top3Ratio": top3,
            "ok": True, "hint": "分布形状可做离群检测"}


def pick_methods(spec: Optional[str]) -> List[str]:
    """解析 ``--methods``：``all`` / 逗号分隔 / ``None``（用配置顺序）。"""
    if not spec or spec.strip().lower() == "all":
        return default_methods()
    out: List[str] = []
    for part in str(spec).replace(";", ",").split(","):
        m = part.strip().lower()
        if not m:
            continue
        if m not in ALL_METHODS:
            raise ValueError(
                f"未知方法 {m!r}；可选：{', '.join(ALL_METHODS)}（或 all）")
        if m not in out:
            out.append(m)
    return out or default_methods()


def method_text(m: str) -> str:
    return _METHOD_TEXT.get(m, m)


# --------------------------------------------------------------------------
# 单方法执行：统一返回结构
# --------------------------------------------------------------------------
def _res(method: str, count: int, n: int, **extra: Any) -> Dict[str, Any]:
    return {
        "method": method,
        "methodText": method_text(method),
        "count": int(count),
        "n": int(n),
        "ratio": (float(count) / n) if n else None,
        "level": LEVEL_ANOMALY if count > 0 else LEVEL_OK,
        "structural": method in STRUCTURAL_METHODS,
        **extra,
    }


def _run_ewma(values: Sequence[float], alpha: float,
               threshold: float) -> Dict[str, Any]:
    """EWMA 残差离群：平滑值代表「当前基线」，残差超阈即偏离。"""
    sm = st.ewma(values, alpha=alpha)
    resid = [v - s for v, s in zip(values, sm) if s is not None]
    n = len(resid)
    if n < 4:
        return _res("ewma", 0, n, indices=[], detail="样本不足")
    sd = st.stdev(resid)
    if not sd:
        return _res("ewma", 0, n, indices=[], detail="残差标准差为 0")
    idx = [i for i, r in enumerate(resid) if abs(r / sd) >= threshold]
    return _res("ewma", len(idx), n, indices=idx,
                detail=f"alpha={alpha} threshold={threshold} 残差 sd={sd:.6g}")


def run_method(method: str, values: Sequence[float],
               ts: Sequence[int]) -> Dict[str, Any]:
    """跑单个方法，返回统一结构（``indices`` 指向 ``values`` 的下标）。"""
    a = cfg()["anomaly"]
    xs = [float(v) for v in values]
    n = len(xs)

    if method == "mad":
        blk = a.get("mad") or {}
        r = st.mad_outliers(xs, threshold=_num(blk, "threshold", 3.5))
        return _res("mad", r["count"], n, indices=r["indices"],
                    scores=r["scores"], center=r["median"], spread=r["mad"],
                    detail=f"median={st.fmt(r['median'])} MAD={st.fmt(r['mad'])}")

    if method == "iqr":
        blk = a.get("iqr") or {}
        r = st.iqr_outliers(xs, k=_num(blk, "k", 1.5))
        return _res("iqr", r["count"], n, indices=r["indices"],
                    values=r["values"], low=r["low_fence"], high=r["high_fence"],
                    detail=f"栅栏 [{st.fmt(r['low_fence'])}, {st.fmt(r['high_fence'])}]")

    if method == "rolling":
        blk = a.get("rolling") or {}
        r = st.rolling_residual_outliers(
            xs, window=int(_num(blk, "window", 20)),
            threshold=_num(blk, "threshold", 3.0))
        return _res("rolling", r["count"], n, indices=r["indices"],
                    detail=f"window={r['window']} threshold={r['threshold']}")

    if method == "zscore":
        blk = a.get("zscore") or {}
        r = st.zscore_outliers(xs, threshold=_num(blk, "threshold", 3.0))
        return _res("zscore", r["count"], n, indices=r["indices"],
                    scores=r["scores"],
                    detail=f"mean={st.fmt(r['mean'])} std={st.fmt(r['std'])}")

    if method == "change_point":
        blk = a.get("change_point") or {}
        r = st.change_point(xs, min_size=int(_num(blk, "min_size", 3)))
        # 统计显著 ≠ 工程上有意义。周期信号里前后半段的均值天然有一点差异，
        # Welch 式统计量在几千个样本下几乎总是"显著"。所以再加一道**实质门限**：
        # 均值变化量必须≥ materiality_sigma 倍标准差。
        sd = st.stdev(xs) or 0.0
        mat = materiality_sigma()
        delta = r.get("delta") or 0.0
        material = bool(sd) and abs(delta) >= mat * sd
        hit = bool(r.get("detected")) and material
        idx = [r["index"]] if hit and r.get("index") is not None else []
        return _res("change_point", len(idx), n, indices=idx,
                    at=idx[0] if idx else None,
                    atTime=(st_text(ts[idx[0]]) if idx and idx[0] < len(ts) else None),
                    detail=("before={} → after={} (Δ{}%，{}σ)".format(
                        st.fmt(r["before_mean"]), st.fmt(r["after_mean"]),
                        st.fmt((r["delta_pct"] or 0) * 100, 1),
                        st.fmt(abs(delta) / sd if sd else None, 2))
                        if hit else
                        ("统计显著但幅度不足 {}σ（Δ={}）".format(
                            st.fmt(mat, 2), st.fmt(delta))
                         if r.get("detected") else "无显著阶跃")),
                    score=r.get("score"), before=r.get("before_mean"),
                    after=r.get("after_mean"), delta=r.get("delta"),
                    deltaPct=r.get("delta_pct"), direction=r.get("direction"),
                    detected=bool(r.get("detected")), material=material,
                    materialitySigma=mat, step=hit)

    if method == "cusum":
        blk = a.get("cusum") or {}
        r = st.cusum(xs, k=_num(blk, "k", 0.5), h=_num(blk, "h", 5.0))
        alarms = r.get("alarms") or []
        idx = sorted({int(x["index"]) for x in alarms})
        return _res("cusum", len(idx), n, indices=idx, alarms=alarms,
                    detail=(f"{len(alarms)} 次告警（k={r and _num(blk, 'k', 0.5)} "
                            f"h={_num(blk, 'h', 5.0)}）"))

    if method == "ewma":
        blk = a.get("ewma") or {}
        r = _run_ewma(xs, _num(blk, "alpha", 0.3), _num(blk, "threshold", 3.0))
        r["n"] = n
        r["ratio"] = (r["count"] / n) if n else None
        return r

    raise ValueError(f"未知方法：{method}")


def st_text(ts_ms: Any) -> str:
    """毫秒时间戳 → ``YYYY-MM-DD HH:MM:SS``（UTC+8），时间戳非法时返回 dash。"""
    try:
        return db.ms_to_text(int(ts_ms)) or "—"
    except Exception:
        return "—"


# --------------------------------------------------------------------------
# 单 series 综合判定
# --------------------------------------------------------------------------
def analyze_values(values: Sequence[float], ts: Sequence[int], *,
                   methods: Optional[Sequence[str]] = None,
                   min_hit: Optional[int] = None,
                   point: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """对一条已取出的序列做多方法检测（不做取数，便于单测）。

    返回 ``{n, level, methods:[...], hitMethods, hitCount, hitRatio,
    anomalySamples, structural, reason, hint, summary}``。
    """
    ms = list(methods or default_methods())
    need = int(min_hit if min_hit is not None else min_methods_hit())
    xs = [float(v) for v in values]
    n = len(xs)
    out: Dict[str, Any] = {
        "n": n, "level": LEVEL_OK, "methods": [], "hitMethods": [],
        "voteMethods": [], "degradedMethods": [], "structuralMethods": [],
        "hitMethodCount": 0, "flagMethodCount": 0, "hitCount": 0,
        "hitRatio": None, "anomalySamples": 0, "structural": False,
        "step": False, "reason": "", "hint": "", "summary": {},
    }

    mn = min_samples()
    if n < mn:
        out.update(level=LEVEL_SKIP, reason="insufficient",
                   hint=f"样本 {n} < min_samples {mn}，不出统计结论")
        return out

    uniq = len(set(xs))
    if uniq <= 1:
        out.update(level=LEVEL_SKIP, reason="constant",
                   hint="窗口内取值恒定，波动类方法不适用")
        return out

    out["summary"] = st.summary(xs)

    # 分布形状守卫：二值/离散档位信号跑离群法只会得到假异常
    shape = shape_of(xs)
    out["shape"] = shape
    if not shape["ok"]:
        out.update(level=LEVEL_SKIP, reason=shape["kind"], hint=shape["hint"])
        return out

    cap = max_flag_ratio()
    for m in ms:
        try:
            r = run_method(m, xs, ts)
        except Exception as exc:                        # 单方法失败不拖垮整体
            r = _res(m, 0, n, indices=[], detail=f"执行失败：{exc}", error=str(exc))
        out["methods"].append(r)

    votes: List[str] = []
    for r in out["methods"]:
        if r["count"] <= 0:
            continue
        out["hitMethods"].append(r["method"])
        if r.get("structural"):
            out["structuralMethods"].append(r["method"])
            continue
        # 标记率过高 ⇒ 该方法在描述分布形状（偏态/多峰），不是在找离群点
        if r.get("ratio") is not None and r["ratio"] > cap:
            r["degraded"] = True
            r["degradedReason"] = (f"标记率 {r['ratio']:.1%} 超过上限 {cap:.0%}，"
                                   "疑似分布偏态/多峰，该方法不参与投票")
            out["degradedMethods"].append(r["method"])
            continue
        votes.append(r["method"])

    out["voteMethods"] = votes
    out["hitMethodCount"] = len(votes)
    out["flagMethodCount"] = len(out["hitMethods"])

    union = set()
    for r in out["methods"]:
        if r.get("structural") or r.get("degraded") or r["count"] <= 0:
            continue
        union.update(int(i) for i in (r.get("indices") or []))
    out["anomalySamples"] = len(union)
    out["hitCount"] = out["anomalySamples"]
    out["hitRatio"] = (out["anomalySamples"] / n) if n else None
    out["structural"] = bool(out["structuralMethods"])
    out["step"] = any(m == "change_point" for m in out["structuralMethods"])
    out["firstAnomalyTime"] = (
        st_text(ts[min(union)]) if union and min(union) < len(ts) else "")

    if out["hitMethodCount"] >= need:
        out["level"] = LEVEL_ANOMALY
        out["reason"] = "multi_method"
        out["hint"] = ("、".join(method_text(m) for m in votes) +
                       f" 一致报出偏离（{out['anomalySamples']} 个样本）")
    elif out["hitMethodCount"] > 0:
        out["level"] = LEVEL_WARN
        out["reason"] = "single_method"
        out["hint"] = (f"仅 {out['hitMethodCount']} 种方法命中（需 {need} 种），"
                       "属弱信号，需人工确认：" +
                       "、".join(method_text(m) for m in votes))
    elif out["step"]:
        out["level"] = LEVEL_WARN
        out["reason"] = "structural_shift"
        out["hint"] = ("检测到均值阶跃但无逐点离群：更像工况/水平漂移，"
                       "建议用分段或趋势分析确认")
    else:
        out["reason"] = "clean"
        out["hint"] = "各方法均未报偏离"

    extra: List[str] = []
    if out["degradedMethods"]:
        extra.append("已弃用投票：" + "、".join(
            f"{method_text(m)}（标记率过高）" for m in out["degradedMethods"]))
    if out["structuralMethods"] and out["level"] != LEVEL_WARN:
        extra.append("结构信号：" + "、".join(
            method_text(m) for m in out["structuralMethods"]))
    if extra:
        out["hint"] += "；" + "；".join(extra)

    # 大比例偏离几乎不可能是「离群」，多半是整体漂移/工况切换
    if out["hitRatio"] and out["hitRatio"] > 0.2 and out["level"] == LEVEL_ANOMALY:
        out["hint"] += ("；偏离样本占 {:.1%}，比例过高，先排查是否为工况切换"
                        "（看 change_point）而不是逐点离群".format(out["hitRatio"]))

    if point is not None:
        out["unit"] = cd.effective_unit(point).get("display")
        out["paramName"] = point.get("propertyName") or point.get("paramCode")
        # 时长类点位（循环时间/建压时间…）的超大值是停机累加，不是"异常循环"
        sm = out.get("summary") or {}
        med, mx = sm.get("median"), sm.get("max")
        if str(point.get("physicalQuantity") or "") == "duration" and med \
                and mx and mx > 5 * med:
            out["domainHint"] = (
                f"最大值 {st.fmt(mx)} 是中位数的 {mx / med:.0f} 倍；"
                "时长类寄存器在停机/待机时会继续累加，超大值通常是停机时长，"
                "不能直接当「异常循环」，须先按 takt 上限截断")
    return out


# --------------------------------------------------------------------------
# 取数 + 守卫
# --------------------------------------------------------------------------
def guard_reason(point: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """点位级前置守卫（来自数据字典）。可分析时返回 ``None``。"""
    g = cd.guard(point, min_samples=min_samples())
    if g.get("skip"):
        return g
    return None


def analyze_series(device: str, param: str,
                   ts_vals: Sequence[Tuple[int, float]], *,
                   methods: Optional[Sequence[str]] = None,
                   min_hit: Optional[int] = None) -> Dict[str, Any]:
    """对一条 series 的 ``[(ts, value)]`` 做检测，含字典守卫。"""
    point = cd.get_point(device, param) or {"deviceId": device, "paramCode": param}
    res: Dict[str, Any] = {
        "deviceId": device, "paramCode": param,
        "deviceName": point.get("deviceName") or "",
        "paramName": point.get("propertyName") or param,
        "valueMode": point.get("valueMode"),
        "dataType": point.get("dataType"),
        "rows": len(ts_vals),
    }
    g = guard_reason(point)
    if g is not None:
        res.update(level=LEVEL_SKIP, reason=g.get("code"), hint=g.get("reason") or "",
                   skipHint=g.get("hint") or "", hitMethodCount=0,
                   anomalySamples=0, hitRatio=None, hitMethods=[], n=len(ts_vals))
        return res
    if not ts_vals:
        res.update(level=LEVEL_SKIP, reason="no_data",
                   hint="窗口内无数据（注意本库只有 2026-08-01 一天）",
                   hitMethodCount=0, anomalySamples=0, hitRatio=None,
                   hitMethods=[], n=0)
        return res

    ts = [t for t, _ in ts_vals]
    vs = [v for _, v in ts_vals]
    a = analyze_values(vs, ts, methods=methods, min_hit=min_hit, point=point)
    res.update(a)
    return res


def scan(*, devices: Optional[Sequence[str]] = None,
         params: Optional[Sequence[str]] = None,
         start: Optional[str] = None, stop: Optional[str] = None,
         methods: Optional[Sequence[str]] = None,
         min_hit: Optional[int] = None,
         trim_freeze: bool = True,
         cl=None) -> Dict[str, Any]:
    """批量扫描：一次取数，逐 series 判定。

    返回 ``{window, results:[...], stats:{...}, freeze:{...}}``。
    注意 ``stats.skipped`` 里的点位**不是**「正常」，必须单独汇报。

    ``trim_freeze=True``（默认）会先裁掉开头的冻结前缀并跳过解冻缓冲：
    采集链路停摆期间的常数样本既不是正常也不是异常，解冻那一跳更不是工艺
    变化，留在样本里会把「链路恢复」报成「设备异常」。
    """
    with db._conn(cl) as c:
        s, e = db.resolve_range(c, start, stop)
        data = db.fetch_many(s, e, devices=devices, params=params, cl=c)

    freeze_info: Dict[str, Any] = {"trimmed": False}
    if trim_freeze and cc_prep is not None:
        data, freeze_info = cc_prep.trim(data)

    results: List[Dict[str, Any]] = []
    # 字典里有、但库内没数据（或全被拒收）的点位也要显式列出，不能静默丢掉
    dev_set = {db.check_device(d) for d in (devices or []) if d}
    par_set = {db.check_param(p) for p in (params or []) if p}
    wanted = [p for p in cd.iter_points()
              if (not dev_set or p.get("deviceId") in dev_set)
              and (not par_set or p.get("paramCode") in par_set)]
    for (dev, par), ts_vals in sorted(data.items()):
        results.append(analyze_series(dev, par, ts_vals,
                                     methods=methods, min_hit=min_hit))

    # 只筛了点位但库里没有 → 明确报出来
    for p in wanted:
        key = (p.get("deviceId"), p.get("paramCode"))
        if key not in data:
            results.append({
                "deviceId": key[0], "paramCode": key[1],
                "deviceName": p.get("deviceName") or "",
                "paramName": p.get("propertyName") or key[1],
                "valueMode": p.get("valueMode"), "dataType": p.get("dataType"),
                "rows": 0, "n": 0, "level": LEVEL_SKIP, "reason": "not_ingested",
                "hint": "字典中存在但时序库无数据（可能全部被拒收，见 equipment_ts_reject）",
                "hitMethodCount": 0, "anomalySamples": 0, "hitRatio": None,
                "hitMethods": [],
            })

    stats = {
        "series": len(results),
        "analyzed": sum(1 for r in results if r["level"] in (LEVEL_OK, LEVEL_WARN,
                                                             LEVEL_ANOMALY)),
        "anomaly": sum(1 for r in results if r["level"] == LEVEL_ANOMALY),
        "warn": sum(1 for r in results if r["level"] == LEVEL_WARN),
        "ok": sum(1 for r in results if r["level"] == LEVEL_OK),
        "skipped": sum(1 for r in results if r["level"] == LEVEL_SKIP),
        "skipReasons": {},
    }
    for r in results:
        if r["level"] == LEVEL_SKIP:
            k = str(r.get("reason") or "unknown")
            stats["skipReasons"][k] = stats["skipReasons"].get(k, 0) + 1

    return {"window": {"start": s, "stop": e}, "results": results,
            "stats": stats, "freeze": freeze_info}


# --------------------------------------------------------------------------
# 汇总文本
# --------------------------------------------------------------------------
def verdict_line(stats: Dict[str, Any]) -> str:
    """一句话结论。**没有任何可分析序列时不得说「无异常」**。"""
    if stats.get("analyzed", 0) == 0:
        return "没有可分析的点位（全部被跳过），不能给出「无异常」结论。"
    if stats.get("anomaly", 0) == 0 and stats.get("warn", 0) == 0:
        extra = ""
        if stats.get("skipped"):
            extra = f"；另有 {stats['skipped']} 条 series 被跳过，未纳入判断。"
        return f"{stats['analyzed']} 条 series 未发现偏离{extra}"
    parts = []
    if stats.get("anomaly"):
        parts.append(f"{stats['anomaly']} 条异常")
    if stats.get("warn"):
        parts.append(f"{stats['warn']} 条弱信号")
    if stats.get("skipped"):
        parts.append(f"{stats['skipped']} 条跳过")
    return "，".join(parts) + "。"
