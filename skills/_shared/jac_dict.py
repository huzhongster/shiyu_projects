# -*- coding: utf-8 -*-
"""jac_dict —— 元数据字典的统一读取入口。

技能脚本**禁止**自己去读 ``dict/*.json`` 或拼 SQL 元信息，一律走本模块。
这样做的好处：路径、缓存、指纹校验、缺失报错全在一处，技能代码只剩业务逻辑。

字典来源：
    tools/gen_dictionary.py            → point_dictionary / graph_dictionary /
                                          enum_dictionary / conf/jac_spec_limits
    tools/gen_tdengine_dictionary.py   → equipment_dictionary / ts_dictionary
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

try:  # 包内相对导入（server 侧）
    from . import jac_paths  # type: ignore[import-not-found]
except ImportError:  # 技能脚本平铺导入（sys.path 注入 _shared）
    import jac_paths  # type: ignore[no-redef]

__all__ = [
    "DICTS", "load", "verify_all", "points", "point", "point_ids", "label", "processes",
    "equipment", "equipment_codes", "equipment_items", "resolve_equipment",
    "ts", "graph", "enums", "enum_values",
    "spec", "spec_points", "reload",
]

DICTS = {
    "point": "point_dictionary",
    "equipment": "equipment_dictionary",
    "ts": "ts_dictionary",
    "graph": "graph_dictionary",
    "enum": "enum_dictionary",
    "spec": "jac_spec_limits",
}


def _path(key: str) -> Path:
    if key not in DICTS:
        raise KeyError(f"未知字典 {key!r}，可选: {sorted(DICTS)}")
    name = DICTS[key]
    # spec 住在 conf/，其余在 dict/
    return jac_paths.conf_path(name) if key == "spec" else jac_paths.dict_path(name)


@lru_cache(maxsize=16)
def _load_cached(path_str: str, mtime: float) -> dict[str, Any]:
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


def load(key: str, *, required: bool = True) -> dict[str, Any]:
    """读取字典全文。用 (路径, mtime) 做缓存键，文件更新后自动失效。

    Args:
        key: ``point`` / ``equipment`` / ``ts`` / ``graph`` / ``enum`` / ``spec``
        required: False 时文件缺失返回空 dict 而非抛错（用于可选字典）。

    Raises:
        FileNotFoundError: ``required=True`` 且文件不存在，附带生成命令提示。
    """
    path = _path(key)
    if not path.exists():
        if not required:
            return {}
        raise FileNotFoundError(
            f"字典缺失: {path}\n"
            f"请先运行: python tools/gen_dictionary.py --only {key}"
        )
    return _load_cached(str(path), path.stat().st_mtime)


def reload() -> None:
    """清空缓存（同一进程内改了字典文件时用）。"""
    _load_cached.cache_clear()


def verify_all() -> dict[str, dict[str, Any]]:
    """校验每个字典的 sha256 指纹是否与文件一致。

    Returns:
        ``{key: {"path":..., "status": "ok"|"missing"|"nosum"|"drift", ...}}``
        ``drift`` 表示文件被手工改动过 —— 技能应把它当**告警**报出来，
        因为手工改动意味着字典不再代表真实库结构。
    """
    out: dict[str, dict[str, Any]] = {}
    for key in DICTS:
        path = _path(key)
        rel = str(path.relative_to(jac_paths.PROJECT_ROOT))
        if not path.exists():
            out[key] = {"path": rel, "status": "missing"}
            continue
        side = path.with_suffix(path.suffix + ".sha256")
        actual = hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
        if not side.exists():
            out[key] = {"path": rel, "status": "nosum", "actual": actual}
            continue
        recorded = side.read_text(encoding="utf-8").strip()
        out[key] = {
            "path": rel,
            "status": "ok" if recorded == actual else "drift",
            "recorded": recorded,
            "actual": actual,
        }
    return out


# ── 涂装工艺参数点 ──────────────────────────────────────────────────────
def points() -> dict[str, Any]:
    return load("point").get("points", {})


def point(point_id: str) -> dict[str, Any] | None:
    """按点号取工艺+实测信息；不存在返回 None（调用方负责报错文案）。"""
    return points().get(point_id)


def point_ids() -> list[str]:
    return sorted(points())


def label(point_id: str) -> str:
    """点的展示名，例如 ``MQ-03 色差ΔE``。找不到就原样返回点号。"""
    p = point(point_id)
    return f"{point_id} {p['part_name']}" if p and p.get("part_name") else point_id


def processes() -> list[str]:
    """涂装工序名称列表（前处理/电泳/中涂/面漆/...）。"""
    return load("point").get("_meta", {}).get("processes", [])


# ── 设备 ──────────────────────────────────────────────────────────────────
def equipment() -> dict[str, Any]:
    return load("equipment").get("items", {})


def equipment_codes(device_class: str | None = None) -> list[str]:
    """设备键列表；给了 ``device_class``（ASU/EAU/ARU/EW/PE/...）则按类型过滤。"""
    items = equipment()
    if device_class is None:
        return sorted(items)
    return sorted(k for k, v in items.items()
                  if str(v.get("device_class") or "").upper() == device_class.upper())


def _equipment_entry(subtable: str, item: dict[str, Any]) -> dict[str, Any]:
    """补上 ``subtable_name`` / ``uid`` 两个派生字段，调用方不用再拼。"""
    return {
        **item,
        "subtable_name": str(item.get("subtable_name") or subtable),
        "uid": str(item.get("physical_key") or "").replace("|", "/"),
    }


def equipment_items() -> list[dict[str, Any]]:
    """全部设备条目（100 台），每项带 ``subtable_name`` / ``uid``。"""
    return [_equipment_entry(sub, item) for sub, item in equipment().items()
            if isinstance(item, dict)]


def resolve_equipment(value: str) -> list[dict[str, Any]]:
    """设备标识 → 设备条目列表（0..N）。

    接受三种写法，按优先级精确匹配：
      1. 子表名（``d_*`` / ``p_*``）；
      2. ``区域/系统/设备`` uid（``/`` 或 ``|`` 分隔）；
      3. ``device_code``（**可能跨区域复用**，所以返回列表而不是单个）。

    Returns:
        命中条目列表；每项含 ``subtable_name``、``uid``、``device_code`` 等。
        找不到返回 ``[]``，由调用方决定报错文案。
    """
    raw = str(value or "").strip()
    if not raw:
        return []
    items = equipment()

    # 1) 子表名
    if raw in items and isinstance(items[raw], dict):
        return [_equipment_entry(raw, items[raw])]

    # 2) uid（physical_key 用 | 存，外部习惯 /）
    uid = raw.replace("|", "/")
    hits = [sub for sub, item in items.items()
            if isinstance(item, dict)
            and str(item.get("physical_key") or "").replace("|", "/") == uid]

    # 3) device_code
    if not hits:
        hits = [sub for sub, item in items.items()
                if isinstance(item, dict)
                and str(item.get("device_code") or "") == raw]

    return [_equipment_entry(sub, items[sub]) for sub in sorted(hits)]


# ── 时序 / 图谱 ───────────────────────────────────────────────────────────
def ts() -> dict[str, Any]:
    return load("ts")


def graph() -> dict[str, Any]:
    return load("graph")


# ── 枚举 ──────────────────────────────────────────────────────────────────
def enums() -> dict[str, Any]:
    return load("enum").get("enums", {})


def enum_values(key: str) -> list[str]:
    """取某枚举的全部字面量值（不含 NULL）。

    技能里写 SQL 的 IN 列表应当从这里生成，而不是手敲字符串：
    手敲会漏掉 ``D-SLIP`` 这种「以为有其实没有」的值。
    """
    spec = enums().get(key)
    if not spec:
        return []
    return [str(v["value"]) for v in spec.get("values", []) if v.get("value") is not None]


# ── 规格限（唯一合法来源）────────────────────────────────────────────────
def spec(point_id: str) -> dict[str, Any] | None:
    """取某参数点的规格限（target/lsl/usl/unit/nature）。

    ⚠ 红线：任何限值都必须来自这里（原始出处 ``mes_paint_process_spec``，
    取值见手册 JH-PNT-STD-002 第 9 章），**严禁**用样本均值 ±3σ 反推。
    """
    return load("spec").get("points", {}).get(point_id)


def spec_points() -> dict[str, Any]:
    return load("spec").get("points", {})
