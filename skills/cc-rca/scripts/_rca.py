"""压铸工艺参数根因分析（RCA）核心库。

设计原则
--------
1. **只做「工艺参数级」根因**。库里没有运行状态、没有报警码、没有 NG 计数，
   因此不能断言"某阀坏了"，只能断言"参数 A 的变化在时间与方向上解释了参数 B 的偏离"。
2. **因果必须落在物理链上**。候选原因只从 `CHAIN` 里目标点位的上游取，
   不做"两两全连"的伪相关挖掘。
3. **历史频次缺失就降级**。只有一天数据时 `historical_frequency` 不可得，
   分数按可用因子重归一，并且**不授予 A 级**。
4. **相邻不等于因果**。相关系数只在「时间对齐 + 方向符合机理 + 链路完整」同时成立时
   才计分，单独一项高不算证据。

对外主要接口
------------
``chain_rows()``            物理链一览（层级 / 参数 / 角色）
``upstream_of(param)``      模板链上某点位的上游候选
``describe_point(param)``   点位在链上的描述
``link(src, dst)``          两参数之间的机理边（sign / rationale）
``bucketize(series)``       按 60 s 桶取均值，解决多采样率对齐
``pair_stats(a, b)``        对齐样本数 / 同时相关 / 最佳滞后相关
``score_hypothesis(...)``   六因子可信度打分（权重归一）
``grade_of(score)``         可信度等级 A/B/C/D
``scope_note()``            适用范围声明
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))
sys.path.insert(0, str(_HERE.parents[1] / "cc-anomaly-detection" / "scripts"))

import cc_dict as cd          # noqa: E402
import cc_stats as st         # noqa: E402
import cc_db as db            # noqa: E402
import _anom as anom          # noqa: E402


# --------------------------------------------------------------------------
# 一、物理链（L1 → L5）
# --------------------------------------------------------------------------
# layer 语义：
#   L1 能源/储能   蓄能器与增压器提供全部压射能量
#   L2 压射运动    冲头速度、行程、速度压力切换点
#   L3 充型        金属过内浇口速度（真正决定充型模式）
#   L4 增压/凝固   增压压力与锁模力决定补缩与飞边
#   L5 产出        料饼厚度、建压时间、循环时间
#
# role 语义：
#   energy     能量供给
#   drive      运动执行
#   fill       充型结果
#   intensify  增压/锁模
#   outcome    产出与节拍
CHAIN: List[Dict[str, Any]] = [
    {"layer": "L1", "layerName": "能源/储能", "param": "AT_P_NACC_A1",
     "name": "蓄能器压力", "role": "energy",
     "why": "蓄能器是压射缸的唯一能量源，压力不足会直接压低冲头速度与增压压力"},
    {"layer": "L1", "layerName": "能源/储能", "param": "AT_P_NMUL_A",
     "name": "增压器压力", "role": "energy",
     "why": "增压器压力决定最终金属压力，是增压阶段的上游输入"},

    {"layer": "L2", "layerName": "压射运动", "param": "PW_V_CF",
     "name": "压射冲头速度", "role": "drive",
     "why": "冲头速度由蓄能器供能经压射阀实现，是充型速度的直接来源"},
    {"layer": "L2", "layerName": "压射运动", "param": "RE_S_I_A",
     "name": "压射冲头位置", "role": "drive",
     "why": "冲头位置反映压射行程进度，决定料饼剩余厚度"},
    {"layer": "L2", "layerName": "压射运动", "param": "PW_S_PRE",
     "name": "压缩行程", "role": "drive",
     "why": "压缩行程与冲头位置共同决定料饼厚度"},
    {"layer": "L2", "layerName": "压射运动", "param": "RE_S_TRVP_I",
     "name": "速度压力控制切换点 s Tr v>p", "role": "drive",
     "why": "v/p 切换点提前或滞后会改变充型末端与增压起始时刻"},

    {"layer": "L3", "layerName": "充型", "param": "PW_V_MA_I",
     "name": "金属过内浇口速度", "role": "fill",
     "why": "内浇口速度 = 冲头速度 × 面积比，是充型模式（雾化/卷气）的决定量"},

    {"layer": "L4", "layerName": "增压/凝固", "param": "PW_P_IMMAX",
     "name": "增压阶段最大金属压力", "role": "intensify",
     "why": "增压峰值压力决定补缩效果，上游是增压器压力"},
    {"layer": "L4", "layerName": "增压/凝固", "param": "PW_P_IMR0",
     "name": "tR0 结束时的金属压力", "role": "intensify",
     "why": "tR0 时刻的金属压力反映增压建立是否及时"},
    {"layer": "L4", "layerName": "增压/凝固", "param": "PW_F_LCTR",
     "name": "锁模力", "role": "intensify",
     "why": "锁模力需与胀模力匹配，增压压力异常会改变胀模力"},

    {"layer": "L5", "layerName": "产出", "param": "PW_L_B",
     "name": "料饼厚度", "role": "outcome",
     "why": "料饼厚度是压射行程的最终产出，由冲头位置/压缩行程决定"},
    {"layer": "L5", "layerName": "产出", "param": "PW_T_SUM",
     "name": "总建压时间", "role": "outcome",
     "why": "总建压时间反映增压建立速度，受增压器压力影响"},
    {"layer": "L5", "layerName": "产出", "param": "PW_T_CYC",
     "name": "循环时间", "role": "outcome",
     "why": "循环时间是全流程节拍，含停机累加，只在正向可比范围内有用"},
]

# 机理边：src → dst。sign 为期望的相关系数符号：
#   "+" 同向   "-" 反向   "?" 机理存在但方向不定（不参与方向评分）
# weight 表示机理强度（1.0 直接机理，0.6 间接机理，0.3 弱/存疑）
# rMeasured 是 2026-08-01 **裁掉冻结前缀后**（09:56 之后，见 cc-data-quality C13）
# 逐模对齐（tol=2 s）实测的 Pearson r，
# **用于自我校验**：符号与实测相反的边在这里被纠正过，不要让直觉覆盖数据。
EDGES: List[Dict[str, Any]] = [
    {"src": "AT_P_NACC_A1", "dst": "PW_V_CF", "sign": "?", "weight": 0.5,
     "rMeasured": 0.154,
     "why": "蓄能器是压射缸的能量源，但逐模统计几乎不相关（最优滞后 10 模 r=+0.154，"
            "同时相关 -0.002），因此只保留机理、不给方向分"},
    {"src": "AT_P_NACC_A1", "dst": "PW_T_SUM", "sign": "?", "weight": 0.5,
     "rMeasured": 0.293,
     "why": "蓄能器压力偏低理论上建压更慢，实测弱正相关（+0.29），方向不定"},
    {"src": "PW_V_CF", "dst": "PW_V_MA_I", "sign": "+", "weight": 1.0,
     "rMeasured": 0.234,
     "why": "内浇口速度 = 冲头速度 × 面积比（连续方程）；实测弱正相关 +0.23，"
            "差异来自两者采样相位不同"},
    {"src": "PW_V_CF", "dst": "PW_S_PRE", "sign": "+", "weight": 0.8,
     "rMeasured": 0.965,
     "why": "冲头速度与压缩行程由同一段压射曲线导出，实测强耦合（+0.965）"},
    {"src": "PW_V_CF", "dst": "PW_P_IMMAX", "sign": "+", "weight": 0.8,
     "rMeasured": 0.954,
     "why": "压射速度越高，增压阶段峰值金属压力越高（实测 +0.954）"},
    {"src": "PW_V_CF", "dst": "PW_T_SUM", "sign": "+", "weight": 0.6,
     "rMeasured": 0.436,
     "why": "冲头速度影响充型段耗时，进而影响总建压时间（实测 +0.436）"},
    {"src": "PW_V_CF", "dst": "PW_T_CYC", "sign": "-", "weight": 0.4,
     "rMeasured": -0.372,
     "why": "压射越快循环越短（实测 -0.372，但从属于机械动作与停机）"},
    {"src": "PW_V_CF", "dst": "RE_S_TRVP_I", "sign": "?", "weight": 0.3,
     "rMeasured": 0.060,
     "why": "速度越高越早达到 v/p 切换压力；实测无线性耦合（最优滞后 4 模 r=+0.060），"
            "仅列为结构关联"},
    {"src": "PW_S_PRE", "dst": "PW_P_IMMAX", "sign": "+", "weight": 0.8,
     "rMeasured": 0.987,
     "why": "压缩行程越大，增压阶段可建立的金属压力越高（实测 +0.987）"},
    {"src": "PW_S_PRE", "dst": "PW_L_B", "sign": "-", "weight": 0.8,
     "rMeasured": -0.544,
     "why": "定模侧压缩行程读数越大表示冲头越靠前，剩余料饼越薄（实测 -0.544）"},
    {"src": "RE_S_I_A", "dst": "PW_L_B", "sign": "-", "weight": 1.0,
     "rMeasured": -0.231,
     "why": "冲头停止位置越靠前，剩余料饼越薄（同时相关 -0.204，最优滞后 3 模 -0.231）"},
    {"src": "RE_S_I_A", "dst": "PW_S_PRE", "sign": "?", "weight": 0.3,
     "rMeasured": -0.100,
     "why": "两者都描述压射行程，但裁掉冻结前缀后实测 -0.100（旧结论 +0.30 是"
            "解冻阶跃造成的假相关），低于 0.5 门限，不给方向"},
    {"src": "AT_P_NMUL_A", "dst": "PW_P_IMMAX", "sign": "?", "weight": 0.8,
     "rMeasured": -0.124,
     "why": "增压器压力是增压峰值压力的输入，但实测弱负相关——"
            "3 s 采样覆盖整个循环，逐模对齐后相位错位，方向不可信"},
    {"src": "AT_P_NMUL_A", "dst": "PW_P_IMR0", "sign": "?", "weight": 0.8,
     "rMeasured": -0.099,
     "why": "增压器压力是整条增压曲线的输入，实测 -0.099，方向因采样相位不可靠"},
    {"src": "AT_P_NMUL_A", "dst": "PW_T_SUM", "sign": "?", "weight": 0.5,
     "rMeasured": 0.267,
     "why": "增压压力高时建压段耗时变化，方向不定（实测 +0.267）"},
    {"src": "PW_P_IMMAX", "dst": "PW_P_IMR0", "sign": "+", "weight": 1.0,
     "rMeasured": 0.999,
     "why": "峰值压力与 tR0 压力同属一条增压曲线，实测几乎完全同向（+0.999）"},
    {"src": "PW_P_IMMAX", "dst": "PW_F_LCTR", "sign": "?", "weight": 0.5,
     "rMeasured": 0.214,
     "why": "增压压力升高会抬高胀模力，但锁模力由液压系统维持，实测弱相关（+0.214）"},
    {"src": "PW_T_SUM", "dst": "PW_L_B", "sign": "-", "weight": 0.8,
     "rMeasured": -0.878, "coOutcome": True,
     "why": "料饼厚度与总建压时间同为压射末段的结果量（实测 -0.878），"
            "两者是共变而非因果，列入同层共变表、不进候选"},
    {"src": "PW_T_SUM", "dst": "PW_T_CYC", "sign": "+", "weight": 0.6,
     "rMeasured": 0.229,
     "why": "建压时间属于循环时间的一部分（实测 +0.229，被停机时长稀释）"},
]

LAYER_INDEX = {"L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}

# 产线拓扑（下游设备受影响时的传递方向）
TOPOLOGY: List[Dict[str, str]] = [
    {"line": "CC-DC-01", "device": "SP-YZ-JQ0443", "name": "11#布勒压铸机",
     "role": "压铸成型，产出毛坯"},
    {"line": "CC-CNC-01", "device": "SP-YZ-JQ0648", "name": "加工中心",
     "role": "机加工，消耗压铸毛坯"},
    {"line": "CC-WASH-01", "device": "SP-YZ-JQ0774", "name": "清洗机",
     "role": "清洗，节拍受前道影响"},
    {"line": "CC-TIGHT-01", "device": "SP-YZ-JQ0796", "name": "拧紧机",
     "role": "装配拧紧，位移/力/计数"},
]


def chain_rows() -> List[Dict[str, Any]]:
    """返回物理链一览（附数据可用性）。"""
    out = []
    for c in CHAIN:
        d = describe_point(c["param"])
        out.append({
            "layer": c["layer"], "layerName": c["layerName"],
            "param": c["param"], "name": c["name"], "role": c["role"],
            "device": d.get("deviceId"), "rows": d.get("rows"),
            "valueMode": d.get("valueMode"), "why": c["why"],
        })
    return out


def describe_point(param: str, device: Optional[str] = None) -> Dict[str, Any]:
    """链上点位描述：名称、层级、设备、行数、取值模式、可否分析。"""
    node = next((c for c in CHAIN if c["param"] == param), None)
    dev = device
    if dev is None:
        # 链上点位按 paramCode 在字典里定位设备
        for d in cd.all_devices():
            if cd.get_point(d["deviceId"], param):
                dev = d["deviceId"]
                break
    pt = cd.get_point(dev, param) if dev else None
    stats = (pt or {}).get("stats") or {}
    return {
        "param": param,
        "deviceId": dev,
        "name": (pt or {}).get("propertyName") or (node or {}).get("name"),
        "layer": (node or {}).get("layer"),
        "layerName": (node or {}).get("layerName"),
        "role": (node or {}).get("role"),
        "rows": stats.get("count"),
        "valueMode": (pt or {}).get("valueMode"),
        "unit": (pt or {}).get("unitCandidate"),
        "inChain": node is not None,
    }


def upstream_of(param: str) -> List[Dict[str, Any]]:
    """返回物理链上该点位的**因果上游**候选（按层级由近到远）。

    带 ``coOutcome`` 标记的边是同层共变（两个结果量同升同降），
    不能当根因，另由 :func:`co_outcomes_of` 输出。
    """
    edges = [e for e in EDGES if e["dst"] == param and not e.get("coOutcome")]
    out = []
    for e in edges:
        src = describe_point(e["src"])
        item = dict(src)
        item.update({"sign": e["sign"], "weight": e["weight"], "why": e["why"],
                     "rMeasured": e.get("rMeasured")})
        out.append(item)
    out.sort(key=lambda x: (LAYER_INDEX.get(x.get("layer") or "L9", 9),
                            -float(x.get("weight") or 0)))
    return out


def co_outcomes_of(param: str) -> List[Dict[str, Any]]:
    """同层共变伙伴：跟 ``param`` 一起变化的其它结果量（**不是**候选原因）。"""
    out = []
    for e in EDGES:
        if not e.get("coOutcome"):
            continue
        if e["dst"] == param:
            other = e["src"]
        elif e["src"] == param:
            other = e["dst"]
        else:
            continue
        d = describe_point(other)
        d.update({"sign": e["sign"], "rMeasured": e.get("rMeasured"),
                  "why": e["why"]})
        out.append(d)
    return out


def downstream_of(param: str) -> List[Dict[str, Any]]:
    """该点位能影响到哪些下游点位（用于级联影响面评估）。

    带 ``coOutcome`` 标记的同层共变边不算影响方向，另见 :func:`co_outcomes_of`。
    """
    return [dict(describe_point(e["dst"]), sign=e["sign"], weight=e["weight"],
                 why=e["why"])
            for e in EDGES if e["src"] == param and not e.get("coOutcome")]


def link(src: str, dst: str) -> Optional[Dict[str, Any]]:
    """两参数之间的机理边（无直接边返回 None）。"""
    return next((e for e in EDGES if e["src"] == src and e["dst"] == dst), None)


def path_links(src: str, dst: str, max_depth: int = 4) -> Optional[List[Dict[str, Any]]]:
    """沿机理边做 BFS，找 src → dst 的最短链路（用于链路完整性评分）。"""
    if src == dst:
        return []
    frontier: List[Tuple[str, List[Dict[str, Any]]]] = [(src, [])]
    seen = {src}
    for _ in range(max_depth):
        nxt: List[Tuple[str, List[Dict[str, Any]]]] = []
        for node, acc in frontier:
            for e in EDGES:
                if e["src"] != node or e["dst"] in seen:
                    continue
                chain = acc + [e]
                if e["dst"] == dst:
                    return chain
                seen.add(e["dst"])
                nxt.append((e["dst"], chain))
        frontier = nxt
    return None


# --------------------------------------------------------------------------
# 二、时序对齐与相关性
# --------------------------------------------------------------------------
# 为什么用「逐模最近邻对齐」而不是「固定时间桶」：
# 本库同一台设备上同时存在 3 s、59 s、60 s 与事件驱动四种采样节奏，
# 60 s 桶会把 1.2 个循环压成一个点，相位漂移直接把相关性稀释到 0.2 以下
# （实测 AT_P_NACC_A1→PW_V_CF 用 60 s 桶只有 -0.04，而真正强耦合的
#   PW_P_IMMAX→PW_P_IMR0 用最近邻对齐有 +0.995）。
# 最近邻对齐的含义是「同一模」：两条序列都在每个循环里各取一次值，
# 把时间差 ≤ 2 s 的点视为同一次压射，之后的 lag 单位自然就是「模」。
DEFAULT_TOL_S = 2


def align_nn(xs: Sequence[Tuple[int, float]], ys: Sequence[Tuple[int, float]], *,
             tol_s: float = DEFAULT_TOL_S) -> Tuple[List[float], List[float]]:
    """逐模最近邻对齐，返回 ``(X, Y)`` 两个等长列表。"""
    import bisect
    tol = int(tol_s * 1000)
    if not xs or not ys:
        return [], []
    a = sorted(xs, key=lambda kv: kv[0])
    b = sorted(ys, key=lambda kv: kv[0])
    bt = [t for t, _ in b]
    X: List[float] = []
    Y: List[float] = []
    for t, v in a:
        i = bisect.bisect_left(bt, t)
        best = None
        for j in (i - 1, i, i + 1):
            if 0 <= j < len(bt):
                d = abs(bt[j] - t)
                if d <= tol and (best is None or d < best[0]):
                    best = (d, j)
        if best is not None:
            X.append(float(v))
            Y.append(float(b[best[1]][1]))
    return X, Y


def shot_interval(xs: Sequence[Tuple[int, float]]) -> Optional[float]:
    """序列的中位采样间隔（毫秒），用于把 lag（模）换算成秒。"""
    if len(xs) < 3:
        return None
    ss = sorted(xs, key=lambda kv: kv[0])
    gaps = sorted(ss[i + 1][0] - ss[i][0] for i in range(len(ss) - 1))
    gaps = [g for g in gaps if g > 0]
    if not gaps:
        return None
    return float(st.median(gaps))


def pair_stats(xs: Sequence[Tuple[int, float]], ys: Sequence[Tuple[int, float]], *,
               tol_s: float = DEFAULT_TOL_S, max_lag_shots: Optional[int] = None,
               min_overlap: int = 20) -> Dict[str, Any]:
    """逐模对齐后计算「同时相关 + 最佳滞后相关」。

    返回 ``{ok, n, r0, bestLag, bestR, lagShots, lagSec, curve, reason}``。
    ``bestLag > 0`` 表示 **ys 滞后 xs**（xs 先动），这是 xs 能当"因"的时间条件。
    """
    ml = max_lag_shots if max_lag_shots is not None else max_lag()
    X, Y = align_nn(xs, ys, tol_s=tol_s)
    n = len(X)
    if n < min_overlap:
        return {"ok": False, "n": n,
                "reason": f"逐模对齐样本不足（{n} < {min_overlap}）",
                "r0": None, "bestLag": None, "bestR": None,
                "lagShots": None, "lagSec": None, "curve": []}
    r0 = st.pearson(X, Y)
    lag = st.lagged_correlation(X, Y, max_lag=ml)
    iv = shot_interval(ys) or shot_interval(xs)
    return {
        "ok": True, "n": n, "tolSec": tol_s,
        "r0": None if r0 is None else round(r0, 4),
        "bestLag": lag["best_lag"], "bestR": lag["best_r"],
        "lagShots": lag["best_lag"],
        "lagSec": None if (lag["best_lag"] is None or iv is None)
        else round(lag["best_lag"] * iv / 1000.0, 1),
        "curve": lag["curve"],
    }


def corr_matrix(series: Dict[Any, Sequence[Tuple[int, float]]], *,
                tol_s: float = DEFAULT_TOL_S, min_n: int = 200) -> Dict[Any, Dict[Any, Optional[float]]]:
    """两两同时相关矩阵（同时对齐一次即可，避免重复对齐开销）。"""
    keys = list(series)
    out: Dict[Any, Dict[Any, Optional[float]]] = {k: {} for k in keys}
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            X, Y = align_nn(series[a], series[b], tol_s=tol_s)
            r = st.pearson(X, Y) if len(X) >= min_n else None
            r = None if r is None else round(r, 4)
            out[a][b] = r
            out[b][a] = r
    return out


def find_clusters(rho: Dict[Any, Dict[Any, Optional[float]]], *,
                  threshold: float = 0.90, min_size: int = 3) -> List[List[Any]]:
    """从相关矩阵里找强耦合簇（|r| ≥ threshold 的连通分量）。

    用途：识别**共同上游混杂**。若候选原因与症状、以及另外 ≥2 个参数互相
    强相关，它们更可能是被同一个潜在量（如压射能量设置）共同驱动，
    而不是候选原因单独驱动症状——这时必须降级并提示。
    """
    keys = list(rho)
    seen: set = set()
    clusters: List[List[Any]] = []
    for k in keys:
        if k in seen:
            continue
        comp = [k]
        seen.add(k)
        stack = [k]
        while stack:
            cur = stack.pop()
            for other, r in rho.get(cur, {}).items():
                if other in seen or r is None:
                    continue
                if abs(r) >= threshold:
                    seen.add(other)
                    comp.append(other)
                    stack.append(other)
        if len(comp) >= min_size:
            clusters.append(sorted(comp, key=str))
    return clusters


def first_step(xs: Sequence[Tuple[int, float]], *, window: int = 20) -> Optional[Dict[str, Any]]:
    """序列首个实质阶跃的位置（复用 cc_stats.change_point）。"""
    vals = [float(v) for _, v in xs if v is not None]
    if len(vals) < 10:
        return None
    cp = st.change_point(vals)
    if not cp.get("detected"):
        return None
    ss = sorted(xs, key=lambda kv: kv[0])
    idx = min(cp["index"], len(ss) - 1)
    return {"index": idx, "timeMs": ss[idx][0], "score": cp["score"],
            "deltaPct": cp.get("delta_pct"), "direction": cp.get("direction")}


# --------------------------------------------------------------------------
# 三、六因子可信度
# --------------------------------------------------------------------------
# 权重复制自 conf/cc_thresholds.json 的 rca.credibility_weights，
# **原始和是 1.20**（deepagent 模板的 5 因子 + 本项目新增的物理链一致性），
# 因此必须归一化后再加权；直接相加会把分数顶到 1.2 以上，等级失去意义。
WEIGHTS: Dict[str, float] = {
    "evidence_sufficiency": 0.30,
    "causal_completeness": 0.25,
    "historical_frequency": 0.20,
    "temporal_alignment": 0.15,
    "exclusivity": 0.10,
    "physical_chain_consistency": 0.20,
}
WEIGHT_SUM = round(sum(WEIGHTS.values()), 4)          # 1.20
GRADES = {"A": 0.80, "B": 0.50, "C": 0.30}


def rc_cfg() -> Dict[str, Any]:
    """读取 conf/cc_thresholds.json 的 rca 段（缺失用内置默认）。"""
    try:
        import json
        from cc_paths import paths
        p = paths().thresholds
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8")).get("rca") or {}
            return raw
    except Exception:                                     # noqa: BLE001
        pass
    return {}


def weights() -> Dict[str, float]:
    w = dict(WEIGHTS)
    for k, v in (rc_cfg().get("credibility_weights") or {}).items():
        if k in w and isinstance(v, (int, float)):
            w[k] = float(v)
    return w


def grades() -> Dict[str, float]:
    g = dict(GRADES)
    for k, v in (rc_cfg().get("grades") or {}).items():
        if k in g and isinstance(v, (int, float)):
            g[k] = float(v)
    return g


def _n_score(n: int) -> float:
    """样本充分性：对齐桶数（60 s）越多越可信。"""
    if n >= 200:
        return 1.0
    if n >= 100:
        return 0.8
    if n >= 50:
        return 0.6
    if n >= 20:
        return 0.4
    return 0.0


def _corroboration_score(n_signals: int) -> float:
    """旁证数量：1 条 0.7，2 条 0.85，≥3 条 1.0。"""
    return {0: 0.0, 1: 0.7, 2: 0.85}.get(n_signals, 1.0 if n_signals >= 3 else 0.0)


def _alignment_score(best_r: Optional[float], lag_s: Optional[int]) -> float:
    """时间对齐：正相关强度 × 滞后惩罚。"""
    if best_r is None or lag_s is None:
        return 0.0
    strength = min(1.0, abs(best_r) / 0.7)           # |r| ≥ 0.7 视为强
    if lag_s <= 120:
        penalty = 1.0
    elif lag_s <= 300:
        penalty = 0.8
    elif lag_s <= 600:
        penalty = 0.6
    else:
        penalty = 0.4
    return round(strength * penalty, 4)


def _chain_score(sign_expected: str, r: Optional[float], layer_ok: bool,
                 supported_links: int, total_links: int,
                 min_r: Optional[float] = None) -> float:
    """物理链一致性：方向符合机理 + 层级方向正确 + 链路被数据覆盖。

    相关性弱于门限时方向视为**未知**（0.5）而不是「不符合」——
    弱相关的符号本来就在噪声里，不能拿它加分也不能扣分。
    """
    thr = min_abs_corr() if min_r is None else min_r
    if not layer_ok:
        return 0.0
    if r is None or abs(r) < thr:
        dir_part = 0.5
    elif sign_expected == "?":
        dir_part = 0.7
    elif (sign_expected == "+" and r > 0) or (sign_expected == "-" and r < 0):
        dir_part = 1.0
    else:
        dir_part = 0.0
    if total_links <= 0:
        path_part = 0.6
    else:
        path_part = 0.4 + 0.6 * (supported_links / total_links)
    return round(dir_part * path_part, 4)


def score_hypothesis(*, n: int, n_signals: int, best_r: Optional[float],
                     lag_s: Optional[int], sign_expected: str,
                     layer_ok: bool, supported_links: int, total_links: int,
                     excl_ratio: Optional[float],
                     historical: Optional[float] = None,
                     shared_cluster: bool = False) -> Dict[str, Any]:
    """六因子加权（权重归一），返回 ``{factors, raw, score, grade, dropped, capped}``。

    * ``historical_frequency`` 为 ``None`` 时视为**不可得**：从分母里剔除并重归一，
      同时把等级上限压到 B —— 只有一天数据时不允许给出 A 级结论。
    * ``shared_cluster=True``（候选与症状同处一个 |r| ≥ 0.9 的强耦合簇）时，
      等级上限压到 C —— 此时无法区分「候选驱动症状」与「两者被同一潜在量驱动」。
    """
    w = weights()
    factors: Dict[str, Optional[float]] = {
        "evidence_sufficiency": round(_n_score(n) * _corroboration_score(n_signals), 4),
        "causal_completeness": round(min(1.0, 0.5 + 0.5 * (supported_links / total_links))
                                     if total_links > 0 else 0.5, 4),
        "historical_frequency": historical,
        "temporal_alignment": _alignment_score(best_r, lag_s),
        "exclusivity": None if excl_ratio is None else round(max(0.0, min(1.0, excl_ratio)), 4),
        "physical_chain_consistency": _chain_score(sign_expected, best_r, layer_ok,
                                                   supported_links, total_links),
    }
    dropped = [k for k, v in factors.items() if v is None]
    used = {k: v for k, v in factors.items() if v is not None}
    denom = sum(w[k] for k in used)
    raw = sum(w[k] * used[k] for k in used) / denom if denom else 0.0
    score = round(raw, 4)
    g = grades()
    # A 最严、D 兜底；D 不在配置里，必须补上，否则 order.index("D") 会抛 ValueError
    order = [k for k, _ in sorted(g.items(), key=lambda kv: -kv[1])] + ["D"]

    def cap(cur: str, top: str) -> str:
        return cur if order.index(cur) >= order.index(top) else top

    grade = "A" if score >= g["A"] else "B" if score >= g["B"] else \
            "C" if score >= g["C"] else "D"
    capped = None
    if "historical_frequency" in dropped:
        ng = cap(grade, "B")
        if ng != grade:
            capped = f"{grade}→{ng}（缺历史频次：单日数据不给 A 级）"
            grade = ng
    if shared_cluster:
        ng = cap(grade, "C")
        if ng != grade:
            capped = (capped + "；" if capped else "") + \
                     f"{grade}→{ng}（与症状同处强耦合簇，存在共同上游混杂）"
            grade = ng
    return {
        "factors": factors, "weights": w, "weightSum": WEIGHT_SUM,
        "usedWeight": round(denom, 4), "dropped": dropped,
        "score": score, "grade": grade, "capped": capped,
        "sharedCluster": shared_cluster,
        "rawWeightedOnFull": round(sum(w[k] * (v or 0.0) for k, v in factors.items())
                                   / WEIGHT_SUM, 4),
    }


def scope_note() -> str:
    """适用范围声明（rca.scope_statement）。"""
    return (rc_cfg().get("scope_statement")
            or "仅在工艺参数级做因果推断：不涉及设备故障、阀件失效、模具缺陷，"
               "也不涉及人员/物料；结论是「哪个参数的变化在时间与方向上解释了症状」，"
               "不是「哪个零件坏了」。")


def min_evidence_points() -> int:
    v = rc_cfg().get("min_evidence_points")
    return int(v) if isinstance(v, (int, float)) else 2


def max_lag() -> int:
    v = rc_cfg().get("max_lag")
    return int(v) if isinstance(v, (int, float)) else 10


def min_abs_corr() -> float:
    v = rc_cfg().get("min_abs_corr")
    return float(v) if isinstance(v, (int, float)) else 0.5


def cascade_window_sec() -> int:
    v = rc_cfg().get("cascade_window_sec")
    return int(v) if isinstance(v, (int, float)) else 120


# --------------------------------------------------------------------------
# 四、数据取用
# --------------------------------------------------------------------------
def load_series(device: str, param: str, start: str, stop: str, *,
                cl=None) -> List[Tuple[int, float]]:
    """取一条序列的 ``[(ts_ms, value)]``（按时间升序）。"""
    return db.fetch_one(device, param, start, stop, cl=cl)


def load_many(pairs: Iterable[Tuple[str, str]], start: str, stop: str, *,
              cl=None) -> Dict[Tuple[str, str], List[Tuple[int, float]]]:
    """批量取多条序列。

    ``cc_db.fetch_many`` 只接受 ``devices`` / ``params`` 两个过滤列表
    （Flux 侧是 filter，不会凭空造出交叉组合），因此这里把 pairs 拆成两个集合并
    在返回后按需取用。
    """
    pairs = list(pairs)
    devs = sorted({d for d, _ in pairs})
    pars = sorted({p for _, p in pairs})
    got = db.fetch_many(start, stop, devices=devs, params=pars, cl=cl)
    want = set(pairs)
    return {k: v for k, v in got.items() if k in want}


def load_window(pairs: Iterable[Tuple[str, str]], start: str, stop: str, *,
                cl=None, trim_freeze: bool = True, warmup: Optional[float] = None
                ) -> Tuple[Dict[Tuple[str, str], List[Tuple[int, float]]],
                           Dict[str, Any]]:
    """取数 + 裁掉冻结前缀，返回 ``(series, freeze_info)``。

    不裁的后果是实打实的：``PW_T_CYC`` 全天中位数 97.97 s 就是那个冻结值，
    裁掉后是 94.32 s；``RE_S_I_A→PW_S_PRE`` 的 r 从 0.30 掉到 -0.10。
    """
    data = load_many(pairs, start, stop, cl=cl)
    if not trim_freeze:
        return data, {"trimmed": False}
    try:
        import cc_prep
    except Exception:                                  # pragma: no cover
        return data, {"trimmed": False}
    return cc_prep.trim(data, warmup=warmup)


def freeze_note(info: Dict[str, Any]) -> str:
    """冻结裁剪说明（可安全用于任何报告脚注）。"""
    if not info or not info.get("trimmed"):
        return ""
    try:
        import cc_prep
        return cc_prep.note(info)
    except Exception:                                  # pragma: no cover
        return "已裁掉冻结前缀（详见 cc-data-quality 检查 C13）。"


def tool_rows() -> List[List[Any]]:
    rows = []
    for r in chain_rows():
        rows.append([r["layer"], r["layerName"], r["param"], r["name"],
                     r["device"] or "—", r["rows"] if r["rows"] is not None else "—",
                     r["valueMode"] or "—"])
    return rows


def tool_headers() -> List[str]:
    return ["层级", "环节", "paramCode", "参数名", "设备", "行数", "取值模式"]
