# -*- coding: utf-8 -*-
"""core.oee_service — OEE / 停机 / 缺口矩阵的服务层（**只做转发与错误归一**）。

为什么这一层几乎不写逻辑
------------------------
统计口径的唯一真相源在 ``skills/``：三要素评估在 ``cc-oee/scripts/_oee.py``，
停机事件在 ``cc-downtime/scripts/_downtime.py``，缺口矩阵在
``cc-data-gap/scripts/_gap.py``，而「OEE 整值能不能输出」的唯一门禁是
``cc_kpi.integer_allowed()``。

因此本模块 **只做三件事**：

1. 通过 ``core.skill_bridge`` 拿到内核模块（后端访问 ``skills/`` 的唯一接缝，
   任何地方都不许再 ``sys.path.insert``）；
2. 把内核抛出的 ``KeyError`` / ``ValueError`` 归一成带 HTTP 状态码的
   :class:`OeeError`；
3. 保持返回值「原样透传」——不重命名键、不补默认值、不重算百分比。

**绝不允许**在这里乘一个 OEE 出来。``readiness()`` 返回的
``oee.value`` 为 ``None`` 且 ``oee.allowed`` 为 ``False`` 时，
那就是最终结论：整值不可输出。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from core import skill_bridge as sb

logger = logging.getLogger("changcheng_plc.oee")


class OeeError(Exception):
    """带 HTTP 状态码的领域错误（路由层直接转 ``HTTPException``）。"""

    def __init__(self, message: str, *, status: int = 400, code: str = "oee_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code

    def as_dict(self) -> Dict[str, Any]:
        return {"error": self.code, "message": self.message}


def _call(fn, *args, **kwargs):
    """统一把内核异常翻成 :class:`OeeError`。

    内核用 ``KeyError`` 表示「找不到这个设备/点位/变量组」（→ 404），
    用 ``ValueError`` 表示「参数不合法 / 数据量不足」（→ 400）。
    其它异常（连库失败等）让它冒泡，由全局 500 处理器记录堆栈。
    """
    try:
        return fn(*args, **kwargs)
    except KeyError as exc:  # 未知设备 / 未知变量组
        raise OeeError(str(exc).strip("'\""), status=404, code="not_found") from exc
    except ValueError as exc:
        raise OeeError(str(exc), status=400, code="invalid_argument") from exc
    except RuntimeError as exc:  # 内核 preflight 的显式报错（缺点位等）
        raise OeeError(str(exc), status=400, code="skill_runtime_error") from exc


def _device_guard(device: Optional[str]) -> Optional[str]:
    """显式传 ``device`` 时先校验，不存在就直接 404。

    不加这一道会出一个很难发现的问题：``_oee.evaluate()`` 为了「能出多少出多少」
    会吞掉取数异常并把 ``downtime`` 换成一个 ``{"error": ...}`` 占位符，
    于是 HTTP 仍然 200，前端拿到一份「三要素都 blocked、停机为空」的报告，
    看上去很像「这台设备真的没停机」——其实是设备号打错了。
    """
    if not device:
        return device
    try:
        picked = sb._cycle.pick_device(device)
    except KeyError as exc:
        raise OeeError(str(exc).strip("'\""), status=404, code="not_found") from exc
    except RuntimeError as exc:
        msg = str(exc)
        if "未找到带" in msg:
            raise OeeError(msg, status=404, code="device_not_found") from exc
        raise OeeError(msg, status=400, code="device_unsupported") from exc
    return (picked or {}).get("deviceId") or device


# ── OEE 三要素就绪度（含整值门禁） ──
def readiness(device: Optional[str] = None,
              start: Optional[str] = None,
              stop: Optional[str] = None, *,
              with_proxy: bool = True) -> Dict[str, Any]:
    """三要素就绪度 + 六大损失 + 解锁路径。

    返回 ``_oee.evaluate()`` 的原样结构。``oee.allowed == False`` 时
    ``oee.value`` 恒为 ``None``、``oee.text`` 为「—（整值禁止输出）」。
    """
    device = _device_guard(device)
    return _call(sb._oee.evaluate, device, start, stop, with_proxy=with_proxy)


def loss_tree(device: Optional[str] = None,
              start: Optional[str] = None,
              stop: Optional[str] = None, *,
              takt: Optional[float] = None) -> Dict[str, Any]:
    """六大损失结构。``takt`` 缺省读 ``cycle_time.takt_time_s``（当前为 null）。"""
    device = _device_guard(device)
    down = _call(sb._downtime.events, device, start, stop)
    return _call(sb._oee.loss_tree, down, takt=takt)


def unlock_plan() -> Dict[str, Any]:
    """「补到哪些数据就能出整值」的清单（不含任何数值分析）。"""
    return _call(sb._oee.unlock_plan)


# ── 停机（全部是推断值） ──
def downtime_events(device: Optional[str] = None,
                    start: Optional[str] = None,
                    stop: Optional[str] = None, *,
                    source: Optional[str] = None) -> Dict[str, Any]:
    """停机事件清单。``source`` 只接受 ``inferred`` / ``mes``。"""
    device = _device_guard(device)
    return _call(sb._downtime.events, device, start, stop, source=source)


def downtime_summary(device: Optional[str] = None,
                     start: Optional[str] = None,
                     stop: Optional[str] = None, *,
                     source: Optional[str] = None,
                     takt: Optional[float] = None) -> Dict[str, Any]:
    """停机总览：事件 + 总时长 + 损失影响 + MTBF/MTTR + 六大损失映射。"""
    data = downtime_events(device, start, stop, source=source)
    return {
        "device": data.get("device"),
        "param": data.get("param"),
        "source": data.get("source"),
        "sourceFallback": data.get("sourceFallback"),
        "medianCycleSec": data.get("medianCycleSec"),
        "totals": data.get("totals"),
        "byShift": (data.get("totals") or {}).get("byShift"),
        "quality": data.get("quality"),
        "mtbf": _call(sb._downtime.mtbf, data),
        "impact": _call(sb._downtime.impact, data, takt=takt),
        "lossTree": _call(sb._downtime.loss_tree, data, takt=takt),
        "sources": data.get("sources"),
        "prepare": data.get("prepare"),
    }


def downtime_mtbf(device: Optional[str] = None,
                  start: Optional[str] = None,
                  stop: Optional[str] = None) -> Dict[str, Any]:
    """MTBF / MTTR。分母是首个到末个有效读数的时间窗，**不是 24 h**。"""
    data = downtime_events(device, start, stop)
    out = _call(sb._downtime.mtbf, data)
    out["device"] = data.get("device")
    out["source"] = data.get("source")
    return out


# ── 缺口矩阵 ──
def gap(kpi: str = "oee") -> Dict[str, Any]:
    """某个 KPI 被哪些缺失采集项卡住（P0/P1/P2 优先级 + 补齐动作）。"""
    return _call(sb._gap.gaps_for_kpi, kpi)


def gap_summary() -> Dict[str, Any]:
    """全部缺口的一句话总账（83 项采集清单的 ready/reserved/absent 统计）。"""
    return _call(sb._gap.summary)
