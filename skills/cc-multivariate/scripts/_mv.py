# -*- coding: utf-8 -*-
"""``cc-multivariate`` 的公共内核：多变量联合失控、Hotelling T²、MYT 贡献分解。

为什么需要它：单点位 SPC 会漏掉"每个参数都在范围内、但组合起来不合法"的失控。
压铸的工艺参数之间强相关（压射速度 ↔ 切换点 ↔ 增压压力），只盯单变量的
`cc-spc` 会系统性漏报。

三个关键技术选择：

1. **协方差必须收缩**。p 接近样本量时样本协方差接近奇异，求逆会放大噪声，
   T² 会出现天文数字。用 ``Σ(λ) = (1−λ)Σ + λ·diag(Σ)``，λ 来自
   ``conf/cc_thresholds.json`` 的 ``multivariate.shrinkage_lambda``。
2. **UCL 用卡方近似**。``χ²(p, α)`` 用 Wilson–Hilferty 展开，纯标准库：
   ``χ² ≈ p·(1 − 2/(9p) + z_α·sqrt(2/(9p)))³``。
3. **对齐用最近邻，不用 60 s 分桶**。分桶会把 3 s 采样的点和 60 s 采样的点
   强行塞进同一个桶再平均，等于人为抹平了要检测的东西。最近邻规则与
   ``cc_rca`` 的 ``align_nn`` 完全一致（左右各一个 + 自身，取最近，超出 tol 丢弃），
   区别只是本模块保留时间戳。``--selftest`` 会逐值比对两者是否完全一致。

生成矩阵时**不做任何插值**：某个参数在该时刻没有落在 tol 内的观测，整行丢弃。
丢了多少行、每个参数命中率多少，都会如实输出。
"""

from __future__ import annotations

import bisect
import math
import sys
from datetime import timedelta, timezone, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-rca" / "scripts",
           _HERE.parents[1] / "cc-data-quality" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_dict as cd          # noqa: E402
import cc_stats as st         # noqa: E402
import _rca                   # noqa: E402

TZ = timezone(timedelta(hours=8))


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def mv_cfg() -> Dict[str, Any]:
    return cd.thresholds().get("multivariate") or {}


def shrinkage_lambda() -> float:
    v = mv_cfg().get("shrinkage_lambda")
    lam = float(v) if v is not None else 0.10
    return min(max(lam, 0.0), 1.0)


def train_min() -> int:
    v = mv_cfg().get("train_min")
    return int(v) if v is not None else 30


def ucl_alpha() -> float:
    v = mv_cfg().get("ucl_alpha")
    return float(v) if v is not None else 0.01


def contrib_top_n() -> int:
    v = mv_cfg().get("contrib_top_n")
    return int(v) if v is not None else 5


def align_tol_sec() -> float:
    """最近邻对齐容差（秒）。默认 30 s = 60 s 采样间隔的一半。

    取 5 s 会让 890 行的锚点只对齐出 103 行（11.6 %）——本站多数点位是 60 s
    采样，5 s 内几乎不可能撞上锚点的 3 s/59 s 观测。取半周期既能用上几乎全部
    锚点行，又不会把相隔一整个采样周期的两个值配成一对。
    """
    v = mv_cfg().get("align_tol_sec")
    return float(v) if v is not None else 30.0


def train_frac() -> float:
    v = mv_cfg().get("train_frac")
    f = float(v) if v is not None else 0.5
    return min(max(f, 0.2), 0.9)


def collinear_r() -> float:
    """|r| 超过这个值就视为完全共线，剔除后一个。"""
    v = mv_cfg().get("collinear_r")
    return float(v) if v is not None else 0.999


# ---------------------------------------------------------------------------
# 变量组
# ---------------------------------------------------------------------------
def _auto_params(device_id: str) -> List[str]:
    """设备的**可统计**点位（走 cc_dict 的 guard，跳过常量/哨兵/样本不足的）。"""
    pts = cd.find_points(device_id=device_id, usable_only=True) or []
    return sorted({str(p.get("paramCode")) for p in pts if p.get("paramCode")})


