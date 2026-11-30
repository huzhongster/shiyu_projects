#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KPI 注册表：公式 + 依赖 + 就绪度（``ready`` / ``partial`` / ``blocked``）。

三层单一口径
------------
============ =====================================================
层           文件 / 模块
============ =====================================================
采集层       ``conf/cc_collection_manifest.json``（83 项清单，人工判定 status）
实测层       ``conf/cc_data_availability.json``（行数快照，只由 probe 刷新）
语义层       **本模块**（KPI 公式 + 依赖关系 + 就绪度推导）
============ =====================================================

**本模块不连数据库、不跑 Flux、不读时序行数**。所有"到底有没有数据"的判断都
来自上面两份 JSON，因此它可以在任何离线环境、任何时刻立刻给出结论，也保证了
9 个技能、subagent 与前端页面看到的是同一个答案。

为什么要有一个"永不输出整值"的闸门
----------------------------------
``takt_time_s`` 为 null → 性能率无分子；无 NG 计数 → 合格率无分子。
硬凑一个 OEE 数字（例如用 "1 − 停机占比" 反推性能率）等于把两个未知量
乘进一个看起来很确定的百分比里。所以 :func:`integer_allowed` 是**唯一**的
放行口，它要求三个要素全部 ``ready`` 且**全部来自实测**（不能来自代理）。
任何技能、接口、页面都通过它拿结论，不许自己判断。

用法::

    import cc_kpi
    cc_kpi.status("oee")            # {'status':'blocked', 'value':None, ...}
    cc_kpi.get("downtime.mtbf")     # 定义原文
    cc_kpi.integer_allowed("oee")   # (False, '性能率 blocked：...')
    cc_kpi.requires_of("oee.quality")   # [54, 58]
    cc_kpi.kpis_blocked_by(45)      # 第 45 项支撑了哪些 KPI
