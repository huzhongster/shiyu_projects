# -*- coding: utf-8 -*-
"""试运行规范限生成器（``limitClass="provisional"``）。

为什么需要它
------------
本项目 78/78 点位的 ``lsl/usl/target`` 全部为 ``null``：源 CSV 没有公差列，
``mqtt_project/build_dictionary.py`` 把这三个字段写死成 ``None``，
``dict/point_override.json`` 也全是 ``null``。没有规范限就没有 Cp/Cpk，
于是「过程能力」这一整块在图纸/工艺卡录进来之前永远是空的。

为什么不能「拿实测分布反推限、再宣布合格」
------------------------------------------
若令 ``LSL = μ - kσ``、``USL = μ + kσ``，用同一批数据算出来的能力指数是

    Cp = Cpk = (USL - LSL) / 6σ = 2kσ / 6σ = k / 3

``k = 4`` 时恒等于 **1.3333**，与过程好坏完全无关 —— 这是个恒等式，不是结论。

所以本模块的做法是：**派生限冻结在历史基准窗口上**（``baselineStart /
baselineEnd / frozenAt`` 一起入库）。冻结之后新数据与限解耦，``Cpk`` 才是
真正度量漂移的量。同时条目一律标 ``limitClass="provisional"`` +
``requiresReview=True``，``cc_specs.resolve()`` 会给它
``acceptance_allowed=False`` —— 界面只能显示「相对基准偏移」，永不显示
「合格 / 不合格」。等图纸或客户规范到位，用 ``sourceType="drawing"`` 覆盖，
那时才会变成 ``engineering`` 档、才能判合格。

单点位算法（顺序不可调换）
--------------------------
1. 守卫不过 / 开关量 / 工艺枚举 → 跳过
2. ``profile="spc"`` 取数（冻结裁剪 + 长读数剔除 + 重复压并）
3. ``n < min_n`` → 跳过
4. ``center = median(vals)``（不用 mean：单点毛刺会把 mean 拖走）
5. σ 优先 1.4826×MAD（``_spc.sigma_spread``）→ 相邻差中位数/0.9539
   （``_spc.sigma_robust``）→ 移动极差/1.128（``_spc.sigma_from_mr``）
   → 整体 σ（``_spc.stdev``），逐级降级并把实际用的方法写进 ``sigmaMethod``
6. ``k = 3 × target_cpk``（默认 1.33 → 4.0）
7. 原始限 ``[center - kσ, center + kσ]``
8. **物理裁剪**：下界低于 ``conf/cc_physical_bounds.json`` 的 ``min`` 就**丢掉
   下界**（退化成单侧上限规格），上界同理。不给「物理上不存在的限值」发通行证
9. **向外取整**到工程友好刻度（步长取 ``σ/5`` 附近的 1/2/2.5/5×10^e）。
   向外取整保证派生 Cpk ≥ 目标值，且不会恰好落在 1.3333 这个恒等式上
10. 双侧都丢光 / ``hi <= lo`` → 跳过

安全约束
--------
* **绝不覆写** ``limitClass="engineering"`` 或 ``sourceType`` 属于
  drawing/customer/standard/manual 的条目；
* 已存在的 provisional 条目默认跳过，``force=True`` 才覆盖，且覆盖前把旧值
  追加到 ``conf/cc_spec_limits_history.jsonl`` 留痕；
* ``dry_run`` 默认 ``True``；
* 写盘复用 ``cc_specs._atomic_write`` 的 flock + 原子替换，不另起写路径。
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core import samples as _samples
from core.paths import ensure_skill_path
from quality_control import spc as _spc_bridge
from quality_control import stat_utils as _stats

logger = logging.getLogger("quality_control.spec_bootstrap")

TZ8 = timezone(timedelta(hours=8))

#: 物理边界表（与 ``conf/cc_spec_limits.json`` 同目录）
BOUNDS_FILENAME = "cc_physical_bounds.json"

#: 覆盖留痕文件（JSONL，一行一次覆盖）
HISTORY_FILENAME = "cc_spec_limits_history.jsonl"

#: 派生限的默认目标 Cpk（汽车行业常用基线）
DEFAULT_TARGET_CPK = 1.33

#: 派生限的最小样本数：与 CMK 门槛同量级
DEFAULT_MIN_N = 50

#: 这些 sourceType 代表「有工艺依据」，一旦存在就不许自动覆写
_PROTECTED_SOURCES = ("drawing", "customer", "standard", "manual")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _num(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _now_text() -> str:
    return datetime.now(tz=TZ8).strftime("%Y-%m-%d %H:%M:%S")


def _median(vals: Sequence[float]) -> Optional[float]:
    if not vals:
        return None
    import statistics

    return float(statistics.median(vals))


def _conf_dir():
    """``conf/`` 目录（借 ``cc_specs.spec_path()`` 避免重复实现路径解析）。"""
    ensure_skill_path()
    import cc_specs  # type: ignore

    return cc_specs.spec_path().parent


def _bounds_doc() -> Dict[str, Any]:
    """读物理边界表；缺失/损坏一律返回 ``{}``（等于不裁剪）。"""
    try:
        p = _conf_dir() / BOUNDS_FILENAME
    except Exception as exc:  # noqa: BLE001
        logger.warning("定位 conf 目录失败，跳过物理裁剪 | %s", exc)
        return {}
    if not p.exists():
        logger.info("物理边界表不存在（%s），本次不做裁剪", p)
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("物理边界表解析失败，跳过裁剪 | %s", exc)
        return {}


def _bounds_for(point: Dict[str, Any], doc: Dict[str, Any]
                ) -> Tuple[Optional[float], Optional[float], str]:
    """返回 ``(min, max, 来源说明)``；``None`` 表示该侧不裁剪。"""
    code = str(point.get("paramCode") or "").strip().upper()
    over = ((doc.get("paramOverrides") or {}).get(code) or {})
    if isinstance(over, dict) and over:
        return (_num(over.get("min")), _num(over.get("max")),
                f"paramOverride:{code}")
    q = str(point.get("physicalQuantity") or "").strip().lower()
    ent = ((doc.get("physicalQuantity") or {}).get(q) or {})
    if isinstance(ent, dict) and ent:
        return _num(ent.get("min")), _num(ent.get("max")), f"physicalQuantity:{q}"
    return None, None, "none"


def _skipped_quantity(point: Dict[str, Any], doc: Dict[str, Any]) -> Optional[str]:
    """该点位是否属于「不做能力分析」的物理量（开关量 / 工艺枚举）。"""
    q = str(point.get("physicalQuantity") or "").strip().lower()
    skip = {str(x).strip().lower() for x in (doc.get("skipPhysicalQuantity") or [])}
    return q if q and q in skip else None


def _step_for(sigma: Optional[float]) -> Optional[float]:
    """取整步长：σ 量级的 1/5，吸附到 1 / 2 / 2.5 / 5 × 10^e。"""
    s = _num(sigma)
    if not s or s <= 0:
        return None
    raw = s / 5.0
    exp = math.floor(math.log10(raw))
    base = 10.0 ** exp
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if raw <= m * base:
            return m * base
    return 10.0 * base


def _snap(value: float, step: Optional[float], nd: int, *, down: bool) -> float:
    """把限值**向外**吸附到 ``step`` 的整数倍，并保留 ``nd`` 位小数。"""
    if not step or step <= 0:
        return round(float(value), nd)
    q = float(value) / step
    snapped = (math.floor(q) if down else math.ceil(q)) * step
    return round(snapped, max(nd, 0) + 2)


def _pick_sigma(vals: Sequence[float]) -> Tuple[Optional[float], str, Dict[str, Any]]:
    """逐级降级选一个 σ，并返回实际用的方法名与 ``sigma_basis`` 诊断。"""
    spc = _spc_bridge()
    basis: Dict[str, Any] = {}
    try:
        basis = spc.sigma_basis(list(vals))
    except Exception as exc:  # noqa: BLE001
        logger.debug("sigma_basis 失败 | %s", exc)

    cands = (
        ("mad_spread", basis.get("spread") or _safe(spc.sigma_spread, vals)),
        ("median_moving_range", basis.get("localRobust") or _safe(spc.sigma_robust, vals)),
        ("moving_range", basis.get("local") or _safe(spc.sigma_from_mr, vals)),
        ("overall", _safe(spc.stdev, vals)),
    )
    for name, val in cands:
        v = _num(val)
        if v and v > 0:
            return v, name, basis
    return None, "none", basis


def _safe(fn, vals):
    try:
        return fn(vals)
    except Exception:  # noqa: BLE001
        return None


_HINT_TEXT = {
    "multimodal": "该点位呈双峰/多峰（多工位状态或停机位置混在一起），对称规范限不代表任何单一工艺状态",
    "high_out_ratio": "基准期就有超过 5% 的样本落在派生限之外，说明散射不是单峰正态，限值偏紧",
    "level_shift": "序列存在水平跳变，短期 σ 严重低估总体散射，已改用整体稳健 σ",
    "physically_clamped": "有一侧限值被物理边界裁掉（退化为单侧规格）",
    "one_sided": "只有单侧规范限，Cp / Cpm 不可算，只有单侧的 Cpk",
}


def _review_hint(flags: Sequence[str]) -> str:
    """把标记翻成一句人话，直接给预览表用。"""
    txt = [_HINT_TEXT[f] for f in flags if f in _HINT_TEXT]
    if not txt:
        return "可直接作为试运行限使用；仍不可用于合格判定"
    return "；".join(txt) + "。建议人工确认后再应用"


# ---------------------------------------------------------------------------
# 生成计划（只读，不写盘）
# ---------------------------------------------------------------------------
def plan(device_id: Optional[str] = None,
         params: Optional[Sequence[str]] = None,
         *,
         start: Optional[str] = None,
         stop: Optional[str] = None,
         k: Optional[float] = None,
         target_cpk: float = DEFAULT_TARGET_CPK,
         min_n: int = DEFAULT_MIN_N,
         clamp: bool = True) -> Dict[str, Any]:
    """为可分析点位生成试运行规范限**草案**（不写盘）。

    Args:
        device_id: 只处理该设备；``None`` 表示全部设备
        params: 只处理这些点位编码；``None`` 表示全部
        start / stop: 基准窗口；都给时用它们，否则用库里实际可用范围
        k: 限宽系数；``None`` 时按 ``3 × target_cpk`` 推算
        target_cpk: 目标 Cpk（默认 1.33 → k=4.0）
        min_n: 最小样本数（默认 50，与 CMK 门槛同量级）
        clamp: 是否启用物理裁剪（默认 True）

    Returns:
        ``{generated_at, k, target_cpk, min_n, clamp, window, total,
        analyzable, items[], skipped[], bounds_source}``
    """
    from core import ts_source

    kk = _num(k)
    tcpk = _num(target_cpk) or DEFAULT_TARGET_CPK
    if not kk or kk <= 0:
        kk = 3.0 * tcpk

    want = {str(p).strip().upper() for p in (params or []) if str(p).strip()}
    bdoc = _bounds_doc() if clamp else {}

    # 基准窗口解析一次，避免每个点位都去查一次 data_range()
    if start and stop:
        win: Optional[Tuple[str, str]] = (start, stop)
        win_source = "explicit"
    else:
        try:
            dr = ts_source.data_range()
            win = (dr.get("first"), dr.get("last")) if dr.get("first") else None
            win_source = "data_range"
        except Exception as exc:  # noqa: BLE001
            logger.warning("取数据可用范围失败，按全量处理 | %s", exc)
            win, win_source = None, "unavailable"

    try:
        devices = ts_source.list_devices()["devices"]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"设备字典不可用：{exc}") from exc
    if device_id:
        one = ts_source.resolve_device(device_id)
        devices = [one]

    items: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for dev in devices:
        did = str(dev.get("deviceId") or "")
        if not did:
            continue
        try:
            listing = ts_source.list_points(did, with_guard=True)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"device_id": did, "param": None,
                            "reason": f"点位清单不可用：{exc}"})
            continue

        for pt in listing.get("points") or []:
            code = str(pt.get("paramCode") or "").strip().upper()
            if want and code not in want:
                continue
            item, skip = _plan_one(did, pt, win, kk, tcpk, min_n, bdoc, clamp)
            if item:
                items.append(item)
            elif skip:
                skipped.append(skip)

    items.sort(key=lambda r: (r["device_id"], r["param"]))
    return {
        "generated_at": _now_text(),
        "k": kk,
        "target_cpk": tcpk,
        "min_n": int(min_n),
        "clamp": bool(clamp),
        "window": {"start": win[0] if win else None,
                   "end": win[1] if win else None,
                   "source": win_source},
        "bounds_source": BOUNDS_FILENAME if clamp else None,
        "total": len(items) + len(skipped),
        "analyzable": len(items),
        "items": items,
        "skipped": skipped,
    }


def _plan_one(did: str, pt: Dict[str, Any], win: Optional[Tuple[str, str]],
              kk: float, tcpk: float, min_n: int, bdoc: Dict[str, Any],
              clamp: bool) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    code = str(pt.get("paramCode") or "").strip().upper()

    def skip(reason: str) -> Tuple[None, Dict[str, Any]]:
        return None, {"device_id": did, "param": code, "reason": reason}

    # ① 守卫：恒定 / 全无效 / 无变化 / 开关量 → 本来就不该有规范限
    guard = pt.get("guard") or {}
    if guard.get("skip"):
        return skip(f"不可分析（{guard.get('code')}）：{guard.get('reason')}")

    skip_q = _skipped_quantity(pt, bdoc)
    if skip_q:
        return skip(f"物理量 {skip_q} 不做能力分析（见 cc_physical_bounds.json）")

    # ② 取数（spc 口径）
    try:
        pairs, pinfo = _samples.load(did, code,
                                     win[0] if win else None,
                                     win[1] if win else None, profile="spc")
    except Exception as exc:  # noqa: BLE001
        return skip(f"取数失败：{type(exc).__name__}: {exc}")

    vals = [float(v) for _, v in pairs]
    n = len(vals)
    if n < min_n:
        return skip(f"清洗后仅 {n} 个有效样本，少于 {min_n} 个")

    # ③ 中心与 σ
    center = _median(vals)
    if center is None:
        return skip("中位数不可计算")
    sigma, smethod, basis = _pick_sigma(vals)
    if not sigma or sigma <= 0:
        return skip("无法估计 σ（样本可能恒定或全是重复上报）")

    # ④ 原始限 + 物理裁剪
    lo: Optional[float] = center - kk * sigma
    hi: Optional[float] = center + kk * sigma
    bmin, bmax, bsrc = _bounds_for(pt, bdoc) if clamp else (None, None, "none")
    clamped_lo = clamped_hi = None
    if clamp:
        if bmin is not None and lo < bmin:
            clamped_lo, lo = lo, None
        if bmax is not None and hi > bmax:
            clamped_hi, hi = hi, None
    if lo is None and hi is None:
        return skip("两侧都被物理边界裁掉，无法给出有效限")

    # ⑤ 向外取整
    nd = int(pt.get("decimals") if isinstance(pt.get("decimals"), int) else 3)
    nd = min(max(nd, 0), 6)
    step = _step_for(sigma)
    if lo is not None:
        lo = _snap(lo, step, nd, down=True)
    if hi is not None:
        hi = _snap(hi, step, nd, down=False)
    target = round(center, nd)
    if lo is not None and hi is not None and hi <= lo:
        return skip(f"取整后区间非法（lo={lo} hi={hi}）")

    # ⑥ 基准期体检（只用于提示，不参与决策）
    cap: Dict[str, Any] = {}
    try:
        cap = _stats.capability_indices(vals, usl=hi, lsl=lo)
    except Exception as exc:  # noqa: BLE001
        logger.debug("基准 Cpk 计算失败 | %s/%s | %s", did, code, exc)
    above = sum(1 for v in vals if hi is not None and v > hi)
    below = sum(1 for v in vals if lo is not None and v < lo)
    out_ratio = (above + below) / n if n else None
    sided = "two" if (lo is not None and hi is not None) else ("upper" if hi is not None else "lower")

    # ⑦ 体检标记：派生限只是「按实测散射画的一个冻结带」，这些标记告诉工程师
    #    该点位适不适合用对称带、基准期本身超限多少 —— 都不改变给出的限值
    modality: Dict[str, Any] = {}
    try:
        modality = _spc_bridge().modality(vals) or {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("modality 失败 | %s/%s | %s", did, code, exc)
    flags: List[str] = []
    if modality.get("bimodal"):
        flags.append("multimodal")
    if out_ratio is not None and out_ratio > 0.05:
        flags.append("high_out_ratio")
    if basis.get("levelShift"):
        flags.append("level_shift")
    if clamped_lo is not None or clamped_hi is not None:
        flags.append("physically_clamped")
    if sided != "two":
        flags.append("one_sided")

    lsl_txt = "—" if lo is None else str(lo)
    usl_txt = "—" if hi is None else str(hi)
    remark = (
        f"派生限（试运行）：基准 {win[0] if win else '全量'} ~ {win[1] if win else '全量'}，"
        f"n={n}，center=median={round(center, nd)}，σ={round(sigma, 6)}（{smethod}），"
        f"k={kk:g}（目标 Cpk {tcpk:g}）→ LSL={lsl_txt} / USL={usl_txt}。"
        f"本条由脚本自动生成并冻结，**不得用于合格判定**；"
        f"拿到图纸/客户规范后请用 sourceType=drawing 覆盖。"
    )

    return {
        "device_id": did,
        "param": code,
        "param_name": pt.get("propertyName"),
        "unit": pt.get("unit"),
        "decimals": nd,
        "n": n,
        "center": round(center, nd),
        "sigma": round(sigma, 6),
        "sigma_method": smethod,
        "sigma_classic": round(_num(_safe(_spc_bridge().stdev, vals)) or 0.0, 6),
        "level_shift": bool(basis.get("levelShift")),
        "k": kk,
        "target_cpk": tcpk,
        "lsl": lo,
        "usl": hi,
        "target": target,
        "sided": sided,
        "step": step,
        "clamped_lsl": clamped_lo,
        "clamped_usl": clamped_hi,
        "bounds_source": bsrc,
        "baseline_start": win[0] if win else None,
        "baseline_end": win[1] if win else None,
        "baseline_out_ratio": out_ratio,
        "baseline_out_above": above,
        "baseline_out_below": below,
        "baseline_cpk": _num(cap.get("cpk")),
        "baseline_cp": _num(cap.get("cp")),
        "baseline_grade": cap.get("grade"),
        "modality": {"bimodal": bool(modality.get("bimodal")),
                     "reason": modality.get("reason")},
        "flags": flags,
        "review_hint": _review_hint(flags),
        "pipeline_info": pinfo,
        "current_limit_class": pt.get("limit_class"),
        "current_has_spec": bool(pt.get("has_spec")),
        "remark": remark,
    }, None


# ---------------------------------------------------------------------------
# 落盘
# ---------------------------------------------------------------------------
def _append_history(rows: List[Dict[str, Any]]) -> Optional[str]:
    """把被覆盖的旧值追加到 JSONL 留痕文件（失败不阻断写入）。"""
    if not rows:
        return None
    try:
        p = _conf_dir() / HISTORY_FILENAME
        with p.open("a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        return str(p)
    except Exception as exc:  # noqa: BLE001
        logger.warning("规范限覆盖留痕失败（不阻断）| %s", exc)
        return None


def _is_protected(raw: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(raw, dict):
        return False
    lc = str(raw.get("limitClass") or "").strip().lower()
    if lc == "engineering":
        return True
    st = str(raw.get("sourceType") or "").strip().lower()
    return st in _PROTECTED_SOURCES


def apply(plan_result: Dict[str, Any],
          *,
          keys: Optional[Sequence[str]] = None,
          actor: str = "bootstrap",
          force: bool = False,
          dry_run: bool = True) -> Dict[str, Any]:
    """把 :func:`plan` 的结果写入 ``conf/cc_spec_limits.json``。

    Args:
        plan_result: :func:`plan` 的返回值
        keys: 只应用这些 ``设备号|点位`` 键；``None`` 表示全部
        actor: 写进 ``updatedBy``
        force: 允许覆盖已存在的试运行限
        dry_run: 默认 ``True`` —— 只报告将要发生什么，不写盘

    Returns:
        ``{dry_run, total, applied, skipped[], written[], history_path}``
    """
    ensure_skill_path()
    import cc_specs  # type: ignore

    wanted = {str(k).strip() for k in (keys or []) if str(k).strip()}
    items = plan_result.get("items") or []

    written: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    history_rows: List[Dict[str, Any]] = []

    for it in items:
        dev, par = it["device_id"], it["param"]
        k = cc_specs.key(dev, par)
        if wanted and k not in wanted:
            continue

        raw = cc_specs.get(dev, par)
        if _is_protected(raw):
            skipped.append({"key": k, "reason": "已存在工程规范限，不覆写"})
            continue
        if raw and not force:
            skipped.append({"key": k, "reason": "已存在试运行规范限，加 force 才覆盖"})
            continue
        if it.get("lsl") is None and it.get("usl") is None:
            skipped.append({"key": k, "reason": "两侧限值均为空"})
            continue

        revision = int((raw or {}).get("revision") or 0) + 1
        payload = {
            "lsl": it.get("lsl"),
            "usl": it.get("usl"),
            "target": it.get("target"),
            "unit": it.get("unit"),
            "sourceType": "derived",
            "limitClass": "provisional",
            "requiresReview": True,
            "enabled": True,
            "autoGenerated": True,
            "remark": it.get("remark"),
            "baselineStart": it.get("baseline_start"),
            "baselineEnd": it.get("baseline_end"),
            "frozenAt": _now_text(),
            "revision": revision,
            "k": it.get("k"),
            "targetCpk": it.get("target_cpk"),
            "baselineN": it.get("n"),
            "baselineOutRatio": it.get("baseline_out_ratio"),
            "sigmaMethod": it.get("sigma_method"),
        }

        if dry_run:
            written.append({"key": k, "would_write": payload,
                            "overwrite": bool(raw)})
            continue

        if raw:
            history_rows.append({"key": k, "replaced_at": _now_text(),
                                 "replaced_by": actor, "previous": raw})
        try:
            res = cc_specs.upsert(dev, par, payload, actor=actor)
            written.append({"key": k, "created": res.get("created"),
                            "spec": res.get("spec")})
        except Exception as exc:  # noqa: BLE001
            skipped.append({"key": k, "reason": f"写入失败：{type(exc).__name__}: {exc}"})

    history_path = None if dry_run else _append_history(history_rows)
    return {
        "dry_run": bool(dry_run),
        "total": len(items),
        "applied": len(written),
        "written": written,
        "skipped": skipped,
        "history_path": history_path,
        "note": ("dry_run=True：本次只生成预览，未写盘。" if dry_run else
                 f"已写入 {len(written)} 条试运行规范限（limitClass=provisional，"
                 "不可用于合格判定）。"),
    }


# ---------------------------------------------------------------------------
# 覆盖率汇总
# ---------------------------------------------------------------------------
def coverage(device_id: Optional[str] = None) -> Dict[str, Any]:
    """按设备汇总点位的规范限覆盖情况（含工程/试运行/未配置三档）。"""
    from core import ts_source

    try:
        devices = ts_source.list_devices()["devices"]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"设备字典不可用：{exc}") from exc
    if device_id:
        devices = [ts_source.resolve_device(device_id)]

    rows: List[Dict[str, Any]] = []
    totals = {"point_count": 0, "analyzable_count": 0, "engineering_count": 0,
              "provisional_count": 0, "missing_count": 0, "has_spec_count": 0}
    for dev in devices:
        did = str(dev.get("deviceId") or "")
        try:
            listing = ts_source.list_points(did, with_guard=True)
        except Exception:  # noqa: BLE001
            continue
        row = {"device_id": did, "device_name": dev.get("deviceName"),
               "point_count": 0, "analyzable_count": 0,
               "engineering_count": 0, "provisional_count": 0,
               "missing_count": 0, "has_spec_count": 0}
        for pt in listing.get("points") or []:
            row["point_count"] += 1
            guard = pt.get("guard") or {}
            if not guard.get("skip"):
                row["analyzable_count"] += 1
            if not pt.get("has_spec"):
                row["missing_count"] += 1
                continue
            row["has_spec_count"] += 1
            if pt.get("limit_class") == "engineering":
                row["engineering_count"] += 1
            else:
                row["provisional_count"] += 1
        rows.append(row)
        for k in totals:
            totals[k] += int(row.get(k) or 0)

    totals["coverage"] = (round(totals["has_spec_count"] / totals["point_count"], 4)
                          if totals["point_count"] else 0.0)
    return {"devices": rows, "totals": totals,
            "note": ("工程规范限可判合格；试运行规范限由实测基准反推并冻结，"
                     "只能看「相对基准偏移」，不能判合格。")}


__all__ = ["plan", "apply", "coverage", "DEFAULT_TARGET_CPK", "BOUNDS_FILENAME"]
