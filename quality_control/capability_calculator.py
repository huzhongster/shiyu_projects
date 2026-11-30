# -*- coding: utf-8 -*-
"""能力指数计算引擎（CPK / CMK）。

与源项目（``deepagent_plc/quality_control/capability_calculator.py``）的差异
----------------------------------------------------------------------------
源项目：

    spec = repo.get_specification_for_calc(...)
    if not spec:  raise ValueError("未配置规范限")
    → 路由 400

本项目：**软失败**。没有规范限不是「客户端错误」，而是「数据还没准备好」：

    {"success": False, "status": "spec_missing", "reference_only": True,
     "suggested_limits": {...}, "cpk_value": None, ...}

原因有两个：

1. 长城项目 78 个点位**当前全部没有规范限**（图纸/工艺卡还没录入），
   如果照搬源项目，整个质量接口会在配置完成前 100% 返回 400，
   前端和子代理都没法用；
2. 用 400 表达「等你配置」会把这种状态混进真正的参数错误里，
   让 P4 的 ``capability_analysis`` 子代理无法区分「该提示工艺员补数据」
   和「用户问错了设备」。

所以：HTTP 200 + ``status`` 区分状态，同时**绝不**拿实测分布反推的参考限
冒充规范限 —— 参考限单独放在 ``suggested_limits`` 里，且 ``cpk_value`` 保持
``None``。

样本口径
--------
样本一律走 ``core.samples.load(profile="spc")``（冻结裁剪 / 长读数剔除 /
重复压并）。用原始读数算 Cpk 会把停机累计值算进 σ，得到毫无意义的结论。

时间窗口
--------
默认 ``window="-30d"``。但本项目时序库目前**只有 2026-08-01 一天数据**，
而系统时间已经走到 2026-11，``-30d`` 会取空。因此实现里带一个显式降级：
窗口内样本不足时自动改用库里**实际可用范围**，并在响应里标
``window_fallback=true`` + ``note`` 说明。绝不静默换窗口。
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from core import samples as _samples
from core.paths import ensure_skill_path
from quality_control import spc as _spc_bridge
from quality_control import stat_utils as _stats

logger = logging.getLogger("quality_control.capability_calculator")

TZ8 = timezone(timedelta(hours=8))

#: CPK 最小样本数（源项目同名常量）
CPK_MIN_SAMPLE = 20

#: CMK 最小样本数（设备验收要求更严，取源项目同名常量）
CMK_MIN_SAMPLE = 50

#: 状态码
STATUS_OK = "ok"
STATUS_SPEC_MISSING = "spec_missing"
STATUS_INSUFFICIENT = "insufficient_samples"
STATUS_NOT_ANALYZABLE = "not_analyzable"
STATUS_ERROR = "error"

#: 规范限来源 → 落库短名（与 DDL 注释 'conf/override/dictionary' 对齐）
_SPEC_SOURCE_SHORT = {
    "conf_spec_limits": "conf",
    "point_override": "override",
    "point_dictionary": "dictionary",
    "missing": None,
}

_WINDOW_RE = re.compile(r"^\s*(-?)\s*(\d+(?:\.\d+)?)\s*([smhdw])\s*$", re.IGNORECASE)
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


# ---------------------------------------------------------------------------
# 时间窗口
# ---------------------------------------------------------------------------
def window_range(window: Optional[str],
                 now: Optional[datetime] = None) -> Optional[Tuple[str, str]]:
    """``"-30d"`` / ``"-24h"`` / ``"7d"`` → ``(start, stop)`` 本地时间字符串。

    负数/正数都按「往前推」处理（``"7d"`` 与 ``"-7d"`` 等价），因为对能力计算
    来说「未来窗口」没有意义。无法解析时返回 ``None``（调用方按全量处理）。
    """
    if not window:
        return None
    m = _WINDOW_RE.match(str(window))
    if not m:
        return None
    value = float(m.group(2))
    secs = value * _UNIT_SECONDS[m.group(3).lower()]
    stop = now or datetime.now(tz=TZ8)
    start = stop - timedelta(seconds=secs)
    return (start.strftime("%Y-%m-%d %H:%M:%S"), stop.strftime("%Y-%m-%d %H:%M:%S"))


def _data_range_window() -> Optional[Tuple[str, str]]:
    """库里实际可用的数据范围（用于窗口降级）。"""
    try:
        from core import ts_source

        r = ts_source.data_range()
        if r.get("first") and r.get("last"):
            return (r["first"], r["last"])
    except Exception as exc:  # noqa: BLE001
        logger.warning("取数据可用范围失败 | %s", exc)
    return None


# ---------------------------------------------------------------------------
# σ 口径
# ---------------------------------------------------------------------------
def _sigmas(pairs: List[Tuple[int, float]], vals: List[float],
            index_type: str) -> Dict[str, Any]:
    """按指数类型选两套 σ（组内 / 整体），并如实标出降级。

    * ``CPK``：组内 σ 取 Xbar-R 的 ``r̄/d2``（只含普通原因），整体 σ 取样本标准差；
    * ``CMK``：组内 σ 取**开头 20 个子组**的 ``r̄/d2``（设备短时能力），
      整体 σ 仍是样本标准差。

    这样 ``Cpk`` 与 ``Cmk`` 不再恒等 —— 它们的差别就在于「用全天数据的组内 σ」
    还是「用开头一段的短时 σ」。原先两者共用 ``std(values)``，数值必然相等。
    """
    spc = _spc_bridge()
    out: Dict[str, Any] = {
        "sigma_short": None, "sigma_long": None,
        "sigma_method_short": None, "sigma_method_long": None,
        "sigma_degraded": False, "subgroup_size": None,
        "n_subgroups": None, "short_term": None, "sigma_note": None,
    }
    try:
        out["sigma_long"] = _stats.std(vals) if len(vals) > 1 else None
        out["sigma_method_long"] = "overall"
    except Exception as exc:  # noqa: BLE001
        logger.debug("整体 σ 计算失败 | %s", exc)

    st: Dict[str, Any] = {}
    try:
        if (index_type or "CPK").upper() == "CMK":
            st = spc.sigma_short_term(pairs)
        else:
            st = spc.sigma_within(pairs)
    except Exception as exc:  # noqa: BLE001
        out["sigma_note"] = f"组内 σ 估计失败：{type(exc).__name__}: {exc}"
        st = {}

    if st:
        out.update({
            "sigma_short": st.get("value"),
            "sigma_method_short": st.get("method"),
            "sigma_degraded": bool(st.get("degraded")),
            "subgroup_size": st.get("subgroup_size"),
            "n_subgroups": st.get("n_subgroups"),
            "short_term": st if (index_type or "CPK").upper() == "CMK" else None,
        })
        if st.get("degraded") and st.get("reason"):
            out["sigma_note"] = f"组内 σ 降级为 {st.get('method')}：{st.get('reason')}"

    if not out["sigma_short"]:
        # 组内 σ 估不出来 → 退回整体 σ，但必须标 degraded，不能让界面以为
        # 「Cp 与 Pp 的差别分析过了」
        out["sigma_short"] = out["sigma_long"]
        out["sigma_method_short"] = "overall"
        out["sigma_degraded"] = True
        if not out["sigma_note"]:
            out["sigma_note"] = "组内 σ 不可估计，已退回整体 σ（Cp/Cpk 与 Pp/Ppk 数值相同）"

    # ── 可信度闸门 ──
    # 子组在这里是「采集节奏下的相邻读数」。压铸这类点位是「平台 + 跳变」型：
    # 一个节拍内几十个读数几乎完全相同，r̄/d2 会把 σ 压到接近 0，
    # 于是 Cp 算出 21 这种荒谬值。判据：组内 σ 不到整体 σ 的 1/3
    # （等价于 Cp > 3×Pp）说明子组划分已不满足「只含普通原因」，
    # 退回整体 σ，并把原始值留在 sigma_short_raw 里供追溯。
    s_s, s_l = out["sigma_short"], out["sigma_long"]
    if s_s and s_l and s_l > 0 and s_s < s_l / 3.0:
        out["sigma_short_raw"] = s_s
        out["sigma_method_short_raw"] = out["sigma_method_short"]
        out["sigma_short"] = s_l
        out["sigma_method_short"] = "overall"
        out["sigma_degraded"] = True
        out["sigma_note"] = (
            f"组内 σ（{s_s:.4g}）不到整体 σ（{s_l:.4g}）的 1/3，"
            "说明子组内读数近似重复、组内 σ 已失去意义，"
            "已退回整体 σ。此时 Cp≈Pp、Cpk≈Ppk，看 Cpk 即可。"
        )
    return out


def evaluate_capability(vals: List[float], pairs: List[Tuple[int, float]],
                        spec: Dict[str, Any],
                        index_type: str = "CPK") -> Dict[str, Any]:
    """纯能力评价（不含取数 / 守卫 / 落库），供单点计算与聚合视图复用。

    Returns:
        ``{cap, sigmas}``；``cap`` 是 :func:`stat_utils.capability_indices`
        的结果（含 ``cp/cpk/cpu/cpl/pp/ppk/cpm/sigma_short/sigma_long``）。
    """
    sig = _sigmas(pairs, vals, index_type)
    cap = _stats.capability_indices(
        vals, usl=spec.get("usl"), lsl=spec.get("lsl"),
        sigma_short=sig.get("sigma_short"), sigma_long=sig.get("sigma_long"),
        target=spec.get("target"),
        method_short=sig.get("sigma_method_short"),
        method_long=sig.get("sigma_method_long"),
    )
    return {"cap": cap, "sigmas": sig}


# ---------------------------------------------------------------------------
# 单点位能力指数
# ---------------------------------------------------------------------------
def calculate_capability_index(
    device_id: str,
    metric_field: str,
    bucket: Optional[str] = None,
    *,
    index_type: str = "CPK",
    phase: str = "production",
    window: Optional[str] = "-30d",
    start: Optional[str] = None,
    stop: Optional[str] = None,
    sample_size: Optional[int] = None,
    material_batch: Optional[str] = None,
    operator_id: Optional[str] = None,
    source: str = "api",
    persist: bool = True,
    _pairs: Optional[List[Tuple[int, float]]] = None,
    _pinfo: Optional[Dict[str, Any]] = None,
    _rng: Optional[Tuple[str, str]] = None,
) -> Dict[str, Any]:
    """计算某设备点位的过程能力指数并（默认）落库。

    Args:
        device_id: 设备号，如 ``SP-YZ-JQ0443``
        metric_field: 点位参数码，如 ``PW_T_CYC``（长城侧叫 ``param``）
        bucket: 时序桶，仅用于落库标注（单产线固定 ``changcheng_line_ts``）
        index_type: ``CPK``（量产能力）或 ``CMK``（设备能力）
        phase: ``production`` / ``commissioning``
        window: 相对窗口，如 ``-30d`` / ``-24h``；与 ``start/stop`` 互斥，
            ``start/stop`` 优先
        sample_size: 期望样本数；仅用于**校验**（实际不足会如实报告）
        material_batch / operator_id: 批次与操作员（预留）
        source: ``api`` / ``scheduler`` / ``subagent``
        persist: 是否写 ``cc_capability_index``（算着玩时传 False）

    Returns:
        见模块 docstring。``status`` 取值：``ok`` / ``spec_missing`` /
        ``insufficient_samples`` / ``not_analyzable`` / ``error``。

        ``cpk_value`` 只有在 ``status == "ok"`` 时才是数字，
        其余情况一律 ``None`` —— 不给"看起来像结论"的数字。

    ``index_type`` 可取 ``CPK`` / ``CMK`` / ``CP`` / ``PP`` / ``PPK``：
    前两个是量产能力与设备能力（两种不同的 σ 口径），后三个是同一个点位的
    Cp / Pp / Ppk 读数。它们**共用一次计算**，只是把哪个数放到 ``index_type``
    对应的位置。``CP`` / ``PP`` / ``PPK`` 没有独立快照列，因此强制
    ``persist=False``（不往 CPK 行里塞长期指数，否则趋势图会把两种口径混在一起）。
    """
    it = (index_type or "CPK").strip().upper()
    if it not in ("CPK", "CMK", "CP", "PP", "PPK"):
        it = "CPK"
    if it in ("CP", "PP", "PPK"):
        persist = False
    min_n = CMK_MIN_SAMPLE if it == "CMK" else CPK_MIN_SAMPLE
    spc = _spc_bridge()

    out: Dict[str, Any] = {
        "success": False,
        "status": STATUS_ERROR,
        "device_id": device_id,
        "metric_field": metric_field,
        "param": metric_field,
        "bucket": bucket,
        "index_type": it,
        "phase": phase,
        "profile": "spc",
        "sample_size": 0,
        "required_sample": min_n,
        "cpk_value": None,
        "cp_value": None,
        "cpu_value": None,
        "cpl_value": None,
        "pp_value": None,
        "ppk_value": None,
        "cpm_value": None,
        "cm_value": None,
        "cmk_value": None,
        "cmk_acceptance": None,
        "cmk_verdict": None,
        "mean_value": None,
        "sigma_value": None,
        "sigma_short": None,
        "sigma_long": None,
        "sigma_method": None,
        "sigma_method_short": None,
        "sigma_method_long": None,
        "sigma_degraded": False,
        "sigma_note": None,
        "subgroup_size": None,
        "n_subgroups": None,
        "short_term": None,
        "target": None,
        "lsl": None,
        "usl": None,
        "capability_level": "unknown",
        "level_label": "未计算",
        "grade": None,
        "spec_source": None,
        "reference_only": False,
        "window_start": None,
        "window_end": None,
        "window_fallback": False,
        "record_id": None,
        "suggested_limits": None,
        "caveats": [],
        "confidence": None,
        "checks": {},
        "note": None,
    }

    # ── 0. 校验设备/点位存在（未知设备/点位 → 404，不是"样本不足"）──
    from core import ts_source

    meta = ts_source.point_meta(device_id, metric_field)
    out["param_name"] = meta.get("propertyName")
    out["unit"] = meta.get("unit")
    out["value_mode"] = meta.get("valueMode")

    # ── 1. 规范限 ──
    from quality_control import quality_repo

    spec = quality_repo.get_specification_for_calc(device_id, metric_field, bucket)
    out["spec"] = spec
    out["lsl"], out["usl"] = spec.get("lsl"), spec.get("usl")
    out["target"] = spec.get("target")
    out["spec_source"] = _SPEC_SOURCE_SHORT.get(spec.get("source"))
    out["spec_has_spec"] = bool(spec.get("has_spec"))
    out["limit_class"] = spec.get("limit_class")
    out["limit_class_label"] = spec.get("limit_class_label")
    # 试运行限（由实测基准反推并冻结）只允许看「相对基准偏移」，不允许判合格
    out["acceptance_allowed"] = bool(spec.get("acceptance_allowed"))

    # ── 2. 取样本 ──
    rng = (start, stop) if (start and stop) else window_range(window)
    if _pairs is not None:
        # 调用方已经取过样本（分布图 / 点位画像要在同一窗口里同时算 CPK 与 CMK），
        # 直接复用 —— 否则同一个请求会把 InfluxDB 查两遍（缺陷 D7）
        pairs = list(_pairs)
        pinfo = dict(_pinfo or {})
        if _rng:
            rng = _rng
        out["pipeline_info"] = pinfo
    else:
        pairs, pinfo = _samples.load(device_id, metric_field,
                                     rng[0] if rng else None,
                                     rng[1] if rng else None, profile="spc")
        out["pipeline_info"] = pinfo

        if len(pairs) < min_n and not (start and stop):
            # 窗口内不够 → 改用库里实际可用范围（显式标记，绝不静默换窗口）
            fb = _data_range_window()
            if fb and (not rng or fb != rng):
                pairs2, pinfo2 = _samples.load(device_id, metric_field, fb[0], fb[1],
                                               profile="spc")
                if len(pairs2) > len(pairs):
                    pairs, pinfo = pairs2, pinfo2
                    rng = fb
                    out["window_fallback"] = True
                    out["pipeline_info"] = pinfo

    vals = [v for _, v in pairs]
    out["sample_size"] = len(vals)
    if pairs:
        out["window_start"] = _ms_text(pairs[0][0])
        out["window_end"] = _ms_text(pairs[-1][0])

    # ── 3. 守卫：能不能出结论 ──
    ready = _samples.readiness(device_id, metric_field,
                               rng[0] if rng else None,
                               rng[1] if rng else None) if vals else None
    if ready is not None:
        out["guard"] = ready.get("guard")
        if not ready.get("analyzable"):
            out["status"] = STATUS_NOT_ANALYZABLE
            out["note"] = (f"该点位不适合做能力分析：{ready['guard'].get('reason')}。"
                           f"建议：{ready['guard'].get('hint')}")
            return out

    if len(vals) < min_n:
        out["status"] = STATUS_INSUFFICIENT
        out["note"] = (f"清洗后仅 {len(vals)} 个有效样本，少于 {it} 要求的 {min_n} 个，"
                       f"不出结论。请扩大时间范围。")
        out["suggested_limits"] = _safe_suggested(vals)
        return out

    if sample_size and len(vals) < int(sample_size):
        out["note"] = (f"请求样本数 {sample_size}，实际可用 {len(vals)}；"
                       f"已按实际样本计算。")

    # ── 4. 没有规范限 → 软失败 + 参考限 ──
    if not spec.get("has_spec"):
        out["status"] = STATUS_SPEC_MISSING
        out["reference_only"] = True
        out["suggested_limits"] = _safe_suggested(vals)
        out["mean_value"] = _stats.mean(vals)
        out["sigma_value"] = _stats.std(vals)
        out["note"] = (
            "未配置规范限（LSL/USL），CPK/CMK 不可计算。"
            "suggested_limits 是由实测分布反推的**参考限**，"
            "只能用于判断过程稳定性，不能当规范限用。"
            "正式规范限请录入 conf/cc_spec_limits.json。"
        )
        return out

    # ── 5. 正式计算 ──
    try:
        ev = evaluate_capability(vals, pairs, spec, it)
        cap = ev["cap"]
        sig = ev["sigmas"]
    except ValueError as exc:
        out["status"] = STATUS_ERROR
        out["note"] = f"规范限非法：{exc}"
        return out

    level = cap.get("capability_level") or "unknown"
    caveats, checks = _caveats(vals)
    out.update({
        "success": True,
        "status": STATUS_OK,
        "cpk_value": cap.get("cpk"),
        "cp_value": cap.get("cp"),
        "cpu_value": cap.get("cpu"),
        "cpl_value": cap.get("cpl"),
        "pp_value": cap.get("pp"),
        "ppk_value": cap.get("ppk"),
        "cpm_value": cap.get("cpm"),
        "mean_value": cap.get("mean"),
        # sigma_value 与本次指数配套：CPK 看组内 σ，CMK 看短时 σ，
        # 两者都另存进 sigma_short / sigma_long，避免「一个 σ 打天下」
        "sigma_value": cap.get("sigma_short"),
        "sigma_short": cap.get("sigma_short"),
        "sigma_long": cap.get("sigma_long"),
        "sigma_method": cap.get("sigma_method_short"),
        "sigma_method_short": cap.get("sigma_method_short"),
        "sigma_method_long": cap.get("sigma_method_long"),
        "sigma_degraded": bool(sig.get("sigma_degraded")),
        "sigma_note": sig.get("sigma_note"),
        "subgroup_size": sig.get("subgroup_size"),
        "n_subgroups": sig.get("n_subgroups"),
        "short_term": sig.get("short_term"),
        "capability_level": level,
        "level_label": cap.get("level_label"),
        "grade": cap.get("grade"),
        "computable": cap.get("computable"),
        "reason": cap.get("reason"),
        "thresholds": cap.get("thresholds"),
        "caveats": caveats,
        "checks": checks,
        "confidence": "low" if caveats else "normal",
    })
    if it == "CMK":
        # Cmk = 用**短时** σ 算出来的 Cpk；Cm = 对应的 Cp。
        # 与 cpk_value 同源不同 σ，所以两个数不再相等（缺陷 D4 的修法）。
        out["cm_value"] = cap.get("cp")
        out["cmk_value"] = cap.get("cpk")
        out["cmk_acceptance"] = _stats.CMK_ACCEPTANCE
        out["cmk_verdict"] = _stats.cmk_verdict(cap.get("cpk"))
        out["verdict_allowed"] = out["acceptance_allowed"]
    if not cap.get("computable"):
        out["success"] = False
        out["status"] = STATUS_NOT_ANALYZABLE
        out["note"] = f"不可计算：{cap.get('reason')}"
        return out

    out["note"] = (
        f"{it} 基于 {len(vals)} 个 spc 口径样本；"
        f"规范限来源 {spec.get('source_label')}"
        f"（{out.get('limit_class_label') or '未配置'}）；"
        f"判级 {cap.get('grade')}（{level}）。"
        f"σ 口径：组内 {out['sigma_method_short']}={_fmt(out['sigma_short'])}，"
        f"整体 {out['sigma_method_long']}={_fmt(out['sigma_long'])}。"
    )
    if not out["acceptance_allowed"]:
        out["note"] += (" 注意：该规范限不是工程规范限，本指数只能用于观察"
                        "相对基准的偏移，**不得用于合格判定**。")
    if sig.get("sigma_degraded") and sig.get("sigma_note"):
        out["note"] += f" {sig['sigma_note']}。"
    if caveats:
        out["note"] += (f" 注意：该点位有 {len(caveats)} 项前提不满足"
                        f"（{'/'.join(c['code'] for c in caveats)}），"
                        f"以上指数只是算术结果，不能当能力结论用。")

    # ── 6. 落库 ──
    if persist:
        try:
            out["record_id"] = quality_repo.save_capability_index({
                "device_id": device_id,
                "param": metric_field,
                "bucket": bucket,
                "index_type": it,
                "phase": phase,
                "cpk_value": out["cpk_value"],
                "cp_value": out["cp_value"],
                "cpu_value": out["cpu_value"],
                "cpl_value": out["cpl_value"],
                "cm_value": out["cm_value"],
                "cmk_value": out["cmk_value"],
                "mean_value": out["mean_value"],
                "sigma_value": out["sigma_value"],
                "sigma_short": out["sigma_short"],
                "sigma_long": out["sigma_long"],
                "sigma_method": out["sigma_method"],
                "lsl": out["lsl"],
                "usl": out["usl"],
                "target": out["target"],
                "sample_size": out["sample_size"],
                "capability_level": level,
                "spec_source": out["spec_source"],
                "profile": "spc",
                "window_start": out["window_start"],
                "window_end": out["window_end"],
                "material_batch": material_batch,
                "operator_id": operator_id,
                "source": source,
            })
        except Exception as exc:  # noqa: BLE001 —— 落库失败不该让计算白算
            logger.error("能力指数落库失败 | %s/%s | %s", device_id, metric_field, exc)
            out["persist_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _ms_text(ms: Any) -> Optional[str]:
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=TZ8).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return None


def _fmt(v: Any, nd: int = 4) -> str:
    """数值进 note 用；``None`` 一律 ``"—"``，绝不写成 0。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "—"
    if f != f:
        return "—"
    return f"{f:.{nd}g}"


