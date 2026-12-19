# -*- coding: utf-8 -*-
"""core.skill_bridge — 后端 → 技能层（skills/**）的唯一正式接缝（P1-5）

背景
----
历史上后端各处路由/服务模块各自 `sys.path.insert(0, "skills/_shared")` 再
`from seat_device_query import ...`，导致：
  1. 依赖方向倒置（后端直接按文件路径依赖技能脚本，而非技能脚本依赖后端）；
  2. `sys.path` hack 散落十多个文件，导入顺序/优先级难以推理；
  3. 技能脚本改名/移动会静默影响后端。

约定（P1-5 之后）
----------------
* 后端代码 **只允许** 通过本模块访问 skills/ 下的脚本与共享库；
* 全仓后端不得出现 `sys.path.insert(..., "skills/...")`；
* 本模块内部完成一次性的技能目录注入，并对外提供**惰性**符号导出
  （PEP 562 `__getattr__`），因此某个技能模块导入失败不会牵连其它路由模块。
* 惰性符号每次访问都重新解析 `sys.modules`，以便测试打桩（如
  `sys.modules["seat_topology"] = fake`）能够生效。

用法::

    from core.skill_bridge import LINE_CONFIG, SeatDeviceQuery, SeatTopology

技能脚本自身（`skills/**/scripts/*.py` CLI 入口）仍按原有方式自行注入路径，
不属于"后端 import skills"，不在本模块管辖范围内。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: 技能层需要注入 sys.path 的目录（顺序即最终优先级：靠后者优先）
SKILL_DIRS: tuple[Path, ...] = (
    PROJECT_ROOT / "skills" / "_shared",
    PROJECT_ROOT / "skills" / "ontology" / "scripts",
    PROJECT_ROOT / "skills" / "seat-device-query" / "scripts",
    PROJECT_ROOT / "skills" / "influxdb-skill" / "scripts",
    PROJECT_ROOT / "skills" / "demand-forecast" / "scripts",
    PROJECT_ROOT / "skills" / "metric-threshold-monitor" / "scripts",
    PROJECT_ROOT / "skills" / "downtime-monitor" / "scripts",
)

_installed = False


def ensure_paths() -> None:
    """幂等地把项目根与技能目录注入 sys.path（本模块是唯一注入点）。"""
    global _installed
    for _p in (*SKILL_DIRS, PROJECT_ROOT):
        _s = str(_p)
        if _s not in sys.path:
            sys.path.insert(0, _s)
    _installed = True


def skill_script(name: str) -> Path:
    """返回技能脚本目录的绝对路径（供需要显式路径的场景使用）。"""
    return PROJECT_ROOT / "skills" / name / "scripts"


# ── 惰性符号表：对外名称 → (技能模块名, 模块内属性名) ──
# 属性名为 None 表示直接返回模块本身。
_SYMBOLS: dict[str, tuple[str, str | None]] = {
    # 座椅产线共享库（skills/_shared）
    "SeatTopology": ("seat_topology", "SeatTopology"),
    "SeatDeviceQuery": ("seat_device_query", "SeatDeviceQuery"),
    "SeatStatsCalculator": ("seat_stats", "SeatStatsCalculator"),
    "LINE_CONFIG": ("seat_lines_config", "LINE_CONFIG"),
    "DEFAULT_LINE": ("seat_lines_config", "DEFAULT_LINE"),
    "DEFAULT_BUCKET": ("seat_lines_config", "DEFAULT_BUCKET"),
    # APS 契约与数据访问（skills/_shared）
    "fetch_anomaly_history": ("aps_data_access", "fetch_anomaly_history"),
    "fetch_bom": ("aps_data_access", "fetch_bom"),
    "fetch_inventory": ("aps_data_access", "fetch_inventory"),
    "fetch_line_resources": ("aps_data_access", "fetch_line_resources"),
    "fetch_material_intransit": ("aps_data_access", "fetch_material_intransit"),
    "fetch_motor_noise_test": ("aps_data_access", "fetch_motor_noise_test"),
    "fetch_order_changes": ("aps_data_access", "fetch_order_changes"),
    "fetch_outsourcing": ("aps_data_access", "fetch_outsourcing"),
    "fetch_sales_orders": ("aps_data_access", "fetch_sales_orders"),
    "aps_contract": ("aps_contract", None),
    # 停机监控引擎（skills/downtime-monitor/scripts）
    "run_monitor": ("cli_monitor", "run_monitor"),
    # 需求预测引擎（skills/demand-forecast/scripts）
    "forecast_demand": ("engine_forecast", "forecast_demand"),
    # 指标阈值引擎（skills/metric-threshold-monitor/scripts）
    "evaluate": ("engine_metric_threshold", "evaluate"),
    "should_notify": ("engine_metric_threshold", "should_notify"),
    # 本体层（skills/ontology/scripts）
    "OntologyGraph": ("ontology_graph", "OntologyGraph"),
    "ontology_vocab": ("ontology_vocab", None),
    "CLASSES": ("ontology_vocab", "CLASSES"),
    "EDGE_LABELS": ("ontology_vocab", "EDGE_LABELS"),
    "FIELD_PROPS": ("ontology_vocab", "FIELD_PROPS"),
    "PROPERTIES": ("ontology_vocab", "PROPERTIES"),
    "SEAT": ("ontology_vocab", "SEAT"),
    "SEATID": ("ontology_vocab", "SEATID"),
    # PFMEA 解析（skills/ontology/scripts）
    "pfmea_graph": ("pfmea_graph", None),
    "build_jsonld": ("parse_pfmea", "build_jsonld"),
    "parse_workbook": ("parse_pfmea", "parse_workbook"),
    "parse_workbook_obj": ("parse_pfmea", "parse_workbook_obj"),
}

__all__ = [
    "PROJECT_ROOT",
    "SKILL_DIRS",
    "ensure_paths",
    "skill_script",
    *sorted(_SYMBOLS),
]

ensure_paths()


def __getattr__(name: str):  # PEP 562：惰性按需导入技能模块
    entry = _SYMBOLS.get(name)
    if entry is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr = entry
    # 若调用方已自行注入同名模块（测试打桩 / 显式覆盖），优先尊重 sys.modules；
    # 且不缓存到 globals()，使打桩在后续访问时依然生效。
    module = sys.modules.get(mod_name)
    if module is None:
        module = importlib.import_module(mod_name)
    return module if attr is None else getattr(module, attr)


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_SYMBOLS))
