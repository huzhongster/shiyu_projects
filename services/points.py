# -*- coding: utf-8 -*-
"""services.points —— 56 个涂装工艺参数点的主数据（**唯一入口**）。

前端 ``Spc.vue`` 的点位下拉、``Overview.vue`` 的 ``cpkLow`` 表、``Trace.vue`` 的
链路明细，都需要同一份"参数点 → 规格限 / 工位 / 设备 / 关键度 / 单位"映射。
这份映射在本项目里**有两个出处**，必须合着读：

* ``conf/jac_spec_limits.json``（``jac_specs``）—— 规格限 ``lsl/target/usl`` 的
  唯一合法来源（原始出处 ``mes_paint_process_spec``，取值见手册 JH-PNT-STD-002）。
  **禁止**用样本均值 ±3σ 反推。
* ``dict/point_dictionary.json``（``jac_dict``）—— 补充 ``station_code`` /
  ``equipment_id`` / ``criticality`` / ``unit`` / ``process_name``，这些由
  字典生成器从活库探测。

两者都按 ``mtime`` 做了 ``lru_cache``，所以本模块**不加第二层缓存**：
每次调用只是一次字典查表，纳秒级。

## 字段命名

前端契约沿用控制图术语（``ucl`` / ``cl`` / ``lcl``），而规格限文件用的是
规格限术语（``usl`` / ``target`` / ``lsl``）。映射关系：

| 前端 | 规格限 | 含义 |
|---|---|---|
| ``ucl`` | ``usl`` | 上规格限（不是统计控制限 UCL！） |
| ``cl``  | ``target`` | 目标值 |
| ``lcl`` | ``lsl`` | 下规格限 |

本 POC 没有独立的统计控制限表（``jac_spc_limits`` 是空的），
所以 ``limits[point]`` 一律返回**规格限**。这一点在 ``/spc/limits`` 的
``source`` 参数里用 ``spec`` 显式标注，别让下游误以为是 3σ 控制限。

真控制限（SCL）在 ``services.spc.package()`` 里**现算**并附加到每个点位的
``sclUcl/sclCl/sclLcl``（= 窗口均值 ± 3σ_within），因此
``GET /api/v1/spc/package`` 的 ``limits`` 同时带两套线：
``ucl/cl/lcl``（规格限，旧契约）+ ``sclUcl/sclCl/sclLcl``（数据算的控制限）。
本模块只管静态主数据，不碰统计 —— 否则每次下拉选项都要扫 23 万行。
"""
from __future__ import annotations

from typing import Any

from routes.api_v1.envelope import as_float, nn, round_or_none

try:  # 包内相对导入（server 侧：skills 已在 sys.path）
    from skills._shared import jac_dict
except ImportError:  # pragma: no cover - 技能脚本平铺导入
    import jac_dict  # type: ignore[no-redef]

__all__ = [
    "POINT_IDS",
    "all_points",
    "get_point",
    "require_point",
    "limits_payload",
    "point_ids",
    "processes",
    "equipment_of",
]