"""

from __future__ import annotations

import datetime as _dt
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cc_dict as cd    # noqa: E402
import cc_paths         # noqa: E402

#: 就绪度严重度：聚合取 min
RANK: Dict[str, int] = {"blocked": 0, "partial": 1, "ready": 2}

#: 实测快照超过这个天数就提示"该重跑了"
STALE_DAYS = 7

#: 三个 OEE 要素，顺序即展示顺序
OEE_COMPONENTS: Tuple[str, ...] = (
    "oee.availability", "oee.performance", "oee.quality",
)


# ---------------------------------------------------------------------------
# KPI 定义
# ---------------------------------------------------------------------------
# 字段说明：
#   label      中文名
#   formula    公式（写给人看，同时也是"为什么需要这些依赖"的依据）
#   unit       单位
#   owner      负责这个 KPI 的技能
#   requires   清单项序号（硬依赖，全部 ready 才算 ready）
#   config     实测快照 config.* 里必须非空的键（如理论节拍）
#   sources    实测快照里必须 > 0 行的表（如 equipment_status）
#   proxy      有代理路径时的替代依赖 → 只能到 partial
#   components 复合 KPI 的子项
#   caveats    任何时候都要跟着输出的口径提示
#   single_value  True 表示"整值输出"必须过 integer_allowed 闸门
KPI_DEFS: Dict[str, Dict[str, Any]] = {
    # ---------------- OEE ----------------
    "oee": {
        "label": "设备综合效率 OEE",
        "formula": "OEE = 可用率 A × 性能率 P × 合格率 Q",
        "unit": "%",
        "owner": "cc-oee",
        "requires": [],
        "components": list(OEE_COMPONENTS),
        "single_value": True,
        "caveats": [
            "三个要素只要有一个不是实测，整值就会被两个不确定度同时放大",
            "本仓库口径：永不输出 OEE 整值，只输出三要素就绪度与六大损失结构",
        ],
    },
    "oee.availability": {
        "label": "可用率 Availability",
        "formula": "A = 实际运行时间 / 计划生产时间",
        "unit": "%",
        "owner": "cc-oee",
        "requires": [59],
        "sources": ["influx.equipment_status"],
        "proxy": {
            "requires": [45],
            "label": "PW_T_CYC > 0 覆盖时段 − 长读数推断停机",
            "bias": "偏高",
            "note": "短暂停机若不产生长读数会被漏掉；采样间隔 60s 以下的停顿完全不可见",
        },
        "caveats": ["代理可用率一定高于真实可用率，只能用于趋势，不能用于考核"],
    },
    "oee.performance": {
        "label": "性能率 Performance",
        "formula": "P = (理论节拍 × 实际产量) / 实际运行时间",
        "unit": "%",
        "owner": "cc-oee",
        "requires": [45, 14],
        "config": ["takt_time_s"],
        "caveats": [
            "理论节拍 takt_time_s 是 MES 工艺主数据，不在采集清单里",
            "禁止用实测中位数反推理论节拍——那等于假设性能率恒为 100%",
        ],
    },
    "oee.quality": {
        "label": "合格率 Quality",
        "formula": "Q = 合格数 / 总产出数",
        "unit": "%",
        "owner": "cc-oee",
        "requires": [54, 58],
        "caveats": ["没有 NG 计数与缺陷分类，任何合格率都是编的"],
    },

    # ---------------- 停机 ----------------
    "downtime.total": {
        "label": "停机总时长",
        "formula": "Σ 每次停机事件时长",
        "unit": "s",
        "owner": "cc-downtime",
        "requires": [59],
        "sources": ["influx.equipment_status"],
        "proxy": {
            "requires": [45],
            "label": "循环时间长读数推断（连续相同读数去重后）",
            "bias": "偏低",
            "note": "只覆盖长于采样间隔且产生读数的停顿；阈值 1.5×中位数",
        },
        "caveats": ["推断值必须先按连续相同读数去重，否则停机时长会翻倍"],
    },
    "downtime.reason": {
        "label": "停机原因分布",
        "formula": "按 downtime_code 分组计数与时长",
        "unit": "-",
        "owner": "cc-downtime",
        "requires": [60],
        "caveats": ["没有原因码时只能说「停了多久」，不能说「为什么停」"],
    },
    "downtime.mtbf": {
        "label": "平均故障间隔 MTBF",
        "formula": "MTBF = 累计运行时间 / 故障次数",
        "unit": "h/次",
        "owner": "cc-downtime",
        "requires": [68, 59, 14],
        "caveats": ["故障次数必须来自故障工单，不能用停机次数代替（换模也算停机但不算故障）"],
    },
    "downtime.mttr": {
        "label": "平均修复时间 MTTR",
        "formula": "MTTR = Σ 故障修复时长 / 故障次数",
        "unit": "h/次",
        "owner": "cc-downtime",
        "requires": [68, 69],
        "caveats": ["修复时长指「停机到恢复生产」，不含等待备件之外的排队时间"],
    },
    "downtime.microstop": {
        "label": "小停机/空转",
        "formula": "时长 < 5 min 的停机事件计数与累计时长",
        "unit": "次",
        "owner": "cc-downtime",
        "requires": [62],
        "proxy": {
            "requires": [45],
            "label": "长读数事件里 < 5 min 的那一档",
            "bias": "偏低",
            "note": "采样间隔 60s，短于 60s 的小停看不见",
        },
    },
    "downtime.changeover": {
        "label": "换模/调整时间",
        "formula": "Σ 换模 + 换芯 + 调试时间",
        "unit": "min",
        "owner": "cc-downtime",
        "requires": [61],
    },

    # ---------------- 节拍 / 产能 ----------------
    "cycle.time": {
        "label": "循环时间（节拍）",
        "formula": "剔除长读数后的中位数 / p95 / 分位数",
        "unit": "s",
        "owner": "cc-cycle-time",
        "requires": [45],
        "caveats": [
            "PW_T_CYC 是时长寄存器，停机期间会累加，必须先按 1.5×中位数切掉长读数",
            "分布双峰（89.0 / 100.7 s），单一均值会误导",
        ],
    },
    "cycle.cv": {
        "label": "节拍稳定性",
        "formula": "cv = σ / μ（剔除长读数后）",
        "unit": "-",
        "owner": "cc-cycle-time",
        "requires": [45],
        "caveats": ["自相关 0.611~0.979，σ 被低估，任何 cv 阈值都要谨慎"],
    },
    "capacity.utilization": {
        "label": "产能利用（时间口径）",
        "formula": "(日历时间 − 停机) / 日历时间",
        "unit": "%",
        "owner": "cc-downtime",
        "requires": [59],
        "proxy": {"requires": [45], "label": "与可用率代理同源", "bias": "偏高"},
    },

    # ---------------- 工艺 ----------------
    "process.deviation": {
        "label": "工艺参数偏离（多变量）",
        "formula": "Hotelling T² + MYT 贡献分解",
        "unit": "-",
        "owner": "cc-multivariate",
        "requires": [46],
        "caveats": [
            "T² 的 UCL 依赖协方差估计，样本不足时用收缩估计",
            "变量组是人工声明的，不是自动聚出来的",
        ],
    },

    # ---------------- 质量 ----------------
    "quality.cpk": {
        "label": "过程能力 Cpk",
        "formula": "Cpk = min(USL−μ, μ−LSL) / 3σ",
        "unit": "-",
        "owner": "cc-spc",
        "requires": [48, 56],
        "proxy": {
            "requires": [56],
            "label": "算在每模次工艺参数上（13 个可统计点位）",
            "bias": "口径不同",
            "note": "工艺参数上的 Cpk 只能判「稳不稳」，不能判「产品合不合格」",
        },
        "caveats": ["规范限 20 条全是 provisional（k=3.99 派生），0 条 engineering"],
    },
    "quality.fpy": {
        "label": "一次合格率 FPY",
        "formula": "FPY = 合格数 / 投入数",
        "unit": "%",
        "owner": "cc-oee",
        "requires": [54, 58],
    },
    "quality.ppm": {
        "label": "客户端 PPM",
        "formula": "PPM = 投诉/退货数 / 出货数 × 1e6",
        "unit": "ppm",
        "owner": "cc-oee",
        "requires": [55, 58],
    },
    "quality.leak_rate": {
        "label": "气密性泄漏率",
        "formula": "泄漏率 Pa·mL/s 的分布与超限率",
        "unit": "Pa·mL/s",
        "owner": "cc-spc",
        "requires": [51],
    },
    "quality.porosity": {
        "label": "气孔率 / X-ray 缺陷",
        "formula": "缺陷等级分布 + 面积占比",
        "unit": "级 / mm²",
        "owner": "cc-spc",
        "requires": [49],
    },

    # ---------------- 维护 ----------------
    "maintenance.part_life": {
        "label": "易损件寿命（剩余可用模次）",
        "formula": "RUL = 累计模次上限 − 当前累计模次",
        "unit": "模次",
        "owner": "cc-downtime",
        "requires": [70, 14],
        "caveats": ["没有模次计数就没有寿命分母；没有备件更换记录就没有 label"],
    },
    "maintenance.pm_compliance": {
        "label": "预防性保养执行率",
        "formula": "实际执行 PM 数 / 计划 PM 数",
        "unit": "%",
        "owner": "cc-downtime",
        "requires": [67],
    },

    # ---------------- 能耗 / 安全 ----------------
    "energy.per_unit": {
        "label": "单位产品能耗",
        "formula": "耗电量 kWh / 合格产出件数",
        "unit": "kWh/件",
        "owner": "cc-oee",
        "requires": [73, 58],
    },
    "alarm.topn": {
        "label": "报警 TOP-N",
        "formula": "按 alarmCode 分组计数与时长",
        "unit": "次",
        "owner": "cc-rca",
        "requires": [],
        "sources": ["influx.equipment_alarm"],
    },
    "safety.estop": {
        "label": "安全停机次数",
        "formula": "急停/安全门/光幕触发计数",
        "unit": "次",
        "owner": "cc-downtime",
        "requires": [79],
    },

    # ---------------- 班次 ----------------
    "shift.compare": {
        "label": "班次差异",
        "formula": "A/B 两班的节拍与停机的差异检验",
        "unit": "-",
        "owner": "cc-shift-analysis",
        "requires": [63, 45],
        "caveats": ["只有 A/B 一个班次字段，没有班组与操作员；跨 08:00/20:00 的事件必须按比例拆分"],
    },
}


# ---------------------------------------------------------------------------
# 实测快照（离线读取）
# ---------------------------------------------------------------------------
_AVAIL_CACHE: Dict[str, Any] = {}


def availability_path() -> Path:
    return cc_paths.paths().data_availability


def availability(refresh: bool = False) -> Dict[str, Any]:
    """读取 ``conf/cc_data_availability.json``（缺失时返回空骨架）。"""
    if not refresh and "avail" in _AVAIL_CACHE:
        return _AVAIL_CACHE["avail"]
    p = availability_path()
    if not p.exists():
        data: Dict[str, Any] = {"_meta": {}, "influx": {"measurements": {}},
                                "mysql": {}, "config": {}}
    else:
        data = json.loads(p.read_text(encoding="utf-8"))
    _AVAIL_CACHE["avail"] = data
    return data


def clear_cache() -> None:
    _AVAIL_CACHE.clear()


def _probed_at() -> Optional[_dt.datetime]:
    raw = str((availability().get("_meta") or {}).get("probed_at") or "")
    if not raw:
        return None
    try:
        return _dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def stale_warning() -> Optional[str]:
    """实测快照超过 :data:`STALE_DAYS` 天时的提示；新鲜则返回 ``None``。"""
    ts = _probed_at()
    if ts is None:
        return "实测快照 conf/cc_data_availability.json 缺失或没有 probed_at，就绪度不可信"
    now = _dt.datetime.now(ts.tzinfo) if ts.tzinfo else _dt.datetime.now()
    days = (now - ts).total_seconds() / 86400.0
    if days > STALE_DAYS:
        return (f"实测快照已 {days:.1f} 天未刷新（阈值 {STALE_DAYS} 天），"
                "请重跑 cc-data-gap 的 availability_probe.py")
    return None


def _table_rows(key: str) -> Optional[int]:
    """``influx.equipment_status`` / ``mysql.cc_capability_index`` → 行数。"""
    parts = str(key).split(".")
    if len(parts) != 2:
        return None
    kind, name = parts
    av = availability()
    if kind == "influx":
        node = ((av.get("influx") or {}).get("measurements") or {}).get(name) or {}
    else:
        node = (((av.get(kind) or {}).get("tables")) or {}).get(name) or {}
    rows = node.get("rows")
    try:
        return int(rows)
    except (TypeError, ValueError):
        return None


def _config_value(key: str) -> Any:
    """``takt_time_s`` / ``specs.engineering`` → 实测快照 config 段里的值。"""
    cur: Any = availability().get("config") or {}
    for part in str(key).split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _gate_pass(name: str, value: Any) -> bool:
    """闸门判定：非空、非 0、非空集合才算"就绪"。"""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value) > 0
    if isinstance(value, (str, list, dict)):
        return len(value) > 0
    return True


# ---------------------------------------------------------------------------
# 查询 API
# ---------------------------------------------------------------------------
def all_ids() -> List[str]:
    return list(KPI_DEFS.keys())


def get(kpi_id: str) -> Dict[str, Any]:
    d = KPI_DEFS.get(str(kpi_id))
    if d is None:
        raise KeyError(
            f"未注册的 KPI：{kpi_id!r}；可用：{', '.join(all_ids())}")
    return {"id": kpi_id, **d}


def exists(kpi_id: str) -> bool:
    return str(kpi_id) in KPI_DEFS


def requires_of(kpi_id: str) -> List[int]:
    """该 KPI 的硬依赖清单项序号（含各要素依赖，不含代理路径）。"""
    d = KPI_DEFS.get(str(kpi_id)) or {}
    nos: List[int] = [int(x) for x in (d.get("requires") or [])]
    for comp in d.get("components") or []:
        nos.extend(requires_of(comp))
    seen: List[int] = []
    for n in nos:
        if n not in seen:
            seen.append(n)
    return sorted(seen)


def kpis_blocked_by(no: int) -> List[str]:
    """反查：第 ``no`` 项支撑了哪些 KPI（硬依赖或代理依赖）。"""
    out: List[str] = []
    for kid, d in KPI_DEFS.items():
        deps = {int(x) for x in (d.get("requires") or [])}
        proxy = d.get("proxy") or {}
        deps |= {int(x) for x in (proxy.get("requires") or [])}
        for comp in d.get("components") or []:
            c = KPI_DEFS.get(comp) or {}
            deps |= {int(x) for x in (c.get("requires") or [])}
            deps |= {int(x) for x in ((c.get("proxy") or {}).get("requires") or [])}
        if int(no) in deps:
            out.append(kid)
    return out


# ---------------------------------------------------------------------------
# 就绪度推导
# ---------------------------------------------------------------------------
def _worst(a: str, b: str) -> str:
    return a if RANK.get(a, 0) <= RANK.get(b, 0) else b


def _check_items(nos: Sequence[int]) -> Tuple[str, List[str], List[str], List[int]]:
    """检查一组清单项 → ``(就绪度, have, missing, 缺的序号)``。"""
    try:
        import cc_manifest as mf  # noqa: WPS433
    except Exception:                       # noqa: BLE001
        return "blocked", [], ["清单模块不可用"], list(nos)
    if not nos:
        return "ready", [], [], []
    state = "ready"
    have: List[str] = []
    missing: List[str] = []
    lacking: List[int] = []
    for no in nos:
        r = mf.readiness_of(no)
        it = mf.get(no) or {}
        desc = f"#{no} {it.get('name') or ''}".strip()
        if r == "ready":
            have.append(f"{desc}（{mf.status_zh(mf.status_of(no))}）")
        elif r == "partial":
            have.append(f"{desc}（{mf.status_zh(mf.status_of(no))}）")
            missing.append(f"{desc}：{mf.note_of(no) or '语义不全，只能作代理'}")
            lacking.append(int(no))
        else:
            missing.append(f"{desc}：{mf.note_of(no) or mf.status_zh(mf.status_of(no))}")
            lacking.append(int(no))
        state = _worst(state, r)
    return state, have, missing, lacking


def _check_gates(d: Dict[str, Any]) -> Tuple[str, List[str], List[str], List[str]]:
    """检查 config / sources 闸门 → ``(就绪度, have, missing, 缺的键)``。"""
    state = "ready"
    have: List[str] = []
    missing: List[str] = []
    lacking: List[str] = []
    for key in d.get("config") or []:
        val = _config_value(key)
        if _gate_pass(key, val):
            have.append(f"配置 {key} = {val}")
        else:
            missing.append(f"配置 {key} 未提供（当前 {val!r}），需 MES/工艺主数据")
            lacking.append(f"config.{key}")
            state = _worst(state, "blocked")
    for key in d.get("sources") or []:
        rows = _table_rows(key)
        if rows is not None and rows > 0:
            have.append(f"{key} 有 {rows} 行")
        else:
            missing.append(f"{key} 无数据（{0 if rows is None else rows} 行），需开通该数据流")
            lacking.append(str(key))
            state = _worst(state, "blocked")
    return state, have, missing, lacking


def status(kpi_id: str, *, values: Optional[Dict[str, Any]] = None,
           with_components: bool = True) -> Dict[str, Any]:
    """给出一个 KPI 的完整就绪度结论。

    返回::

        {"id","label","formula","unit","owner",
         "status":"ready|partial|blocked",
         "value": None,                       # 本模块不算值
         "source": "measured|proxy|none",
         "integer_output_allowed": bool,
         "components": {...},                 # 仅复合 KPI
         "have": [...], "missing": [...], "unlock": [...],
         "caveats": [...], "stale_warning": ...}
    """
    kid = str(kpi_id)
    d = get(kid)
    values = values or {}

    # 复合 KPI：由子项聚合
    if d.get("components"):
        comps = {}
        state = "ready"
        for comp in d["components"]:
            cs = status(comp, values=values, with_components=False)
            comps[comp] = cs
            state = _worst(state, cs["status"])
        allowed, why = integer_allowed(kid, comps)
        return {
            "id": kid, "label": d["label"], "formula": d["formula"],
            "unit": d.get("unit"), "owner": d.get("owner"),
            "status": state,
            "value": None,
            "source": "none" if state == "blocked" else ("measured" if state == "ready" else "mixed"),
            "integer_output_allowed": allowed,
            "integer_output_reason": why,
            "components": comps if with_components else {},
            "have": [f"{c['label']}：{c['status']}" for c in comps.values()],
            "missing": [m for c in comps.values() for m in c["missing"]],
            "unlock": [u for c in comps.values() for u in c["unlock"]],
            "caveats": list(d.get("caveats") or []),
            "stale_warning": stale_warning(),
        }

    item_state, have, missing, _lacking = _check_items(d.get("requires") or [])
    gate_state, ghave, gmissing, _glacking = _check_gates(d)
    have += ghave
    missing += gmissing
    state = _worst(item_state, gate_state)
    # 来源口径：ready/partial 且没走代理 = 数据是实测的（只是不全）；blocked = 没有
    source = "measured" if state in ("ready", "partial") else "none"

    # 代理路径：硬依赖不 ready 但有可用代理 → 只能到 partial
    proxy = d.get("proxy") or {}
    if state != "ready" and proxy:
        p_state, p_have, p_missing, _ = _check_items(proxy.get("requires") or [])
        # 代理本身部分就绪也算可用（结论封顶 partial，永远不会变成 ready）
        if p_state in ("ready", "partial"):
            state = "partial"
            source = "proxy"
            have = p_have + [f"代理路径：{proxy.get('label')}"]
            missing = [f"（缺失，当前用代理）{m}" for m in missing]
            bias = proxy.get("bias")
            if bias:
                have.append(f"代理偏差方向：{bias}")
            if proxy.get("note"):
                have.append(f"代理口径：{proxy['note']}")
            if p_state == "partial":
                have.append("代理自身也只是部分就绪，因此结论封顶 partial")
        else:
            missing += p_missing

    # unlock：把缺的清单项翻译成"补什么"
    unlock: List[str] = []
    try:
        import cc_manifest as mf  # noqa: WPS433
    except Exception:                       # noqa: BLE001
        mf = None  # type: ignore
    if mf is not None:
        for no in (d.get("requires") or []):
            if mf.readiness_of(no) == "ready":
                continue
            it = mf.get(no) or {}
            unlock.append(
                f"补采集清单第 {no} 项「{it.get('name')}」"
                f"（{it.get('pri')} / {it.get('proto')} / {it.get('freq')}）")
    for key in (d.get("sources") or []):
        if (_table_rows(key) or 0) <= 0:
            unlock.append(f"开通数据流 {key}")
    for key in (d.get("config") or []):
        if not _gate_pass(key, _config_value(key)):
            unlock.append(f"提供配置 config.{key}（MES/工艺主数据）")

    out = {
        "id": kid, "label": d["label"], "formula": d["formula"],
        "unit": d.get("unit"), "owner": d.get("owner"),
        "status": state,
        "value": values.get(kid),
        "source": source,
        "integer_output_allowed": bool(d.get("single_value")) and state == "ready",
        "integer_output_reason": "",
        "components": {},
        "have": have,
        "missing": missing,
        "unlock": unlock,
        "caveats": list(d.get("caveats") or []),
        "stale_warning": stale_warning(),
    }
    if d.get("single_value"):
        ok, why = integer_allowed(kid)
        out["integer_output_allowed"] = ok
        out["integer_output_reason"] = why
    return out


def status_all(*, only: Optional[Sequence[str]] = None) -> Dict[str, Dict[str, Any]]:
    ids = list(only) if only else all_ids()
    return {k: status(k) for k in ids}


# ---------------------------------------------------------------------------
# 整值闸门（唯一放行口）
# ---------------------------------------------------------------------------
def integer_allowed(kpi_id: str = "oee",
                    components: Optional[Dict[str, Dict[str, Any]]] = None
                    ) -> Tuple[bool, str]:
    """**唯一**判断"能不能输出一个整的 OEE 百分比"的地方。

    放行条件（全部满足）：

    1. 三个要素（A/P/Q）状态都是 ``ready``
    2. 三个要素的 ``source`` 都是 ``measured``（不能有任何代理）
    3. 没有 config / sources 闸门未通过

    任何一条不满足就返回 ``(False, 原因)``。调用方**不得**自己判断，
    也不得在 ``False`` 时输出任何形式的 OEE 百分数。
    """
    kid = str(kpi_id)
    d = get(kid)
    if not d.get("components"):
        return (d.get("single_value") and status(kid)["status"] == "ready",
                "单一 KPI：就绪即可输出")

    comps = components
    if comps is None:
        comps = {c: status(c, with_components=False) for c in d["components"]}

    reasons: List[str] = []
    for comp in d["components"]:
        cs = comps.get(comp) or {}
        label = cs.get("label") or comp
        st = cs.get("status")
        src = cs.get("source")
        if st != "ready":
            detail = (cs.get("missing") or ["未知原因"])[0]
            reasons.append(f"{label} {st}：{detail}")
        elif src != "measured":
            reasons.append(f"{label} 就绪但来源是 {src}，不是实测")
    if reasons:
        return False, "；".join(reasons)
    return True, "三要素全部实测就绪"


def why_blocked(kpi_id: str = "oee") -> Dict[str, Any]:
    """给页面/接口用的精简版：只留"缺什么、补什么"。"""
    s = status(kpi_id)
    return {
        "id": s["id"], "label": s["label"], "status": s["status"],
        "integer_output_allowed": s["integer_output_allowed"],
        "why": s["integer_output_reason"] or (s["missing"][0] if s["missing"] else ""),
        "missing": s["missing"],
        "unlock": s["unlock"],
    }


# ---------------------------------------------------------------------------
# 展示
# ---------------------------------------------------------------------------
_STATUS_ZH = {"ready": "就绪", "partial": "部分就绪", "blocked": "阻塞"}


def status_zh(state: str) -> str:
    return _STATUS_ZH.get(str(state), str(state))


def as_rows(kpis: Optional[Iterable[str]] = None,
            *, values: Optional[Dict[str, Any]] = None) -> List[List[Any]]:
    """压成表格行：KPI / 名称 / 状态 / 来源 / 负责技能 / 缺什么。"""
    rows = []
    for kid in (kpis or all_ids()):
        s = status(kid, values=values, with_components=False)
        rows.append([
            kid, s["label"], status_zh(s["status"]), s["source"],
            s["owner"], (s["missing"] or ["—"])[0],
        ])
    return rows


def thresholds_cfg() -> Dict[str, Any]:
    """``conf/cc_thresholds.json`` 的 ``oee`` 段（口径提示用）。"""
    return (cd.thresholds().get("oee") or {})


__all__ = [
    "RANK", "STALE_DAYS", "OEE_COMPONENTS", "KPI_DEFS",
    "availability_path", "availability", "clear_cache",
    "stale_warning",
    "all_ids", "get", "exists", "requires_of", "kpis_blocked_by",
    "status", "status_all", "integer_allowed", "why_blocked",
    "status_zh", "as_rows", "thresholds_cfg",
]
