# -*- coding: utf-8 -*-
"""services.points —— 56 个拧紧点的主数据（**唯一入口**）。

前端 ``Spc.vue`` 的点位下拉、``Overview.vue`` 的 ``cpkLow`` 表、``Trace.vue`` 的
链路明细，都需要同一份"点位 → 规格限 / 工位 / 工具 / 关键度"映射。这份映射
在本项目里**有两个出处**，必须合着读：

* ``conf/jac_spec_limits.json``（``jac_specs``）—— 规格限 ``lsl/target/usl`` 的
  唯一合法来源（原始出处 ``mes_process_route``）。**禁止**用样本均值 ±3σ 反推。
* ``dict/point_dictionary.json``（``jac_dict``）—— 补充 ``station_code`` /
  ``tool_id`` / ``criticality`` / ``door``，这些在 spec json 里没有。

两者都按 ``mtime`` 做了 ``lru_cache``，所以本模块**不加第二层缓存**：
每次调用只是一次字典查表，纳秒级。

## 字段命名

前端契约用的是控制图术语（``ucl`` / ``cl`` / ``lcl``），而规格限文件用的是
规格限术语（``usl`` / ``target`` / ``lsl``）。映射关系：

| 前端 | 规格限 | 含义 |
|---|---|---|
| ``ucl`` | ``torque.usl`` | 上规格限（不是统计控制限 UCL！） |
| ``cl``  | ``torque.target`` | 目标值 |
| ``lcl`` | ``torque.lsl`` | 下规格限 |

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
    "doors",
    "tool_of",
]


def _build() -> dict[str, dict[str, Any]]:
    """合并 spec json + point dictionary，得到完整的点位主数据。"""
    specs = jac_dict.spec_points() or {}
    infos = jac_dict.points() or {}
    out: dict[str, dict[str, Any]] = {}

    for pid in sorted(set(specs) | set(infos)):
        info = infos.get(pid) or {}
        spec = specs.get(pid) or {}
        torque = spec.get("torque") or {}

        lsl = as_float(torque.get("lsl"), as_float(info.get("lower_torque")))
        usl = as_float(torque.get("usl"), as_float(info.get("upper_torque")))
        target = as_float(torque.get("target"), as_float(info.get("target_torque")))
        if lsl is None or usl is None or target is None:
            # 缺限值的点不能参与 Cpk（jac_specs 也会拒绝），但**保留在列表里**：
            # 前端下拉要显示全部点，只是该点算不出 Cpk。
            valid = False
        else:
            valid = bool(spec.get("limits_valid", True)) and lsl < target < usl

        out[pid] = {
            "point_id": pid,
            "part": nn(info.get("part_name")) or nn(spec.get("part_name")) or "",
            "station": nn(info.get("station_code")) or "",
            "tool": nn(info.get("tool_id")) or "",
            "crit": nn(info.get("criticality")) or nn(spec.get("criticality")) or "",
            "door": nn(info.get("door")) or "",
            "door_code": nn(info.get("door_code")) or pid.split("-")[0],
            "seq": info.get("seq"),
            "target": round_or_none(target, 3),
            "lsl": round_or_none(lsl, 3),
            "usl": round_or_none(usl, 3),
            "tolerance": round_or_none(torque.get("tolerance"), 3),
            "limits_valid": valid,
        }
    return out


#: 全部点位主数据（模块导入时构建一次；字典自带 mtime 缓存，构建耗时 <1ms）
_POINTS: dict[str, dict[str, Any]] = _build()

#: 56 个点位 ID（有序，``LH-01 … RR-14``）
POINT_IDS: tuple[str, ...] = tuple(sorted(_POINTS))


def all_points() -> dict[str, dict[str, Any]]:
    """全部点位主数据 ``{point_id: {...}}``（只读，勿就地修改）。"""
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
        raise unknown_point(f"点位 {pid or '(空)'} 不在 56 点清单内")
    return point


def limits_payload() -> dict[str, dict[str, Any]]:
    """前端 ``S.limits`` 需要的形状：``{point: {ucl,cl,lcl,part,station,tool,crit}}``。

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
            "tool": p["tool"],
            "crit": p["crit"],
            "door": p["door"],
            "limitsValid": p["limits_valid"],
            "source": "spec",
        }
    return out


def doors() -> list[str]:
    """有数据的车门代码（``LF/RF/LR/RR``），按标准顺序。"""
    seen = {p["door_code"] for p in all_points().values() if p["door_code"]}
    order = ["LH", "RH", "LR", "RR"]
    return [d for d in order if d in seen] + sorted(seen - set(order))


def tool_of(point_id: str) -> str:
    """点号对应的拧紧工具号（``TQ-xxx``）；未知点返回空串。"""
    p = get_point(point_id) or {}
    return p.get("tool") or ""
