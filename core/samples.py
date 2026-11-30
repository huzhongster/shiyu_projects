# -*- coding: utf-8 -*-
"""样本管线 seam —— 从「原始读数」到「可用于统计的样本」。

为什么需要独立的 seam
--------------------
长城的原始数据有三类必须处理的噪声，处理逻辑已经沉淀在
``skills/_shared/cc_prep.py`` 与 ``skills/cc-spc/scripts/_spc.py`` 里：

1. **冻结前缀**：13 个压铸工艺点有 10 个从 00:00 到 09:39–09:56 恒定不动
   （采集链路停摆），不裁掉会把 n 虚增 10%~61%，中位数直接变成冻结值本身。
2. **长读数**：循环时间点位里的停机累计值（几千秒）会把均值和 σ 拉爆。
3. **重复上报**：采样快于过程变化，同一个读数被连续上报多次，
   移动极差大面积归零，稳健 σ 无法估计。

**这些口径只能有一份实现**，就是技能层。本模块是薄壳，只负责：
选 profile → 调 `_spc.load` → 把 ``info`` 整理成统一的 ``pipeline_info``。

两种 profile
------------
``raw``
    原样取数，不做任何裁剪（对齐旧接口的「忠实返回」语义）。
``spc``
    ``_spc.load`` 的默认口径：冻结裁剪 + 长读数剔除 + 连续重复压并。
    质量层（``/api/quality/*``）内部**强制**使用该 profile。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.paths import SKILL_BASE_DIR, ensure_skill_path

logger = logging.getLogger("changcheng_plc.samples")

PROFILES = ("raw", "spc")
DEFAULT_PROFILE = "spc"

_SPC: Dict[str, Any] = {}


def _spc():
    """懒加载 ``skills/cc-spc/scripts/_spc.py``（它自己会补 sys.path）。"""
    if _SPC:
        return _SPC["m"]
    ensure_skill_path()
    import sys

    script_dir = SKILL_BASE_DIR / "cc-spc" / "scripts"
    if not (script_dir / "_spc.py").exists():
        raise RuntimeError(f"SPC 公共库缺失：{script_dir / '_spc.py'}")
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    import _spc  # type: ignore

    _SPC["m"] = _spc
    return _spc


def spc_module():
    """对外暴露 ``_spc`` 模块本体（``quality_control`` 层复用同一份口径）。

    质量层**不得**再写第二份 Cp/Cpk、控制图或判异实现 —— 统一从这里取。
    """
    return _spc()


def spc_config() -> Dict[str, Any]:
    """能力指数/判异阈值（``conf/cc_thresholds.json`` 的 ``spc`` 段）。"""
    m = _spc()
    return {
        "cpk_good": m.cpk_good(),
        "cpk_marginal": m.cpk_marginal(),
        "requires_spec": m.requires_spec(),
        "suggested_k": m.suggested_k(),
        "chart_kind": m.chart_kind(),
        "min_subgroups": m.min_subgroups(),
        "cycle_param": m.cycle_param(),
        "idle_cap_ratio": m.idle_cap_ratio(),
    }


def pipeline_info(info: Optional[Dict[str, Any]], profile: str) -> Dict[str, Any]:
    """把 ``_spc.load`` 的 ``info`` 归一成对外契约。"""
    info = info or {}
    return {
        "profile": profile,
        "raw_count": int(info.get("rawCount") or 0),
        "kept": int(info.get("n") or 0),
        "trimmed": bool(info.get("trimmed")),
        "dropped": int(info.get("dropped") or 0),
        "long_dropped": int(info.get("longDropped") or 0),
        "dup_removed": int(info.get("dupRemoved") or 0),
        "runs": info.get("runs"),
        "cap": info.get("cap"),
        "raw_first_ms": info.get("rawFirstMs"),
        "raw_last_ms": info.get("rawLastMs"),
        "note": _note(info, profile),
        "detail": info,
    }


def _note(info: Dict[str, Any], profile: str) -> str:
    if profile == "raw":
        return "raw profile：未做冻结裁剪 / 长读数剔除 / 重复压并，返回库内原始读数。"
    try:
        return _spc().prep_note(info)
    except Exception:  # noqa: BLE001
        return "已完成数据准备。"


def _safe_window(start: Optional[str],
                 stop: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """归一化时间窗，并拦截「零宽 / 反向」这类客户端错误。

    两条规则（与 ``/api/ts/*`` 一致，因为共用 ``ts_source.resolve_range``）：

    1. 纯日期 ``stop``（``YYYY-MM-DD``）补成当天 ``23:59:59``；
    2. 解析后 ``start >= stop`` 抛 ``BadRange``（HTTP 400）。

    为什么必须在取数前做：``skills/cc-spc/scripts/_spc.py`` 直接把区间丢给
    Flux，零宽区间会被 InfluxDB 判为 ``cannot query an empty range``，
    冒泡到接口层就是 500 —— 而这本质是参数错误。
    """
    if not start and not stop:
        return start, stop
    from core.ts_source import resolve_range

    return resolve_range(start, stop)


def load(device: str, param: str,
         start: Optional[str] = None, stop: Optional[str] = None,
         *, profile: str = DEFAULT_PROFILE,
         trim_freeze: Optional[bool] = None,
         cap_long: Optional[bool] = None,
         dedupe_dups: Optional[bool] = None,
         warmup: Optional[float] = None
         ) -> Tuple[List[Tuple[int, float]], Dict[str, Any]]:
    """取一条样本序列，返回 ``(pairs, pipeline_info)``。

    ``profile="spc"`` 时三个开关默认全开，可单独覆盖用于排查。
    """
    prof = str(profile or DEFAULT_PROFILE).strip().lower()
    if prof not in PROFILES:
        raise ValueError(f"未知 profile：{profile}；可选：{list(PROFILES)}")

    # 时间窗在这个 seam 统一归一化：本模块是 spc / capability 两条链路的**唯一
    # 取数口**。纯日期 stop 补当日末秒，零宽或反向区间抛 BadRange（→ HTTP 400），
    # 否则会漏到 Flux 变成 "cannot query an empty range" 的 500。
    start, stop = _safe_window(start, stop)

    if prof == "raw":
        from core import ts_source

        pairs = ts_source.data(device, [param], start, stop,
                               limit=ts_source.MAX_LIMIT)["records"]
        out = [(int(r["_ts_ms"]), float(r["_value"])) for r in pairs
               if isinstance(r.get("_value"), (int, float))
               and not isinstance(r.get("_value"), bool)]
        info = {"rawCount": len(out), "n": len(out), "trimmed": False,
                "dropped": 0, "longDropped": 0, "dupRemoved": 0, "cap": None,
                "runs": None,
                "rawFirstMs": out[0][0] if out else None,
                "rawLastMs": out[-1][0] if out else None}
        return out, pipeline_info(info, prof)

    m = _spc()
    pairs, info = m.load(
        device, param, start, stop,
        trim_freeze=True if trim_freeze is None else bool(trim_freeze),
        warmup=warmup,
        cap_long=True if cap_long is None else bool(cap_long),
        dedupe_dups=True if dedupe_dups is None else bool(dedupe_dups),
    )
    return pairs, pipeline_info(info, prof)


def load_pairs(device: str, param: str,
               start: Optional[str] = None, stop: Optional[str] = None,
               **kw) -> List[Tuple[int, float]]:
    """只要 ``pairs`` 的便捷入口。"""
    return load(device, param, start, stop, **kw)[0]


def values(device: str, param: str,
           start: Optional[str] = None, stop: Optional[str] = None,
           **kw) -> List[float]:
    """只要数值列表的便捷入口（质量层用它算能力指数）。"""
    return [v for _, v in load_pairs(device, param, start, stop, **kw)]


def _guard_of(meta: Dict[str, Any], vals: Sequence[float]) -> Dict[str, Any]:
    """字典守卫 + 运行时守卫的合并结论。"""
    ensure_skill_path()
    import cc_dict as cd  # type: ignore

    if not vals:
        return {"skip": True, "code": "insufficient",
                "reason": "窗口内没有有效读数",
                "hint": "扩大时间范围或检查采集链路是否正常", "samples": 0}
    return cd.guard_values(vals, meta, min_samples=30)


def readiness(device: str, param: str,
              start: Optional[str] = None, stop: Optional[str] = None,
              **kw) -> Dict[str, Any]:
    """该点位「能不能出统计/能力结论」的统一判定。

    合并两个来源，缺一不可：
    * 字典守卫（``cc_dict.guard``）：全无效 / 恒定 / 开关量 / 样本不足；
    * 运行时守卫（``cc_dict.guard_values``）：字典说有变化但实测全一样。
    """
    from core import ts_source

    meta = ts_source.point_meta(device, param)
    pairs, pinfo = load(device, param, start, stop, **kw)
    vals = [v for _, v in pairs]
    g = _guard_of(meta, vals)
    return {
        "device_id": meta.get("deviceId"),
        "param": meta.get("paramCode"),
        "param_name": meta.get("propertyName"),
        "data_type": meta.get("dataType"),
        "value_mode": meta.get("valueMode"),
        "n": len(vals),
        "guard": g,
        "analyzable": not g["skip"],
        "limits": meta.get("limits"),
        "unit": meta.get("unit"),
        "pipeline_info": pinfo,
    }


def describe(device: str, param: str,
             start: Optional[str] = None, stop: Optional[str] = None,
             **kw) -> Dict[str, Any]:
    """样本 + 描述统计 + 守卫（给 API / 子代理直接用）。只查一次库。"""
    from core import ts_source

    ensure_skill_path()
    import cc_stats as st  # type: ignore

    meta = ts_source.point_meta(device, param)
    pairs, pinfo = load(device, param, start, stop, **kw)
    vals = [v for _, v in pairs]
    sm = st.summary(vals) if vals else st.summary([])
    g = _guard_of(meta, vals)
    return {
        "device_id": meta.get("deviceId"),
        "param": meta.get("paramCode"),
        "param_name": meta.get("propertyName"),
        "data_type": meta.get("dataType"),
        "value_mode": meta.get("valueMode"),
        "n": len(vals),
        "stats": {
            "min": sm.get("min"), "max": sm.get("max"), "mean": sm.get("mean"),
            "std": sm.get("std"), "cv": sm.get("cv"),
            "median": sm.get("median"), "p50": sm.get("p50"),
            "p95": sm.get("p95"), "iqr": sm.get("iqr"),
            "range": sm.get("range"), "distinct": sm.get("distinct"),
        },
        "guard": g,
        "analyzable": not g["skip"],
        "limits": meta.get("limits"),
        "unit": meta.get("unit"),
        "pipeline_info": pinfo,
    }


def measurable_points(device: str) -> List[Dict[str, Any]]:
    """该设备「值得做 SPC/能力分析」的点位（沿用技能层的筛选口径）。"""
    return _spc().measurable_points(device)
