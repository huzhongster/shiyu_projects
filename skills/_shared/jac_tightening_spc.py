# -*- coding: utf-8 -*-
"""jac_tightening_spc —— 拧紧质量分析（扭矩 / 角度）的**纯数学内核**。

本模块**不碰数据库**：输入是数值列表与规格限，输出是能力指数、控制限、判异与
抽稀结果。这样 ``tests/test_tightening_spc.py`` 可以完全离线跑（现有
``tests/test_supplier_spc.py`` 就是同样的分法）。

为什么不重复实现算法
--------------------
* 控制图（I-MR）与 Nelson R1–R8 判异已经在
  ``skills/_shared/jac_supplier_spc.py`` 里实现并被测过，
  这里**直接复用** ``imr_chart`` / ``evaluate`` / ``rule_alarm_level``；
* 组内 σ = ``MR_bar / d2(n=2)`` 的常数与 ``services/quality.py::_D2_N2`` 必须相同，
  两处各写一份就会让"同一个批次在首页卡片和拧紧页给出两个 Cpk"。

本模块只补三样拧紧场景独有的东西：

1. **三套规格限的优先级解析**（:func:`resolve_limits`）——TorqueNet 的
   ``ProgramParameter`` 只覆盖约 21% 的 Program，其余必须回落到配置或统计限；
2. **能力指数的"两口径取保守"**（:func:`capability`）——与
   ``services/quality.py`` 完全同口径（Cpk/Ppk 取 min），见那边的长注释；
3. **时间桶抽稀**（:func:`decimate`）——5 分钟一个桶、桶内给 n/min/max/mean，
   5000 点上限下仍能看出批内波动，而不是简单丢点。
"""
from __future__ import annotations

import functools
import json
import logging
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

try:  # 包内相对导入 / 技能脚本平铺导入
    from . import jac_paths
    from .jac_supplier_spc import evaluate, imr_chart, rule_alarm_level
except ImportError:  # pragma: no cover - 取决于导入方式
    import jac_paths  # type: ignore[no-redef]
    from jac_supplier_spc import evaluate, imr_chart, rule_alarm_level  # type: ignore[no-redef]

__all__ = [
    "METRICS",
    "RULES_FILE",
    "load_limits",
    "metrics_of",
    "status_class",
    "resolve_limits",
    "summarize",
    "capability",
    "capability_from_summary",
    "grade_of",
    "count_beyond",
    "nok_rate",
    "decimate",
    "control_chart",
    "bucket_seconds",
]

logger = logging.getLogger("jac_s800.skills.tightening_spc")

#: 支持的指标键（与 ``conf/tightening_limits.json::metrics`` 的键一一对应）
METRICS: tuple[str, ...] = ("torque", "angle", "rundown")

#: 组内 σ 的移动极差系数（n=2）。**必须**等值于
#: ``services/quality.py::_D2_N2`` 与 ``jac_supplier_spc::_D2_IMR``。
_D2_N2 = 1.128

RULES_FILE = "tightening_limits"


# ============================================================
# 配置加载（与 jac_ts_anomaly 同一套：mtime 进缓存键，改文件即热加载）
# ============================================================
@functools.lru_cache(maxsize=4)
def _load_cached(path: str, mtime: float) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        logger.warning("拧紧阈值配置解析失败，按缺失处理 | file=%s", path, exc_info=True)
        return {}
    return doc if isinstance(doc, dict) else {}


def load_limits(path: Any = None) -> dict[str, Any]:
    """读取 ``conf/tightening_limits.json``。

    文件缺失时返回一份**内置兜底结构**（而不是空 dict）：
    拧紧页面在没有配置文件时应当仍能出图（用统计限降级），
    而不是整个功能报 500。

    Returns:
        ``{_meta, status, metrics, cpk, series, by_serial, scope_defaults, _missing}``
    """
    target = jac_paths.conf_path(RULES_FILE) if path is None else path
    try:
        resolved = str(target)
        mtime = Path(resolved).stat().st_mtime
    except (OSError, AttributeError, TypeError):
        return _fallback_config(missing=True)
    doc = _load_cached(resolved, mtime)
    if not doc:
        return _fallback_config(missing=True)
    return _with_defaults(doc)


def _fallback_config(*, missing: bool) -> dict[str, Any]:
    return _with_defaults({}) | {"_missing": missing}