def _build() -> dict[str, dict[str, Any]]:
    """合并 spec json + point dictionary，得到完整的参数点主数据。"""
    specs = jac_dict.spec_points() or {}
    infos = jac_dict.points() or {}
    out: dict[str, dict[str, Any]] = {}

    for pid in sorted(set(specs) | set(infos)):
        info = infos.get(pid) or {}
        spec = specs.get(pid) or {}

        lsl = as_float(spec.get("lsl"), as_float(info.get("lsl")))
        usl = as_float(spec.get("usl"), as_float(info.get("usl")))
        target = as_float(spec.get("target"), as_float(info.get("target")))
        if lsl is None or usl is None or target is None:
            # 缺限值的点不能参与 Cpk（jac_specs 也会拒绝），但**保留在列表里**：
            # 前端下拉要显示全部点，只是该点算不出 Cpk。
            valid = False
        else:
            valid = bool(spec.get("limits_valid", True)) and lsl < target < usl

        out[pid] = {
            "point_id": pid,
            "process_code": nn(info.get("process_code")) or nn(spec.get("process_code")) or "",
            "process_name": nn(info.get("process_name")) or nn(spec.get("process_name")) or "",
            "part": nn(info.get("param_name")) or nn(spec.get("param_name")) or "",
            "param": nn(info.get("param_name")) or nn(spec.get("param_name")) or "",
            "station": nn(info.get("station_code")) or "",
            "equipment": nn(info.get("equipment_id")) or "",
            "crit": nn(info.get("criticality")) or nn(spec.get("criticality")) or "",
            "unit": nn(info.get("unit")) or nn(spec.get("unit")) or "",
            "nature": nn(info.get("nature")) or nn(spec.get("nature")) or "",
            "seq": info.get("seq"),
            "target": round_or_none(target, 4),
            "lsl": round_or_none(lsl, 4),
            "usl": round_or_none(usl, 4),
            "tolerance": round_or_none(spec.get("tolerance"), 4),
            "limits_valid": valid,
        }
    return out


#: 全部参数点主数据（模块导入时构建一次；字典自带 mtime 缓存，构建耗时 <1ms）
_POINTS: dict[str, dict[str, Any]] = _build()

#: 56 个参数点 ID（有序，``ED-01 … SS-01``）
POINT_IDS: tuple[str, ...] = tuple(sorted(_POINTS))


def all_points() -> dict[str, dict[str, Any]]:
    """全部参数点主数据 ``{point_id: {...}}``（只读，勿就地修改）。"""
    return _POINTS


def point_ids() -> list[str]:
    return list(POINT_IDS)


def get_point(point_id: str) -> dict[str, Any] | None:
    """按点号取主数据；不存在返回 ``None``。"""
    return all_points().get(nn(point_id) or "")


def require_point(point_id: str) -> dict[str, Any]:
    """按点号取主数据，不存在抛 ``ApiError(UNKNOWN_POINT)``。

    路由层不必自己编"点位不存在"的文案 —— ``unknown_point()`` 已带 hint
    （"点位 ID 取自 GET /api/v1/spc/limits 或 GET /dict/point_dictionary"）。
    """
    from core.api_errors import unknown_point

    pid = nn(point_id) or ""
    point = all_points().get(pid)
    if point is None:
        raise unknown_point(f"参数点 {pid or '(空)'} 不在 56 点清单内")
    return point


def limits_payload() -> dict[str, dict[str, Any]]:
    """前端 ``S.limits`` 需要的形状：
    ``{point: {ucl,cl,lcl,part,station,equipment,crit,unit,process}}``。

    ``cl`` 是**目标值**而不是实测均值 —— 控制图中心线用规格目标，
    这样 ``n/mean/sd`` 由前端现算时，"均值偏离中心线"这一现象仍然可见。
    """
    out: dict[str, dict[str, Any]] = {}
    for pid, p in all_points().items():
        out[pid] = {
            "ucl": p["usl"],
            "cl": p["target"],
            "lcl": p["lsl"],
            "part": p["part"],
            "station": p["station"],
            "equipment": p["equipment"],
            "tool": p["equipment"],
            "crit": p["crit"],
            "unit": p["unit"],
            "process": p["process_name"],
            "limitsValid": p["limits_valid"],
            "source": "spec",
        }
    return out


def processes() -> list[str]:
    """有数据的涂装工序名称，按顺序（前处理/电泳/电泳烘干/中涂/面漆/...）。"""
    order = ["前处理", "电泳", "电泳烘干", "中涂", "面漆", "套色", "返修", "质检", "输调漆", "输送"]
    seen = {p["process_name"] for p in all_points().values() if p["process_name"]}
    return [p for p in order if p in seen] + sorted(seen - set(order))


def equipment_of(point_id: str) -> str:
    """点号对应的责任设备/工位 uid；未知点返回空串。"""
    p = get_point(point_id) or {}
    return p.get("equipment") or ""