def _safe_suggested(vals: List[float]) -> Optional[Dict[str, Any]]:
    """参考限（实测反推）。失败不影响主流程。"""
    if not vals:
        return None
    try:
        return _spc_bridge().suggested_limits(vals)
    except Exception as exc:  # noqa: BLE001
        logger.debug("suggested_limits 计算失败 | %s", exc)
        return None


def _caveats(vals: List[float]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Cp/Cpk 的前提体检。

    算术上``cpk = min((usl-μ)/3σ, (μ-lsl)/3σ)`` 只要 σ>0 就有值，但**有值不等于
    有结论**。技能层（``skills/cc-spc/scripts/capability_readiness.py``）在
    双峰 / 不平稳 / 强自相关时明确给出「不可计算」，本层不能因为"有数"就少一层
    诚实度 —— 所以这里把同样的前提体检做成 ``caveats`` 挂到响应上，
    并给 ``confidence`` 降级。

    Returns:
        ``(caveats, checks)``
    """
    spc = _spc_bridge()
    checks: Dict[str, Any] = {}
    caveats: List[Dict[str, Any]] = []
    if len(vals) < 30:
        return caveats, checks

    try:
        mod = spc.modality(vals)
        checks["modality"] = mod
        if mod.get("bimodal"):
            caveats.append({
                "code": "bimodal",
                "text": (f"样本呈双峰（{mod.get('reason')}），"
                         f"Cp/Cpk 假设单一正态总体，双峰数据算出的指数无工艺意义。"
                         f"应先分层（按模次/班次/批次拆开）再分别计算。"),
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("modality 判定失败 | %s", exc)

    try:
        rho = spc.autocorr1(vals)
        warn = spc.autocorr_warn()
        checks["autocorr1"] = rho
        checks["autocorr_warn"] = warn
        if rho is not None and rho > warn:
            caveats.append({
                "code": "autocorrelated",
                "text": spc.autocorr_note(vals, rho=rho),
            })
    except Exception as exc:  # noqa: BLE001
        logger.debug("autocorr 判定失败 | %s", exc)

    return caveats, checks


# ---------------------------------------------------------------------------
# 批量
# ---------------------------------------------------------------------------
def batch_calculate(*, device_id: Optional[str] = None,
                    index_type: str = "CPK",
                    window: Optional[str] = "-30d",
                    phase: str = "production",
                    source: str = "batch",
                    persist: bool = True,
                    limit: int = 200) -> Dict[str, Any]:
    """对已配置规范限的点位批量计算。

    ``source="scheduler"`` 的历史调用方可以直接用；本项目无调度器，
    由 ``POST /api/quality/capability/calculate-all`` 手工触发。

    Returns:
        ``{total, ok, spec_missing, insufficient, not_analyzable, error,
        items: [...], elapsed_sec}``
    """
    from quality_control import quality_repo

    specs = quality_repo.list_enabled_specs()
    if device_id:
        specs = [s for s in specs if s.get("device_id") == device_id]
    specs = specs[: max(1, int(limit))]

    started = datetime.now()
    items: List[Dict[str, Any]] = []
    tally = {STATUS_OK: 0, STATUS_SPEC_MISSING: 0, STATUS_INSUFFICIENT: 0,
             STATUS_NOT_ANALYZABLE: 0, STATUS_ERROR: 0}

    for s in specs:
        try:
            r = calculate_capability_index(
                s["device_id"], s["param"], index_type=index_type,
                phase=phase, window=window, source=source, persist=persist,
            )
        except Exception as exc:  # noqa: BLE001
            r = {"device_id": s.get("device_id"), "param": s.get("param"),
                 "status": STATUS_ERROR, "success": False,
                 "note": f"{type(exc).__name__}: {exc}",
                 "cpk_value": None, "capability_level": "unknown"}
        tally[r.get("status", STATUS_ERROR)] = tally.get(r.get("status", STATUS_ERROR), 0) + 1
        items.append({
            "device_id": r.get("device_id"),
            "param": r.get("param"),
            "status": r.get("status"),
            "cpk_value": r.get("cpk_value"),
            "capability_level": r.get("capability_level"),
            "sample_size": r.get("sample_size"),
            "record_id": r.get("record_id"),
            "note": r.get("note"),
        })

    return {
        "index_type": index_type,
        "phase": phase,
        "window": window,
        "total": len(specs),
        "ok": tally[STATUS_OK],
        "spec_missing": tally[STATUS_SPEC_MISSING],
        "insufficient": tally[STATUS_INSUFFICIENT],
        "not_analyzable": tally[STATUS_NOT_ANALYZABLE],
        "error": tally[STATUS_ERROR],
        "items": items,
        "elapsed_sec": round((datetime.now() - started).total_seconds(), 2),
        "note": (
            "只统计已在 conf/cc_spec_limits.json 里配置且启用的点位。"
            "没有规范限的点位不会出现在这里 —— 它们会由 "
            "/api/quality/capability/dashboard 的 spec_missing 计数体现。"
        ),
    }


# ---------------------------------------------------------------------------
# 分布 / 看板
# ---------------------------------------------------------------------------
def capability_distribution(device_id: str, metric_field: str,
                            *, window: Optional[str] = "-30d",
                            bins: Optional[int] = None,
                            start: Optional[str] = None,
                            stop: Optional[str] = None,
                            index_type: str = "CPK",
                            persist: bool = False) -> Dict[str, Any]:
    """画分布直方图 + 规格线 + 正态拟合所需的一切数据。

    ``index_type`` 之前写死 ``"CPK"``，导致想看设备验收口径（CMK）时分布图上的
    指数与卡片对不上（缺陷 D7）；现在跟着调用方走，并且复用同一份样本，
    不再二次查库。
    """
    rng = (start, stop) if (start and stop) else window_range(window)
    pairs, pinfo = _samples.load(device_id, metric_field,
                                 rng[0] if rng else None,
                                 rng[1] if rng else None, profile="spc")
    if len(pairs) < CPK_MIN_SAMPLE and not (start and stop):
        fb = _data_range_window()
        if fb:
            pairs2, pinfo2 = _samples.load(device_id, metric_field, fb[0], fb[1],
                                           profile="spc")
            if len(pairs2) > len(pairs):
                pairs, pinfo = pairs2, pinfo2
                rng = fb

    vals = [v for _, v in pairs]
    cap = calculate_capability_index(
        device_id, metric_field, index_type=index_type, window=window,
        start=start, stop=stop, persist=persist,
        _pairs=pairs, _pinfo=pinfo, _rng=rng,
    ) if vals else {"status": STATUS_INSUFFICIENT}

    hist = _stats.histogram_counts(vals) if vals else {
        "edges": [], "counts": [], "centers": [], "bin_width": 0.0}
    if bins:
        try:
            n_bins = max(1, int(bins))
            import numpy as np

            edges = np.linspace(min(vals), max(vals), n_bins + 1) if vals else []
            if len(edges):
                counts, _ = np.histogram(vals, bins=edges)
                hist = {
                    "edges": [float(e) for e in edges],
                    "counts": [int(c) for c in counts],
                    "centers": [float((edges[i] + edges[i + 1]) / 2)
                                for i in range(len(edges) - 1)],
                    "bin_width": float(edges[1] - edges[0]),
                }
        except Exception:  # noqa: BLE001
            pass

    return {
        "device_id": device_id,
        "param": metric_field,
        "metric_field": metric_field,
        "n": len(vals),
        "status": cap.get("status"),
        "histogram": hist,
        "fit": _stats.fit_normal(vals) if vals else {"mu": 0.0, "sigma": 0.0, "pdf": []},
        "normality": _stats.normality_test(vals) if vals else {"normal": False},
        "stats": {
            "mean": _stats.mean(vals) if vals else None,
            "std": _stats.std(vals) if vals else None,
            "min": min(vals) if vals else None,
            "max": max(vals) if vals else None,
            "median": _stats.percentile(vals, 50) if vals else None,
            "p50": _stats.percentile(vals, 50) if vals else None,
            "p95": _stats.percentile(vals, 95) if vals else None,
            "iqr": _stats.iqr(vals) if vals else None,
        },
        "capability": {
            "index_type": cap.get("index_type") or index_type.upper(),
            "cpk_value": cap.get("cpk_value"),
            "cp_value": cap.get("cp_value"),
            "cpm_value": cap.get("cpm_value"),
            "pp_value": cap.get("pp_value"),
            "ppk_value": cap.get("ppk_value"),
            "cm_value": cap.get("cm_value"),
            "cmk_value": cap.get("cmk_value"),
            "capability_level": cap.get("capability_level"),
            "grade": cap.get("grade"),
            "lsl": cap.get("lsl"),
            "usl": cap.get("usl"),
            "target": cap.get("target"),
            "mean_value": cap.get("mean_value"),
            "sigma_value": cap.get("sigma_value"),
            "sigma_short": cap.get("sigma_short"),
            "sigma_long": cap.get("sigma_long"),
            "sigma_method_short": cap.get("sigma_method_short"),
            "sigma_method_long": cap.get("sigma_method_long"),
            "limit_class": cap.get("limit_class"),
            "acceptance_allowed": cap.get("acceptance_allowed"),
        },
        "spec": cap.get("spec"),
        "suggested_limits": cap.get("suggested_limits"),
        "caveats": cap.get("caveats") or [],
        "confidence": cap.get("confidence"),
        "checks": cap.get("checks") or {},
        "pipeline_info": pinfo,
        "window_start": _ms_text(pairs[0][0]) if pairs else None,
        "window_end": _ms_text(pairs[-1][0]) if pairs else None,
        "note": cap.get("note"),
    }


def point_profile(device_id: str, metric_field: str,
                  *, start: Optional[str] = None,
                  stop: Optional[str] = None,
                  window: Optional[str] = None,
                  bins: Optional[int] = None,
                  with_series: bool = True,
                  series_limit: int = 2000,
                  index_types: Optional[List[str]] = None,
                  persist: bool = False) -> Dict[str, Any]:
    """单点位「一屏画像」：分布 + 正态拟合 + CPK/CMK + 控制线 + 超限统计。

    这是「点击点位看该点位时序的 Cp/Cpk/Cmk 与整个窗口内的正态分布」的**唯一**
    数据来源。设计要点：

    * **只查一次库**：pairs 取一次，CPK / CMK / 直方图 / 控制线全部复用；
    * **CPK 与 CMK 用不同 σ**：Cpk 用全窗口组内 σ（Xbar-R 的 r̄/d2），
      Cmk 用**开头 20 个子组**的短时 σ，因此两个数不再相等；
    * **没有规范限就如实说**：``spec.has_spec=False`` 时所有指数为 ``None``，
      并给出 ``suggested_limits`` 作为参考，绝不拿实测分布冒充规范限；
    * **试运行限不许判合格**：``spec.acceptance_allowed`` 透传给前端，
      由前端决定显示「合格」还是「相对基准偏移」。

    Args:
        start / stop: 精确定位窗口（滑动选择器用）；与 ``window`` 互斥且优先
        window: 相对窗口，如 ``-24h``；两者都不给时用库里实际可用范围
        bins: 直方图桶数；``None`` 时用 Freedman-Diaconis 自动定桶
        with_series: 是否返回原始序列（图 2 用）；≤ ``series_limit`` 个点
        series_limit: 序列抽稀上限，超过则等间隔抽稀
        index_types: 要算哪些口径，默认 ``["CPK", "CMK"]``
        persist: 是否把 CPK/CMK 快照落库（默认不落，看图不该产生数据）

    Returns:
        见 ``routes/quality_routes.py::point_profile`` 的响应示例。
    """
    from core import ts_source

    meta = ts_source.point_meta(device_id, metric_field)  # 未知点位 → 404
    its = [str(t).strip().upper() for t in (index_types or ["CPK", "CMK"])]
    its = [t for t in its if t in ("CPK", "CMK", "CP", "PP", "PPK")] or ["CPK"]

    # ── 取样本（一次）──
    rng = (start, stop) if (start and stop) else window_range(window)
    pairs, pinfo = _samples.load(device_id, metric_field,
                                 rng[0] if rng else None,
                                 rng[1] if rng else None, profile="spc")
    fallback = False
    if len(pairs) < CPK_MIN_SAMPLE and not (start and stop):
        fb = _data_range_window()
        if fb and (not rng or fb != rng):
            pairs2, pinfo2 = _samples.load(device_id, metric_field, fb[0], fb[1],
                                           profile="spc")
            if len(pairs2) > len(pairs):
                pairs, pinfo, rng, fallback = pairs2, pinfo2, fb, True

    vals = [v for _, v in pairs]
    notes: List[str] = []
    if fallback:
        notes.append("所选窗口内样本不足以做能力分析，已改用库里实际可用范围"
                     f"（{rng[0]} ~ {rng[1]}）；这不是你选的那段窗口。")

    # ── 守卫 ──
    ready: Dict[str, Any] = {}
    try:
        ready = _samples.readiness(device_id, metric_field,
                                   rng[0] if rng else None,
                                   rng[1] if rng else None)
    except Exception as exc:  # noqa: BLE001
        logger.debug("readiness 失败 | %s/%s | %s", device_id, metric_field, exc)

    # ── 各口径能力指数（复用同一份 pairs）──
    caps: Dict[str, Any] = {}
    for t in its:
        try:
            caps[t] = calculate_capability_index(
                device_id, metric_field, index_type=t, window=window,
                start=start, stop=stop, persist=persist,
                _pairs=pairs, _pinfo=pinfo, _rng=rng,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("能力计算失败 | %s/%s/%s | %s",
                           device_id, metric_field, t, exc)
            caps[t] = {"status": STATUS_ERROR, "note": f"{type(exc).__name__}: {exc}"}

    head = caps.get("CPK") or next(iter(caps.values()), {})
    cmk = caps.get("CMK") or {}

    # ── 分布 ──
    hist = (_stats.histogram_counts(vals) if vals
            else {"edges": [], "counts": [], "centers": [], "bin_width": 0.0})
    if bins and vals:
        try:
            import numpy as np

            edges = np.linspace(min(vals), max(vals), max(1, int(bins)) + 1)
            counts, _ = np.histogram(vals, bins=edges)
            hist = {"edges": [float(e) for e in edges],
                    "counts": [int(c) for c in counts],
                    "centers": [float((edges[i] + edges[i + 1]) / 2)
                                for i in range(len(edges) - 1)],
                    "bin_width": float(edges[1] - edges[0])}
        except Exception as exc:  # noqa: BLE001
            logger.debug("自定义桶数失败，回退 FD 分桶 | %s", exc)

    normality = _stats.normality_test(vals) if vals else {"normal": False}
    if vals and normality.get("normal") is False:
        notes.append(f"正态性检验未通过（p={_fmt(normality.get('p_value'))}，"
                     f"{normality.get('method')}）：正态曲线只是参照，"
                     "不构成能力结论的前提。")

    # ── 控制线（与 SPC 模块同一口径，别在这里另算一套）──
    control: Dict[str, Any] = {}
    try:
        spc = _spc_bridge()
        chart = spc.chart_for(pairs, k=spc.suggested_k()) if pairs else {}
        control = {"cl": chart.get("cl"), "ucl": chart.get("ucl"),
                   "lcl": chart.get("lcl"), "sigma": chart.get("sigma"),
                   "kind": chart.get("kind"), "label": chart.get("label"),
                   "chart_kind": (chart.get("choice") or {}).get("kind")}
    except Exception as exc:  # noqa: BLE001
        logger.debug("控制线计算失败 | %s/%s | %s", device_id, metric_field, exc)

    # ── 超限统计 ──
    lsl, usl = head.get("lsl"), head.get("usl")
    above = sum(1 for v in vals if usl is not None and v > usl)
    below = sum(1 for v in vals if lsl is not None and v < lsl)
    n = len(vals)

    # ── 序列（抽稀）──
    series = None
    if with_series and pairs:
        step = max(1, math.ceil(len(pairs) / max(1, int(series_limit))))
        series = [{"t": t, "v": v} for t, v in pairs[::step]]

    spec = head.get("spec") or {}
    if not spec.get("has_spec"):
        notes.append("未配置规范限（LSL/USL）：Cp/Cpk/Cmk 全部不可计算，"
                     "下面只能看分布与控制线。可用「一键生成试运行规范限」"
                     "得到一组冻结在基准窗口上的参考限（不可判合格）。")
    elif not spec.get("acceptance_allowed"):
        notes.append(f"当前用的是{spec.get('limit_class_label') or '试运行规范限'}："
                     "它由历史基准反推并冻结，只能看「相对基准偏移」，"
                     "**不能判合格**。拿到图纸/客户规范后请覆盖。")
    if ready and not ready.get("analyzable"):
        notes.append(f"该点位本身不适合做能力分析："
                     f"{(ready.get('guard') or {}).get('reason')}。")

    return {
        "device_id": device_id,
        "param": metric_field,
        "metric_field": metric_field,
        "point": meta,
        "window": {
            "start": _ms_text(pairs[0][0]) if pairs else None,
            "end": _ms_text(pairs[-1][0]) if pairs else None,
            "n": n,
            "window_fallback": fallback,
            "requested": {"start": start, "stop": stop, "window": window},
            "pipeline_info": pinfo,
        },
        "spec": spec,
        "status": head.get("status"),
        "capability": {
            "cp": head.get("cp_value"), "cpk": head.get("cpk_value"),
            "cpu": head.get("cpu_value"), "cpl": head.get("cpl_value"),
            "pp": head.get("pp_value"), "ppk": head.get("ppk_value"),
            "cpm": head.get("cpm_value"),
            "mean": head.get("mean_value"),
            "sigma_short": head.get("sigma_short"),
            "sigma_long": head.get("sigma_long"),
            "sigma_method_short": head.get("sigma_method_short"),
            "sigma_method_long": head.get("sigma_method_long"),
            "sigma_degraded": head.get("sigma_degraded"),
            "sigma_note": head.get("sigma_note"),
            "subgroup_size": head.get("subgroup_size"),
            "n_subgroups": head.get("n_subgroups"),
            "n": n,
            "level": head.get("capability_level"),
            "level_label": head.get("level_label"),
            "grade": head.get("grade"),
            "computable": head.get("computable"),
            "caveats": head.get("caveats") or [],
            "checks": head.get("checks") or {},
            "confidence": head.get("confidence"),
        },
        "capability_cmk": {
            "cm": cmk.get("cm_value"),
            "cmk": cmk.get("cmk_value"),
            "cmk_acceptance": cmk.get("cmk_acceptance"),
            # 试运行规范限下不许出「通过/不通过」的结论（缺陷 D3）：
            # 限值本身是历史基准反推的，拿它判合格等于自证。
            "cmk_verdict": (cmk.get("cmk_verdict")
                            if spec.get("acceptance_allowed") else None),
            "verdict_allowed": bool(spec.get("acceptance_allowed")),
            "sigma_short": cmk.get("sigma_short"),
            "sigma_method_short": cmk.get("sigma_method_short"),
            "sigma_degraded": cmk.get("sigma_degraded"),
            "sigma_note": cmk.get("sigma_note"),
            "n": cmk.get("sample_size"),
            "short_term": cmk.get("short_term"),
            "status": cmk.get("status"),
        },
        "distribution": {
            "histogram": hist,
            "fit": (_stats.fit_normal(vals) if vals
                    else {"mu": 0.0, "sigma": 0.0, "pdf": []}),
            "normality": normality,
            "stats": {
                "n": n,
                "mean": _stats.mean(vals) if vals else None,
                "std": _stats.std(vals) if vals else None,
                "min": min(vals) if vals else None,
                "max": max(vals) if vals else None,
                "median": _stats.percentile(vals, 50) if vals else None,
                "p1": _stats.percentile(vals, 1) if vals else None,
                "p99": _stats.percentile(vals, 99) if vals else None,
                "iqr": _stats.iqr(vals) if vals else None,
            },
        },
        "control_limits": control,
        "out_of_spec": {
            "count": above + below, "above": above, "below": below,
            "ratio": ((above + below) / n) if n else None,
            "lsl": lsl, "usl": usl,
        },
        "suggested_limits": head.get("suggested_limits"),
        "series": series,
        "series_stride": (max(1, math.ceil(len(pairs) / max(1, int(series_limit))))
                          if pairs else None),
        "notes": notes,
    }


def capability_dashboard(*, device_id: Optional[str] = None,
                         index_type: str = "CPK",
                         phase: Optional[str] = None,
                         include_missing: bool = True) -> Dict[str, Any]:
    """能力看板：已算过的取快照，没算过的标记出来。

    与源项目 ``list_capability_dashboard`` 的区别：源项目只返回算过的行，
    本项目**同时**返回"该算但还没算/没有规范限"的点位，否则前端的
    "0 条记录"会被误读成"系统没工作"。
    """
    from quality_control import quality_repo

    rows = quality_repo.list_capability_dashboard(index_type=index_type, phase=phase,
                                                  device_id=device_id)
    by_key = {(r["device_id"], r["param"]): r for r in rows}
    items: List[Dict[str, Any]] = []
    pending: List[Dict[str, Any]] = []

    devices = [device_id] if device_id else [d["deviceId"] for d in
                                             _device_ids()]
    specs_by_key = {(s["device_id"], s["param"]): s for s in
                    quality_repo.list_enabled_specs()}

    for dev in devices:
        for pt in _measurable(dev):
            par = pt.get("paramCode") or pt.get("param")
            key = (dev, par)
            if key in by_key:
                r = by_key[key]
                items.append({
                    "device_id": dev,
                    "param": par,
                    "metric_field": par,
                    "cpk_value": _f(r.get("cpk_value")),
                    "capability_level": r.get("capability_level"),
                    "sample_size": r.get("sample_size"),
                    "calculated_at": r.get("calculated_at"),
                    "source": "snapshot",
                    "record_id": r.get("id"),
                })
            elif include_missing:
                pending.append({
                    "device_id": dev,
                    "param": par,
                    "metric_field": par,
                    "has_spec": key in specs_by_key,
                    "reason": "spec_missing" if key not in specs_by_key
                              else "not_calculated",
                })

    levels: Dict[str, int] = {}
    for it in items:
        lv = it.get("capability_level") or "unknown"
        levels[lv] = levels.get(lv, 0) + 1

    return {
        "index_type": index_type,
        "phase": phase,
        "count": len(items),
        "items": items,
        "pending": pending,
        "pending_count": len(pending),
        "levels": levels,
        "spec_configured": len(specs_by_key),
        "note": (
            "items 是已落库的能力指数快照（每点位取最新一条）；"
            "pending 是「值得分析但还没有快照」的点位，"
            "reason 区分「没有规范限」和「还没算」。"
        ),
    }


def _f(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _device_ids() -> List[Dict[str, Any]]:
    """设备清单。``ts_source.list_devices()`` 返回的是**字典**（含 devices/summary/line），
    不是列表 —— 直接迭代会拿到键名并报 ``string indices must be integers``。"""
    try:
        from core import ts_source

        return ts_source.list_devices().get("devices") or []
    except Exception:  # noqa: BLE001
        return []


def _measurable(device_id: str) -> List[Dict[str, Any]]:
    try:
        return _samples.measurable_points(device_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("取可测点位失败 | %s | %s", device_id, exc)
        return []


__all__ = [
    "CPK_MIN_SAMPLE", "CMK_MIN_SAMPLE",
    "STATUS_OK", "STATUS_SPEC_MISSING", "STATUS_INSUFFICIENT",
    "STATUS_NOT_ANALYZABLE", "STATUS_ERROR",
    "window_range", "calculate_capability_index", "batch_calculate",
    "capability_distribution", "capability_dashboard",
]