def _with_defaults(doc: dict[str, Any]) -> dict[str, Any]:
    """补齐缺省键（配置文件被人工删掉一段时不让下游 KeyError）。"""
    out = dict(doc)
    out.setdefault("status", {
        "ok_constants": ["OK", "OK_REPAIRED"],
        "nok_constants": ["NOK", "NOK_STOPPED", "NOK_REJECTED"],
    })
    metrics = dict(out.get("metrics") or {})
    for key in METRICS:
        seg = dict(metrics.get(key) or {})
        seg.setdefault("label", key)
        seg.setdefault("unit", "")
        seg.setdefault("column", "")
        seg.setdefault("decimals", 3)
        seg.setdefault("paramTypeIds", [])
        seg.setdefault("zeroIsMissing", False)
        seg.setdefault("limits", {})
        metrics[key] = seg
    out["metrics"] = metrics
    out.setdefault("cpk", {
        "gradeThresholds": [
            {"min": 1.67, "grade": "A+", "label": "过程能力优秀"},
            {"min": 1.33, "grade": "A", "label": "过程能力充足"},
            {"min": 1.0, "grade": "B", "label": "过程能力临界"},
            {"min": 0.67, "grade": "C", "label": "过程能力不足"},
            {"min": -9999, "grade": "D", "label": "过程能力严重不足"},
        ],
        "adequate": 1.33,
        "minSamples": 25,
        "minSigma": 1e-9,
    })
    out.setdefault("series", {
        "defaultHours": 24,
        "maxPoints": 5000,
        "detailMax": 200,
        # 单次查询的原始行上限：配置里缺这一段时也要有护栏，否则会退回“无限取”。
        "maxRawRows": 20000,
        "buckets": {"raw": 0, "1m": 60, "5m": 300, "15m": 900, "1h": 3600},
        "defaultBucket": "raw",
    })
    # ``setdefault`` 只在整段缺失时生效；现场把 series 段留着但删掉某个子键时
    # 仍然要能拿到上限，否则 ``.get("maxRawRows")`` 会静默退回“无限取”。
    series = out["series"]
    series.setdefault("maxRawRows", 20000)
    series.setdefault("maxPoints", 5000)
    series.setdefault("detailMax", 200)
    series.setdefault("defaultHours", 24)
    series.setdefault("defaultBucket", "raw")
    series.setdefault("buckets", {"raw": 0, "1m": 60, "5m": 300, "15m": 900, "1h": 3600})
    out["series"] = series
    out.setdefault("by_serial", {})
    out.setdefault("scope_defaults", {"topTools": 30, "anchorToDataMax": True, "statusFilter": "all"})
    out.setdefault("_missing", False)
    return out


