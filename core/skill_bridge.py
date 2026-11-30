# -*- coding: utf-8 -*-
"""core.skill_bridge — 后端 → 技能层（``skills/**``）的唯一正式接缝。

背景
----
技能层（``skills/_shared`` + ``skills/cc-*/scripts``）是本项目**统计口径与取数口径
的唯一真相源**：Flux 只在 ``cc_db`` 里写，统计公式只在 ``cc_stats`` / ``_spc`` 里写，
字典只在 ``dict/`` 里、由 ``cc_dict`` 读。后端若各自 ``sys.path.insert`` 再
``import _spc``，会出现依赖方向倒置、导入顺序不可推理、技能改名静默失效三类问题。

约定
----
* 后端代码 **只允许** 通过本模块访问 ``skills/`` 下的脚本与共享库；
* 全仓后端不得出现 ``sys.path.insert(..., "skills/...")``；
* 本模块内部完成一次性路径注入，并对外提供**惰性**符号导出
  （PEP 562 ``__getattr__``），因此某个技能模块导入失败不会牵连其它路由模块；
* 惰性符号每次访问都重新检查 ``sys.modules``，便于测试打桩
  （``sys.modules["_spc"] = fake``）即时生效。

为什么只导出「模块」而不扁平导出函数
------------------------------------
技能层存在天然重名：``cc_stats.summary`` 与 ``cc_dict.summary`` 语义不同，
``cc_specs.get/delete/resolve`` 与内置名/常用动词撞名。扁平导出会让
``from core.skill_bridge import summary`` 产生歧义，因此这里只导出模块句柄::

    from core.skill_bridge import cc_stats, _spc
    cc_stats.summary(values)
    _spc.modality(values)

需要「点位元数据 + 数据加载」这类复合语义时，用后端的 ``core.samples`` /
``core.ts_source``（它们内部也是走本模块），不要直接拼技能层调用。

技能脚本自身（``skills/**/scripts/*.py`` 的 CLI 入口）仍按原有方式自行注入路径，
不属于「后端 import skills」，不在本模块管辖范围内。
"""
from __future__ import annotations

import importlib
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger("changcheng_agent")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SKILL_BASE_DIR = PROJECT_ROOT / "skills"


def _discover_skill_dirs() -> tuple[Path, ...]:
    """``skills/_shared`` + 全部 ``skills/*/scripts``（顺序稳定：字母序）。"""
    dirs: List[Path] = [SKILL_BASE_DIR / "_shared"]
    if SKILL_BASE_DIR.is_dir():
        for child in sorted(SKILL_BASE_DIR.iterdir()):
            scripts = child / "scripts"
            if child.is_dir() and scripts.is_dir():
                dirs.append(scripts)
    return tuple(dirs)


#: 技能层需要注入 sys.path 的目录（顺序即最终优先级：靠后者优先）
SKILL_DIRS: tuple[Path, ...] = _discover_skill_dirs()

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
    """返回某个技能脚本目录的绝对路径（供需要显式路径的场景使用）。

    ``skill_script("cc-spc")`` → ``<root>/skills/cc-spc/scripts``
    """
    return SKILL_BASE_DIR / name / "scripts"


# ── 惰性符号表：对外名称 → (技能模块名, 模块内属性名) ──
# 属性名为 None 表示直接返回模块本身。
_SYMBOLS: Dict[str, tuple] = {
    # ── skills/_shared 共享库（取数/统计/规格/字典/报告）──
    "cc_db": ("cc_db", None),
    "cc_stats": ("cc_stats", None),
    "cc_specs": ("cc_specs", None),
    "cc_dict": ("cc_dict", None),
    "cc_paths": ("cc_paths", None),
    "cc_env": ("cc_env", None),
    "cc_prep": ("cc_prep", None),
    "cc_report": ("cc_report", None),
    "cc_cli": ("cc_cli", None),
    # ── 采集清单 / KPI 门禁（OEE 整值门禁的唯一实现就在 cc_kpi）──
    "cc_manifest": ("cc_manifest", None),
    "cc_kpi": ("cc_kpi", None),
    # ── skills/cc-spc/scripts 统计口径（Cp/Cpk、控制限、模态、自相关）──
    "_spc": ("_spc", None),
    # ── 新技能内核（缺口矩阵 / 停机 / OEE / 多变量）──
    "_gap": ("_gap", None),
    "_downtime": ("_downtime", None),
    "_oee": ("_oee", None),
    "_mv": ("_mv", None),
    # cc-cycle-time 内核：设备解析（pick_device）与循环时间口径的唯一实现，
    # 供 /api/oee/* 在取数前校验设备号，避免打错设备号却拿到一份空报告。
    "_cycle": ("_cycle", None),
    # ── 少量高频且无歧义的扁平符号（其余一律走模块前缀）──
    "capability": ("_spc", "capability"),
    "modality": ("_spc", "modality"),
    "autocorr1": ("_spc", "autocorr1"),
    "cpk_good": ("_spc", "cpk_good"),
    "cpk_marginal": ("_spc", "cpk_marginal"),
    "suggested_k": ("_spc", "suggested_k"),
    "measurement": ("cc_dict", "measurement"),
    "line_info": ("cc_dict", "line_info"),
    "shift_windows": ("cc_dict", "shift_windows"),
}

__all__ = [
    "PROJECT_ROOT",
    "SKILL_BASE_DIR",
    "SKILL_DIRS",
    "ensure_paths",
    "skill_script",
    "probe",
    *sorted(_SYMBOLS),
]

ensure_paths()


def __getattr__(name: str) -> Any:  # PEP 562：惰性按需导入技能模块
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


def __dir__() -> List[str]:
    return sorted(set(globals()) | set(_SYMBOLS))


def probe() -> Dict[str, Any]:
    """探测技能层可用性（供 ``/health`` 与启动日志使用）。

    Returns:
        ``{"root", "dirs", "modules": {名: "ok"|错误摘要}, "ok", "failed"}``
    """
    modules: Dict[str, str] = {}
    failed: List[str] = []
    this = sys.modules[__name__]
    for name in _SYMBOLS:
        try:
            getattr(this, name)          # 触发 PEP 562 惰性导入
            modules[name] = "ok"
        except Exception as exc:  # noqa: BLE001 —— 探测本身不能抛
            modules[name] = f"{type(exc).__name__}: {exc}"
            failed.append(name)
    return {
        "root": str(SKILL_BASE_DIR),
        "dirs": [str(p) for p in SKILL_DIRS],
        "modules": modules,
        "ok": len(modules) - len(failed),
        "failed": failed,
    }
