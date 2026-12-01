# -*- coding: utf-8 -*-
"""jac_dict —— 元数据字典的统一读取入口。

技能脚本**禁止**自己去读 ``dict/*.json`` 或拼 SQL 元信息，一律走本模块。
这样做的好处：路径、缓存、指纹校验、缺失报错全在一处，技能代码只剩业务逻辑。

字典来源见 ``tools/gen_dictionary.py``：
    point_dictionary / equipment_dictionary / ts_dictionary /
    graph_dictionary / enum_dictionary / conf/jac_spec_limits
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
    "DICTS", "load", "verify_all", "points", "point", "point_ids", "label", "doors",
    "equipment", "equipment_codes", "ts", "graph", "enums", "enum_values",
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


# ── 拧紧点 ────────────────────────────────────────────────────────────────
def points() -> dict[str, Any]:
    return load("point").get("points", {})


def point(point_id: str) -> dict[str, Any] | None:
    """按点号取工艺+实测信息；不存在返回 None（调用方负责报错文案）。"""
    return points().get(point_id)


def point_ids() -> list[str]:
    return sorted(points())


def label(point_id: str) -> str:
    """点的展示名，例如 ``LH-09 锁体-1号``。找不到就原样返回点号。"""
    p = point(point_id)
    return f"{point_id} {p['part_name']}" if p and p.get("part_name") else point_id


def doors() -> list[str]:
    """门的排序列表（左前/右前/左后/右后）。"""
    return load("point").get("_meta", {}).get("doors", [])


# ── 设备 ──────────────────────────────────────────────────────────────────
def equipment() -> dict[str, Any]:
    return load("equipment").get("items", {})


def equipment_codes(resource_type: str | None = None) -> list[str]:
    items = equipment()
    if resource_type is None:
        return sorted(items)
    return sorted(k for k, v in items.items() if v.get("resource_type") == resource_type)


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
    """取某点的规格限（含 torque.lsl/usl/target 与 angle）。

    ⚠ 红线：任何限值都必须来自这里（原始出处 ``mes_process_route``），
    **严禁**用样本均值 ±3σ 反推，那会把工序自身波动当成规格。
    """
    return load("spec").get("points", {}).get(point_id)


def spec_points() -> dict[str, Any]:
    return load("spec").get("points", {})