def metrics_of(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """指标元数据（``{torque: {label, unit, column, decimals, ...}}``）。"""
    conf = cfg if cfg is not None else load_limits()
    return dict(conf.get("metrics") or {})


def metric_meta(metric: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """单个指标的元数据；未知指标抛 ``KeyError``（调用方转 ``BAD_PARAM``）。"""
    metrics = metrics_of(cfg)
    key = (metric or "").strip().lower()
    if key not in metrics:
        raise KeyError(f"未知拧紧指标 {metric!r}，可选：{', '.join(metrics)}")
    return metrics[key]


def status_class(language_constant: Any, cfg: dict[str, Any] | None = None) -> str:
    """把 ``ACDC.ResultStatusType.LanguageConstant`` 归成 ``ok`` / ``nok`` / ``other``。

    判定依据**永远是 LanguageConstant**，不是 ID —— ``ID=1`` 是
    "OK But repaired"、``ID=0`` 与 ``ID=20`` 都是 OK，写死 ID 必错。
    """
    conf = cfg if cfg is not None else load_limits()
    const = str(language_constant or "").strip().upper()
    status = conf.get("status") or {}
    ok = {str(x).strip().upper() for x in status.get("ok_constants") or ()}
    nok = {str(x).strip().upper() for x in status.get("nok_constants") or ()}
    if const in ok:
        return "ok"
    if const in nok:
        return "nok"
    return "other"


# ============================================================
# 规格限解析
# ============================================================
def resolve_limits(
    metric: str,
    *,
    program_limits: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
    serial: str | None = None,
    mean: float | None = None,
    sd_within: float | None = None,
) -> dict[str, Any]:
    """三级回落解析规格限，返回 ``{lsl, usl, target, source, note}``。

    优先级（与 ``conf/_meta.priority_note`` 一致）::

        ① 枪序列号覆盖  by_serial[serial][metric]
        ② Program 主数据 ProgramParameter.LimitLow/LimitHigh（paramType 1/2/8）
        ③ 指标级配置  metrics[metric].limits
        ④ 统计降级    mean ± 3σ_within（**只在前三级都没有时**）

    ``source`` 取 ``serial`` / ``program`` / ``config`` / ``statistical`` / ``none``，
    前端把它显示在图上（"本图规格限来自 Program 主数据"），
    避免用户把统计限当成图纸上的真限值。

    Note:
        统计降级**不能**用于算 Cpk（Cpk 恒等于 1.0，毫无意义），
        所以调用方在 ``source == "statistical"`` 时应当只画控制线不报能力等级。
    """
    conf = cfg if cfg is not None else load_limits()
    meta = metric_meta(metric, conf)

    def _pack(lo: Any, hi: Any, tgt: Any, source: str, note: str = "") -> dict[str, Any]:
        return {
            "lsl": None if lo is None else float(lo),
            "usl": None if hi is None else float(hi),
            "target": None if tgt is None else float(tgt),
            "source": source,
            "note": note,
        }

    # ① 枪序列号覆盖（现场标定值优先于图纸值：换枪后实际能力会变）
    serial_key = str(serial or "").strip()
    by_serial = conf.get("by_serial") or {}
    if serial_key and serial_key in by_serial:
        seg = (by_serial.get(serial_key) or {}).get(metric) or {}
        if seg.get("lsl") is not None or seg.get("usl") is not None:
            return _pack(seg.get("lsl"), seg.get("usl"), seg.get("target"),
                         "serial", f"来自 by_serial[{serial_key}]")

    # ② Program 主数据
    prog = program_limits or {}
    if prog.get("lsl") is not None or prog.get("usl") is not None:
        return _pack(prog.get("lsl"), prog.get("usl"), prog.get("target"),
                     "program", str(prog.get("note") or "来自 ACDC.ProgramParameter"))

    # ③ 指标级配置
    lim = meta.get("limits") or {}
    if lim.get("lsl") is not None or lim.get("usl") is not None:
        return _pack(lim.get("lsl"), lim.get("usl"), lim.get("target"),
                     "config", "来自 conf/tightening_limits.json")

    # ④ 统计降级（mean ± 3σ_within）
    sigma = sd_within if (sd_within is not None and sd_within > 0) else None
    if mean is not None and sigma:
        return _pack(mean - 3 * sigma, mean + 3 * sigma, mean,
                     "statistical",
                     "数据无 Program 规格限，按 mean ± 3σ 统计限展示（不可用于能力评估）")

    return _pack(None, None, None, "none", "无可用规格限")


# ============================================================
# 能力指数
# ============================================================
def _floats(values: Iterable[Any]) -> list[float]:
    out: list[float] = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isnan(f) or math.isinf(f):
            continue
        out.append(f)
    return out


def _mean(values: Sequence[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def _sd(values: Sequence[float]) -> float | None:
    """样本标准差（n-1）。"""
    n = len(values)
    if n < 2:
        return None
    mu = sum(values) / n
    var = sum((v - mu) ** 2 for v in values) / (n - 1)
    return math.sqrt(var) if var > 0 else None


def summarize(values: Iterable[Any]) -> dict[str, Any]:
    """把一串观测值压成 ``{n, mean, sd, sdWithin, mrBar, min, max}``。

    单独抽出来是为了让 ``/tightening/stats`` 能用**一条 SQL 聚合**算出来的
    ``COUNT/AVG/STDEV/AVG(|Δ|)`` 直接喂给 :func:`capability_from_summary`，
    不必把 10 万个点捞到 Python 里再算一遍。
    """
    vals = _floats(values)
    n = len(vals)
    mu = _mean(vals)
    sd = _sd(vals)
    mr_bar = None
    if n >= 2:
        mr = [abs(b - a) for a, b in zip(vals, vals[1:])]
        mr_bar = sum(mr) / len(mr) if mr else None
    # 组内 σ 优先用移动极差；MR 恒为 0（常数序列）时退回整体 σ，与 quality.py 同策略
    sd_within = (mr_bar / _D2_N2) if (mr_bar and mr_bar > 0) else sd
    return {
        "n": n,
        "mean": mu,
        "sd": sd,
        "sdWithin": sd_within,
        "mrBar": mr_bar,
        "min": min(vals) if vals else None,
        "max": max(vals) if vals else None,
    }


def capability(
    values: Iterable[Any],
    *,
    lsl: float | None,
    usl: float | None,
    target: float | None = None,
    cfg: dict[str, Any] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """一次算全 Cp / Cpk / Pp / Ppk 与"决策指数"。

    口径与 ``services/quality.py::_capability`` **完全一致**（那是全项目唯一的
    能力指数定义，改动必须两边同改）：

    * ``cpk``/``cp``/``cpl``/``cpu`` → 组内 σ（``MR_bar / 1.128``）；
    * ``ppk``/``pp``/``ppl``/``ppu`` → 整体 σ（样本标准差）；
    * ``index`` = 两者**更保守**的那个，``basis`` 说明取自谁。

    Args:
        values: 观测值（时间顺序无所谓；MR 按传入顺序算，请按时间升序给）。
        lsl / usl: 规格下限 / 上限；任一为 ``None`` 时只算单侧指数。
        cfg: ``load_limits()`` 的结果（取 ``cpk.minSamples`` 等）。
        source: 规格限来源标记（原样回填，便于前端提示）。

    Returns:
        ``{n, mean, sd, sdWithin, mrBar, min, max, lsl, usl, target,
        cp, cpk, cpl, cpu, pp, ppk, ppl, ppu, index, basis, grade,
        gradeLabel, adequate, available, reason, limitsSource}``
    """
    return capability_from_summary(
        summarize(values), lsl=lsl, usl=usl, target=target, cfg=cfg, source=source
    )


def capability_from_summary(
    summary: dict[str, Any],
    *,
    lsl: float | None,
    usl: float | None,
    target: float | None = None,
    cfg: dict[str, Any] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """同 :func:`capability`，但入参是 :func:`summarize` 的结果（或 SQL 聚合值）。

    ``/tightening/stats`` 用它把 500 把枪的 ``COUNT/AVG/STDEV/AVG(|Δ|)`` 一次性
    转成能力指数，避免把整张结果表拉进内存。

    Args:
        summary: 至少含 ``n``/``mean``/``sd``/``sdWithin``/``mrBar``；``min``/``max``
            可选（缺失时返回 ``None``）。
    """
    conf = cfg if cfg is not None else load_limits()
    ccfg = conf.get("cpk") or {}
    min_samples = int(ccfg.get("minSamples") or 25)
    min_sigma = float(ccfg.get("minSigma") or 1e-9)

    n = int(summary.get("n") or 0)
    mu = summary.get("mean")
    sd = summary.get("sd")
    mr_bar = summary.get("mrBar")
    sd_within = summary.get("sdWithin")
    vmin = summary.get("min")
    vmax = summary.get("max")

    reason = ""
    if n == 0:
        reason = "窗口内没有数据"
    elif n < min_samples:
        reason = f"样本数 {n} < {min_samples}，不足以估计过程能力"
    elif lsl is None and usl is None:
        reason = "缺少规格限，无法计算能力指数"

    def _idx(sigma: float | None) -> tuple[float | None, float | None, float | None, float | None]:
        """返回 ``(index, cp, 下限侧, 上限侧)``；σ 不可用时全 None。"""
        if reason or mu is None or sigma is None or sigma <= min_sigma:
            return None, None, None, None
        low = ((mu - lsl) / (3.0 * sigma)) if lsl is not None else None
        high = ((usl - mu) / (3.0 * sigma)) if usl is not None else None
        cands = [v for v in (low, high) if v is not None]
        if not cands:
            return None, None, None, None
        cp = ((usl - lsl) / (6.0 * sigma)) if (lsl is not None and usl is not None) else None
        return min(cands), cp, low, high

    cpk, cp, cpl, cpu = _idx(sd_within)
    ppk, pp, ppl, ppu = _idx(sd)

    cands = [(v, name) for v, name in ((cpk, "within"), (ppk, "overall")) if v is not None]
    if cands:
        index, basis = min(cands, key=lambda t: t[0])
    else:
        index, basis = None, None

    grade, grade_label = grade_of(index, cfg=conf)
    adequate = index is not None and index >= float(ccfg.get("adequate") or 1.33)

    return {
        "n": n,
        "mean": None if mu is None else round(mu, 6),
        "sd": None if sd is None else round(sd, 6),
        "sdWithin": None if sd_within is None else round(sd_within, 6),
        "mrBar": None if mr_bar is None else round(mr_bar, 6),
        "min": None if vmin is None else round(vmin, 6),
        "max": None if vmax is None else round(vmax, 6),
        "lsl": lsl,
        "usl": usl,
        "target": target,
        "cp": _r(cp),
        "cpk": _r(cpk),
        "cpl": _r(cpl),
        "cpu": _r(cpu),
        "pp": _r(pp),
        "ppk": _r(ppk),
        "ppl": _r(ppl),
        "ppu": _r(ppu),
        "index": _r(index),
        "basis": basis,
        "grade": grade,
        "gradeLabel": grade_label,
        "adequate": bool(adequate),
        "available": index is not None,
        "reason": reason,
        "limitsSource": source,
    }


def _r(value: float | None, ndigits: int = 3) -> float | None:
    return None if value is None else round(value, ndigits)


def grade_of(index: float | None, *, cfg: dict[str, Any] | None = None) -> tuple[str, str]:
    """能力指数 → ``(grade, label)``；``index`` 为 ``None`` 时返回 ``("N/A", "样本不足")``。"""
    if index is None:
        return "N/A", "样本不足"
    conf = cfg if cfg is not None else load_limits()
    thresholds = (conf.get("cpk") or {}).get("gradeThresholds") or []
    for item in thresholds:
        try:
            bound = float(item.get("min"))
        except (TypeError, ValueError):
            continue
        if index >= bound:
            return str(item.get("grade") or ""), str(item.get("label") or "")
    return "D", "过程能力严重不足"


# ============================================================
# 合格率 / 超限点数
# ============================================================
def count_beyond(values: Iterable[Any], lsl: float | None, usl: float | None) -> dict[str, int]:
    """统计窗口内超上限 / 超下限的点数（只统计有规格限的一侧）。"""
    vals = _floats(values)
    high = sum(1 for v in vals if usl is not None and v > usl)
    low = sum(1 for v in vals if lsl is not None and v < lsl)
    return {"overUsl": high, "underLsl": low, "outOfSpec": high + low}


def nok_rate(n_ok: int, n_nok: int) -> float | None:
    """不合格率（0~1）。分母只算 OK + NOK，剔除 BATCH_INCREMENT 等非拧紧动作。"""
    total = int(n_ok or 0) + int(n_nok or 0)
    if total <= 0:
        return None
    return round(int(n_nok or 0) / total, 6)


# ============================================================
# 抽稀
# ============================================================
def bucket_seconds(bucket: str | None, cfg: dict[str, Any] | None = None) -> int:
    """桶名 → 秒数（``raw`` 返回 0）。未知桶名回落 ``defaultBucket``。"""
    conf = cfg if cfg is not None else load_limits()
    buckets = (conf.get("series") or {}).get("buckets") or {}
    key = str(bucket or "").strip().lower()
    if key in buckets:
        try:
            return int(buckets[key] or 0)
        except (TypeError, ValueError):
            return 0
    default = str((conf.get("series") or {}).get("defaultBucket") or "raw")
    try:
        return int(buckets.get(default) or 0)
    except (TypeError, ValueError):
        return 0


def decimate(
    points: Sequence[dict[str, Any]],
    seconds: int,
    *,
    value_key: str = "value",
    ts_key: str = "ts",
    max_points: int = 5000,
) -> list[dict[str, Any]]:
    """按时间桶抽稀成 ``[{ts, value, n, min, max, first, last}]``。

    为什么不是"每 N 个取一个"：拧紧是**高频短过程**（一把枪 1 分钟几十次），
    等距丢点会让同一次异常里的尖峰恰好落在被丢掉的位置上，图上看起来一切正常。
    按时间桶取均值 + 同时保留桶内 min/max，尖峰**一定**出现在区间带里。

    Args:
        points: 已按时间升序的 ``[{ts, value, ...}]``；``ts`` 支持 ``datetime``
            或 ``YYYY-MM-DD HH:MM:SS`` 字符串。
        seconds: 桶宽（秒）；``<= 0`` 时原样返回（只做 ``max_points`` 截断）。
        max_points: 输出点数上限；超出时按等距抽样（已聚合，丢点风险低）。
    """
    rows = [p for p in points if p.get(value_key) is not None]
    if not rows:
        return []
    if seconds <= 0:
        if len(rows) <= max_points:
            return list(rows)
        step = math.ceil(len(rows) / max_points)
        return list(rows[::step])

    buckets: dict[int, list[dict[str, Any]]] = {}
    order: list[int] = []
    for p in rows:
        key = _epoch_bucket(p.get(ts_key), seconds)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(p)

    out: list[dict[str, Any]] = []
    for key in sorted(order):
        group = buckets[key]
        vals = [float(p[value_key]) for p in group]
        first = group[0]
        item = {
            "ts": _bucket_ts(first.get(ts_key), key, seconds),
            "value": round(sum(vals) / len(vals), 6),
            "n": len(vals),
            "min": round(min(vals), 6),
            "max": round(max(vals), 6),
            "first": round(vals[0], 6),
            "last": round(vals[-1], 6),
        }
        # 透传状态计数（服务层会塞 nOk / nNok），前端桶级也能标红
        for extra in ("nOk", "nNok"):
            if extra in first:
                item[extra] = sum(int(p.get(extra) or 0) for p in group)
        out.append(item)

    if len(out) > max_points:
        step = math.ceil(len(out) / max_points)
        out = out[::step]
    return out


def _parse_ts(value: Any):
    from datetime import datetime

    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _epoch_bucket(value: Any, seconds: int) -> int:
    from datetime import datetime

    dt = _parse_ts(value) or datetime(1970, 1, 1)
    return int(dt.timestamp()) // max(1, int(seconds))


def _bucket_ts(value: Any, key: int, seconds: int) -> str:
    """桶的左边界时间（不与第一条实际数据对齐，便于 X 轴等距）。"""
    from datetime import datetime

    dt = _parse_ts(value) or datetime(1970, 1, 1)
    begin = dt.fromtimestamp(key * max(1, int(seconds)))
    return begin.strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# 控制图
# ============================================================
def control_chart(
    values: Iterable[Any],
    *,
    points: Sequence[dict[str, Any]] | None = None,
    min_points: int = 8,
    with_rules: bool = True,
) -> dict[str, Any]:
    """I-MR 控制图 + Nelson 判异（薄封装，统一出口，便于替换算法）。

    Args:
        values: 观测值（时间升序）。
        points: 可选的原始点（``[{ts, value}]``），用于把判异下标的 ``ts``
            一起带给前端；缺失时只返回下标。**必须与 ``values`` 一一对应**
            （调用方先按 ``value is not None`` 过滤，再同时传入两边）。

    Returns:
        ``imr_chart()`` 的完整结构，额外附::

            {"violations": [...], "violationCount", "hasRed",
             "hits": [{"index", "ts", "value", "rules"}]}

        并且每个 ``points[i]`` 会补上 ``ts`` —— 控制图必须落在时间轴上，
        缺了 ``ts`` 前端只能拿到一串没有横坐标的数字，图会退化成空态。
    """
    vals = _floats(values)
    chart = imr_chart(vals)
    if chart.get("status") != "ok":
        chart.update({"violations": [], "violationCount": 0, "hasRed": False, "hits": []})
        return chart

    # 把原始点的时间拷到控制图点位上（长度一致，顺序一致）
    # 长度不一致说明调用方没有按 value 过滤原始点，宁可整体不贴 ts，
    # 也不要贴出错位的时间轴。
    chart_points = chart.get("points") or []
    if points and len(points) == len(chart_points):
        for i, pt in enumerate(chart_points):
            ts = points[i].get("ts")
            if ts:
                pt["ts"] = ts

    res = evaluate(chart, min_points=min_points, with_rules=with_rules)
    hits: list[dict[str, Any]] = []
    if res.get("status") == "ok":
        idx_rules: dict[int, list[str]] = {}
        for v in res.get("violations") or []:
            for i in v.get("indices") or ():
                idx_rules.setdefault(int(i), []).append(str(v.get("rule") or ""))
        for i in sorted(idx_rules):
            item: dict[str, Any] = {
                "index": i,
                "value": round(vals[i], 6) if 0 <= i < len(vals) else None,
                "rules": idx_rules[i],
            }
            if points and 0 <= i < len(points):
                item["ts"] = points[i].get("ts")
            hits.append(item)

    chart.update({
        "violations": res.get("violations") or [],
        "violationCount": int(res.get("violationCount") or 0),
        "hasRed": bool(res.get("hasRed")),
        "hits": hits,
    })
    return chart