def groups(refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """变量组。配置里显式声明的优先；声明过的设备不再自动再组一次。

    否则同一台设备会同时以 deviceId（自动组）和配置名（声明组）出现两次，
    同一个 T² 被算两遍，排名和相关性也重复。
    """
    out: Dict[str, Dict[str, Any]] = {}
    covered: set = set()
    for name, g in (mv_cfg().get("groups") or {}).items():
        if not isinstance(g, dict):
            continue
        dev = str(g.get("device") or "")
        pars = [str(p) for p in (g.get("params") or [])] or _auto_params(dev)
        out[str(name)] = {
            "name": str(name),
            "label": str(g.get("label") or name),
            "device": dev,
            "params": pars,
            "declared": True,
            "note": str(g.get("note") or "配置声明组"),
        }
        covered.add(dev)
    for dev in cd.all_devices():
        dev_id = str(dev.get("deviceId") or dev.get("id") or "")
        if not dev_id or dev_id in covered:
            continue
        pars = _auto_params(dev_id)
        if len(pars) < 2:
            continue
        out[dev_id] = {
            "name": dev_id,
            "label": str(dev.get("deviceName") or dev.get("name") or dev_id),
            "device": dev_id,
            "params": pars,
            "declared": False,
            "note": "自动组：该设备全部可统计点位",
        }
    return out


def resolve_group(name: Optional[str] = None) -> Dict[str, Any]:
    if isinstance(name, dict):
        return name
    gs = groups()
    if name and name in gs:
        g = dict(gs[name])
    elif name:
        hit = next((g for g in gs.values() if g["device"] == name), None)
        if not hit:
            raise KeyError(f"未找到变量组 {name!r}；可用：{sorted(gs)}")
        g = dict(hit)
    else:
        if not gs:
            raise KeyError("没有任何可用变量组")
        key = max(gs, key=lambda k: len(gs[k]["params"]))
        g = dict(gs[key])
    if len(g["params"]) < 2:
        raise ValueError(f"变量组 {g['name']!r} 只有 {len(g['params'])} 个参数，"
                         "多变量分析至少要 2 个")
    return g


# ---------------------------------------------------------------------------
# 取数与对齐
# ---------------------------------------------------------------------------
def _nearest_idx(bt: Sequence[int], t: int, tol_ms: int) -> Optional[int]:
    """与 ``cc_rca.align_nn`` 完全相同的选择规则：左右各一 + 自身，取最近。"""
    i = bisect.bisect_left(bt, t)
    best: Optional[Tuple[int, int]] = None
    for j in (i - 1, i, i + 1):
        if 0 <= j < len(bt):
            d = abs(bt[j] - t)
            if d <= tol_ms and (best is None or d < best[0]):
                best = (d, j)
    return best[1] if best else None


def _selftest_align(xs: Sequence[Tuple[int, float]],
                    ys: Sequence[Tuple[int, float]], tol_s: float) -> bool:
    """逐值比对 ``_nearest_idx`` 与 ``cc_rca.align_nn``：必须完全一致。"""
    a = sorted(xs, key=lambda kv: kv[0])
    b = sorted(ys, key=lambda kv: kv[0])
    bt = [t for t, _ in b]
    tol = int(tol_s * 1000)
    mine = [(v, b[j][1]) for t, v in a if (j := _nearest_idx(bt, t, tol)) is not None]
    theirs = list(zip(*_rca.align_nn(xs, ys, tol_s=tol_s))) if xs and ys else []
    if len(mine) != len(theirs):
        return False
    return all(abs(m[0] - t[0]) < 1e-9 and abs(m[1] - t[1]) < 1e-9
               for m, t in zip(mine, theirs))


def load_group(group: Dict[str, Any], start: Optional[str], stop: Optional[str], *,
               trim_freeze: bool = True, cl=None) -> Dict[str, Any]:
    """取整组序列并对齐成观测矩阵。返回含 ``columns`` / ``rows`` / ``align`` 的字典。"""
    dev = group["device"]
    pars: List[str] = list(group["params"])
    pairs = [(dev, p) for p in pars]
    series, finfo = _rca.load_window(pairs, start, stop, cl=cl, trim_freeze=trim_freeze)
    keep: List[str] = []
    dropped: List[Dict[str, Any]] = []
    for p in pars:
        n = len(series.get((dev, p)) or [])
        if n < train_min():
            dropped.append({"param": p, "rows": n,
                            "reason": f"样本 {n} < train_min {train_min()}"})
        else:
            keep.append(p)
    if len(keep) < 2:
        raise ValueError(f"变量组 {group['name']!r} 可用参数不足 2 个：{dropped}")

    # 锚点 = 样本最少的那条（约束最强），其余按最近邻对齐到锚点时间轴
    anchor = min(keep, key=lambda p: len(series[(dev, p)]))
    a_series = sorted(series[(dev, anchor)], key=lambda kv: kv[0])
    tol = align_tol_sec()
    th = {}
    for p in keep:
        if p == anchor:
            continue
        s = sorted(series[(dev, p)], key=lambda kv: kv[0])
        th[p] = ([t for t, _ in s], [v for _, v in s])

    cols = [anchor] + [p for p in keep if p != anchor]
    rows: List[Tuple[int, List[float]]] = []
    hit = {p: 0 for p in keep}
    for t, v in a_series:
        vals = [float(v)]
        ok = True
        for p in cols[1:]:
            tl, vl = th[p]
            j = _nearest_idx(tl, t, int(tol * 1000))
            if j is None:
                ok = False
                break
            vals.append(float(vl[j]))
            hit[p] += 1
        if ok:
            hit[anchor] += 1
            rows.append((t, vals))

    raw_cols = list(cols)
    if len(cols) < 2:
        raise ValueError(f"变量组 {group['name']!r} 对齐后不足 2 个参数：{dropped}")

    return {
        "group": group["name"], "label": group.get("label"),
        "device": dev, "columns": cols, "anchor": anchor,
        "rows": rows, "dropped": dropped,
        "align": {"tolSec": tol,
                  "anchorRows": len(a_series),
                  "alignedRows": len(rows),
                  "keepRatio": st.safe_div(len(rows), len(a_series)),
                  "hit": hit},
        "freeze": finfo,
        "note": (f"锚点 {anchor} 共 {len(a_series)} 行，对齐后 {len(rows)} 行；"
                 "不插值，任一参数在 ±%.0f s 内无观测则整行丢弃" % tol),
    }


# ---------------------------------------------------------------------------
# 线性代数（纯标准库）
# ---------------------------------------------------------------------------
def inverse(a: List[List[float]]) -> List[List[float]]:
    """Gauss–Jordan 求逆（部分主元）。奇异时抛 ``ValueError``。"""
    n = len(a)
    m = [list(map(float, a[i])) + [1.0 if i == j else 0.0 for j in range(n)]
         for i in range(n)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            raise ValueError(
                f"矩阵奇异（第 {c} 列主元≈ 0）：该列方差为 0 或与已保留列完全共线。"
                "请先剔除恒定/重复点位，或调低 multivariate.collinear_r")
        if p != c:
            m[c], m[p] = m[p], m[c]
        piv = m[c][c]
        m[c] = [x / piv for x in m[c]]
        for r in range(n):
            if r == c:
                continue
            f = m[r][c]
            if f:
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [row[n:] for row in m]


def _prune(cols: List[str], mat: List[List[float]]) -> Tuple[List[int], List[Dict[str, Any]]]:
    """找出必须剔除的列（恒定 / 完全共线）。Σ 奇异会让 T² 直接崩掉。

    实测两个真实案例，都只能靠这一步解决：

    * 加工中心 ``FEED_OVERRIDE`` 与 ``SPINDLE_OVERRIDE`` 逐点相等（均值 99.930459、
      标准差 2.63706331 完全一致）——协方差子矩阵行列式为 0；
    * 同一组参数在**训练段内**可能恒定不变（比如前半天倍率一直是 100 %，
      后半天才出现掉到 0 的点）。所以只按全量数据判方差是不够的，
      必须用真正参与拟合的那一段来判。
    """
    if not mat:
        return list(range(len(cols))), []
    thr = collinear_r()
    keep: List[int] = []
    dropped: List[Dict[str, Any]] = []
    for j in range(len(cols)):
        xs = [r[j] for r in mat]
        if not st.stdev(xs):
            dropped.append({"param": cols[j], "stage": "prune",
                            "reason": "训练段内恒定不变（方差为 0），对 T² 无贡献且使 Σ 奇异"})
            continue
        dup = None
        for k in keep:
            r = st.pearson([row[k] for row in mat], xs)
            if r is not None and abs(r) >= thr:
                dup = (cols[k], r)
                break
        if dup:
            dropped.append({"param": cols[j], "stage": "prune",
                            "reason": f"与 {dup[0]} 完全共线（r = {dup[1]:+.4f}），保留前者"})
            continue
        keep.append(j)
    return keep, dropped


def covariance(rows: Sequence[Sequence[float]], *, lam: Optional[float] = None) -> Dict[str, Any]:
    """样本协方差（ddof=1）+ 对角收缩。"""
    n = len(rows)
    p = len(rows[0]) if n else 0
    if n < 2 or p < 1:
        raise ValueError("协方差需要至少 2 行 1 列")
    mean = [sum(r[j] for r in rows) / n for j in range(p)]
    cov = [[0.0] * p for _ in range(p)]
    for r in rows:
        d = [r[j] - mean[j] for j in range(p)]
        for i in range(p):
            di = d[i]
            for j in range(i, p):
                cov[i][j] += di * d[j]
    for i in range(p):
        for j in range(i, p):
            v = cov[i][j] / (n - 1)
            cov[i][j] = v
            cov[j][i] = v
    lamv = shrinkage_lambda() if lam is None else min(max(float(lam), 0.0), 1.0)
    if lamv > 0:
        # 对角保持不变、只压缩非对角项——这是「向对角阵收缩」的标准定义。
        # 注意它救不了**完全共线**的两列（那两列的协方差子矩阵无论怎么压缩仍奇异），
        # 共线必须先由 _prune() 在拟合前剔除。
        for i in range(p):
            for j in range(p):
                if i != j:
                    cov[i][j] = (1 - lamv) * cov[i][j]
    sd = [math.sqrt(cov[i][i]) if cov[i][i] > 0 else 0.0 for i in range(p)]
    return {"mean": mean, "cov": cov, "sd": sd, "n": n, "p": p, "lambda": lamv}


def fit(rows: Sequence[Sequence[float]], *, lam: Optional[float] = None) -> Dict[str, Any]:
    """拟合 T² 所需的全部量：均值、收缩协方差、逆阵。"""
    base = covariance(rows, lam=lam)
    base["inv"] = inverse(base["cov"])
    base["note"] = (f"p={base['p']}，n={base['n']}，λ={base['lambda']}；"
                    "协方差按 (1−λ)Σ+λ·diag(Σ) 收缩以避免求逆爆炸")
    return base


def t2_one(x: Sequence[float], m: Dict[str, Any]) -> float:
    """单个观测的 Hotelling T²。"""
    mean, inv = m["mean"], m["inv"]
    p = m["p"]
    d = [float(x[j]) - mean[j] for j in range(p)]
    s = 0.0
    for i in range(p):
        di = d[i]
        if di == 0.0:
            continue
        row = inv[i]
        s += di * sum(row[j] * d[j] for j in range(p))
    return max(0.0, s)


def chi2_quantile(p: int, alpha: float) -> float:
    """Wilson–Hilferty 近似：``χ²(p,α) ≈ p(1 − 2/(9p) + z_α·sqrt(2/(9p)))³``。"""
    z = _norm_ppf(1.0 - alpha)
    a = 2.0 / (9.0 * p)
    return p * (1.0 - a + z * math.sqrt(a)) ** 3


def _norm_ppf(q: float) -> float:
    """标准正态分位（Acklam 有理逼近，绝对误差 < 1.15e-9）。"""
    if not 0.0 < q < 1.0:
        raise ValueError("q 必须在 (0,1)")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    pl = 0.02425
    if q < pl:
        t = math.sqrt(-2 * math.log(q))
        return (((((c[0] * t + c[1]) * t + c[2]) * t + c[3]) * t + c[4]) * t + c[5]) / \
               ((((d[0] * t + d[1]) * t + d[2]) * t + d[3]) * t + 1)
    if q > 1 - pl:
        t = math.sqrt(-2 * math.log(1 - q))
        return -(((((c[0] * t + c[1]) * t + c[2]) * t + c[3]) * t + c[4]) * t + c[5]) / \
                ((((d[0] * t + d[1]) * t + d[2]) * t + d[3]) * t + 1)
    t = q - 0.5
    r = t * t
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * t / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


# ---------------------------------------------------------------------------
# MYT 贡献分解
# ---------------------------------------------------------------------------
def contributions(x: Sequence[float], m: Dict[str, Any]) -> List[Dict[str, Any]]:
    """MYT 分解：``d_j = (x_j − x̄_j) · (Σ⁻¹(x − x̄))_j``，满足 ``Σd_j = T²``。"""
    mean, inv, p = m["mean"], m["inv"], m["p"]
    d = [float(x[j]) - mean[j] for j in range(p)]
    g = [sum(inv[i][j] * d[j] for j in range(p)) for i in range(p)]
    items = []
    for j in range(p):
        cj = d[j] * g[j]
        sd = m["sd"][j]
        items.append({
            "index": j,
            "contribution": cj,
            "z": (d[j] / sd) if sd else None,
            "delta": d[j],
            "direction": "偏高" if d[j] > 0 else ("偏低" if d[j] < 0 else "持平"),
        })
    total = sum(i["contribution"] for i in items)
    for i in items:
        i["share"] = st.safe_div(i["contribution"], total) if total else None
    return items


# ---------------------------------------------------------------------------
# 画像
# ---------------------------------------------------------------------------
def _fit_profile(group: Optional[str] = None, start: Optional[str] = None,
                 stop: Optional[str] = None, *, trim_freeze: bool = True,
                 cl=None) -> Dict[str, Any]:
    """取数 → 对齐 → 拟合 → 逐点 T²。``profile()`` 与 ``contrib_detail()`` 共用。

    抽出来不只是省一次取数：两处各算一次 ``n_train`` 一旦参数不同，就会用两个
    不同的模型解释同一批数据，结论互相矛盾且无法察觉。
    """
    g = resolve_group(group)
    data = load_group(g, start, stop, trim_freeze=trim_freeze, cl=cl)
    rows = data["rows"]
    if len(rows) < max(train_min(), 3):
        raise ValueError(f"对齐后只有 {len(rows)} 行，少于 train_min={train_min()}")
    cols_all: List[str] = data["columns"]
    mat_all = [r[1] for r in rows]
    n_train = max(train_min(), int(len(mat_all) * train_frac()))
    n_train = min(n_train, len(mat_all) - 1)
    keep_idx, pruned = _prune(cols_all, mat_all[:n_train])
    cols = [cols_all[j] for j in keep_idx]
    if len(cols) < 2:
        raise ValueError(f"变量组 {g['name']!r} 剔除恒定/共线列后不足 2 个：{pruned}")
    mat = [[r[j] for j in keep_idx] for r in mat_all]
    model = fit(mat[:n_train])
    ucl = chi2_quantile(model["p"], ucl_alpha())
    series: List[Dict[str, Any]] = []
    for i, (t, _raw) in enumerate(rows):
        v = t2_one(mat[i], model)
        series.append({"idx": i, "ms": t, "t2": v, "ucl": ucl, "out": v > ucl})
    return {"group": g, "data": data, "cols": cols, "rows": rows, "mat": mat,
            "nTrain": n_train, "model": model, "ucl": ucl, "series": series,
            "pruned": pruned, "dropped": list(data["dropped"]) + pruned}


def profile(group: Optional[str] = None, start: Optional[str] = None,
            stop: Optional[str] = None, *, trim_freeze: bool = True,
            cl=None) -> Dict[str, Any]:
    """一个变量组的 T² 画像：训练段拟合、全段监控。"""
    ctx = _fit_profile(group, start, stop, trim_freeze=trim_freeze, cl=cl)
    g, data, rows, mat = ctx["group"], ctx["data"], ctx["rows"], ctx["mat"]
    model, ucl, series = ctx["model"], ctx["ucl"], ctx["series"]
    cols: List[str] = ctx["cols"]
    outs = [s for s in series if s["out"]]
    worst_i = max(range(len(series)), key=lambda k: series[k]["t2"]) if series else None
    worst = series[worst_i] if worst_i is not None else None
    top: List[Dict[str, Any]] = []
    if worst_i is not None:
        # 按 share（占 T² 的比例）排序，而不是按贡献量绝对值：实测 T² 峰值到过
        # 1.8e6，绝对贡献量根本不可直读，比例才是能讲出口的东西。
        top = sorted(contributions(mat[worst_i], model),
                     key=lambda c: -(c["share"] or 0.0))[:contrib_top_n()]
        for c in top:
            c["param"] = cols[c["index"]]
    return {
        "group": g["name"], "label": g.get("label"), "device": g["device"],
        "columns": cols, "p": model["p"],
        "n": len(rows), "nTrain": ctx["nTrain"],
        "lambda": model["lambda"],
        "alpha": ucl_alpha(), "ucl": ucl,
        "mean": model["mean"], "sd": model["sd"],
        "series": series,
        "outCount": len(outs),
        "outRate": st.safe_div(len(outs), len(series)),
        "maxT2": worst["t2"] if worst else None,
        "maxAt": _ts(worst["ms"]) if worst else None,
        "worstIdx": worst_i,
        "topContrib": top,
        "align": data["align"], "anchor": data["anchor"],
        "dropped": ctx["dropped"],
        "freeze": data["freeze"], "note": data["note"],
        "confidence": "low",
        "caveat": ("可统计点位之间存在强自相关（实测自相关 0.611–0.979），"
                   "T² 的独立同分布假设不成立；UCL 只能当参考线，不能当红线"),
    }


def contrib_detail(group: Optional[str] = None, start: Optional[str] = None,
                   stop: Optional[str] = None, *, top: Optional[int] = None,
                   cl=None) -> Dict[str, Any]:
    """失控时刻的变量贡献汇总（每个参数在所有失控点的贡献之和）。"""
    ctx = _fit_profile(group, start, stop, cl=cl)
    cols: List[str] = ctx["cols"]
    model, mat = ctx["model"], ctx["mat"]
    out_pts = [s for s in ctx["series"] if s["out"]]
    agg: Dict[str, Dict[str, Any]] = {
        p: {"param": p, "contribution": 0.0, "shareSum": 0.0, "count": 0,
            "z": [], "direction": {}} for p in cols}
    for s in out_pts:
        for c in contributions(mat[s["idx"]], model):
            a = agg[cols[c["index"]]]
            a["contribution"] += c["contribution"]
            a["shareSum"] += c["share"] or 0.0
            a["count"] += 1
            if c["z"] is not None:
                a["z"].append(c["z"])
            a["direction"][c["direction"]] = \
                a["direction"].get(c["direction"], 0) + 1
    items: List[Dict[str, Any]] = []
    for v in agg.values():
        mz = st.mean(v["z"]) if v["z"] else None
        # 方向必须以「平均标准化偏差」的符号为准。用逐点方向的众数会得出自相矛盾的
        # 结论：PW_T_CYC 逐点众数是「偏低」，可它的平均偏差是 +6.49σ（右尾拖长）。
        if mz is None:
            direction = "—"
        else:
            direction = "偏高" if mz > 0 else ("偏低" if mz < 0 else "持平")
        n_all = max(sum(v["direction"].values()), 1)
        n_opp = n_all - max(v["direction"].values() or [0])
        items.append({
            "param": v["param"], "contribution": v["contribution"],
            "meanShare": st.safe_div(v["shareSum"], v["count"]),
            "count": v["count"],
            "meanZ": mz,
            "direction": direction,
            # 只有少数派占到 20 % 以上才算「方向不固定」，否则一律以平均偏差的符号为准
            "mixed": st.safe_div(n_opp, n_all) >= 0.2,
        })
    items.sort(key=lambda r: -(r["meanShare"] or 0.0))
    return {
        "group": ctx["group"]["name"], "label": ctx["group"].get("label"),
        "device": ctx["group"]["device"],
        "columns": cols,
        "n": len(mat), "nTrain": ctx["nTrain"], "ucl": ctx["ucl"],
        "lambda": model["lambda"], "p": model["p"],
        "outCount": len(out_pts),
        "outRate": st.safe_div(len(out_pts), len(mat)),
        "items": items[:top] if top else items,
        "caveat": ("贡献量之和等于 ΣT²，是**相关性贡献**而不是因果贡献；"
                   "两个高度相关的参数会互相分摊，不能据此断定是哪一个坏了"),
        "confidence": "low",
    }


def correlate(group: Optional[str] = None, start: Optional[str] = None,
              stop: Optional[str] = None, *, min_abs: float = 0.5,
              cl=None) -> Dict[str, Any]:
    """组内两两 Pearson 相关（对齐之后算，与单变量独立算的结果会不一样）。"""
    g = resolve_group(group)
    data = load_group(g, start, stop, cl=cl)
    cols = data["columns"]
    mat = [r[1] for r in data["rows"]]
    n = len(mat)
    pairs = []
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            xs = [r[i] for r in mat]
            ys = [r[j] for r in mat]
            r = st.pearson(xs, ys)
            pairs.append({"a": cols[i], "b": cols[j], "r": r,
                          "abs": abs(r) if r is not None else None})
    pairs.sort(key=lambda p: -(p["abs"] or 0))
    strong = [p for p in pairs if (p["abs"] or 0) >= min_abs]
    return {
        "group": g["name"], "device": g["device"], "n": n, "p": len(cols),
        "pairs": pairs, "strong": strong, "minAbs": min_abs,
        "note": f"对齐后 {n} 行；|r| ≥ {min_abs} 的共 {len(strong)} 对",
        "confidence": "low",
        "caveat": "相关不是因果；只用来解释为什么多变量 T² 与单变量 SPC 的结论会不同",
    }


# ---------------------------------------------------------------------------
def _ts(ms: int) -> str:
    return datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%m-%d %H:%M:%S")
