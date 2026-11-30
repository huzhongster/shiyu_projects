# -*- coding: utf-8 -*-
"""规范限账本 —— 规格上下限（LSL/USL/Target）存在哪、怎么改、改了留痕。

## 为什么不用 sqlite

这是**要人工评审、要能进 git diff、要能在事故复盘里被引用**的配置，不是日志。
一份 ``conf/spec_limits.json`` 可以直接 diff 出「谁把 12.0 改成了 11.5」，
事故复盘时这一点比查询灵活重要得多。运行账本（快照/用量）才进 sqlite。

## 三个必须做对的细节

1. **写要加锁**：``fcntl.flock`` 排他锁，避免两个请求同时读-改-写丢掉一边。
2. **写要原子**：先写 ``.tmp`` 再 ``os.replace`` —— 直接覆盖时进程中途被杀会留下
   半截 JSON，下次启动整个规格表都读不出来。
3. **每次变更都必须追加历史**：``conf/spec_limits_history.jsonl`` 只追加不改写，
   每条含 before/after。改限值不重算历史 Cpk 是行业里最常见的质量事故成因。
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core import paths
from core.api_errors import ApiError, ErrorCode

try:  # POSIX 才有；没有就退化成不加锁（Windows 开发机）
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

__all__ = [
    "SPEC_PATH",
    "HISTORY_PATH",
    "MAX_HISTORY",
    "key_of",
    "load",
    "revision",
    "get",
    "spec_for",
    "list_items",
    "upsert",
    "delete",
    "history",
    "coverage",
]

SPEC_PATH = paths.CONF_DIR / "spec_limits.json"
HISTORY_PATH = paths.CONF_DIR / "spec_limits_history.jsonl"
LOCK_PATH = paths.CONF_DIR / "spec_limits.lock"

#: 历史文件读尾部多少行（只追加，文件会长）。
MAX_HISTORY = 5000

_EMPTY: dict[str, Any] = {"revision": 0, "updated_at": "", "items": {}}


def key_of(table: str, column: str) -> str:
    return f"{str(table).strip()}.{str(column).strip()}"


#: 长城侧「规范限」页面要求的附加字段及默认值。
#:
#: * ``limit_class`` —— ``engineering``（工程限，可判定合格）/ ``provisional``
#:   （试运行限，只能看漂移）/ ``none``。
#: * ``enabled`` —— 停用后限值仍在账本里，但不算覆盖率、不参与能力分析。
#: * ``source_type`` —— 限值从哪来（手工录 / 图纸 / 标准 / 派生 / 客户）。
EXTRA_DEFAULTS: dict[str, Any] = {
    "limit_class": "",
    "enabled": True,
    "source_type": "manual",
    "remark": "",
    "material_batch": "",
    "drawing_no": "",
}


def _classify(item: dict[str, Any]) -> str:
    """没显式给 ``limit_class`` 时按限值情况反推。"""
    lsl, usl = item.get("lsl"), item.get("usl")
    if lsl is not None and usl is not None:
        return "engineering"
    if lsl is not None or usl is not None:
        return "provisional"
    return "none"


def _fill(item: dict[str, Any]) -> dict[str, Any]:
    """给老账本条目补齐新字段（``spec_limits.json`` 里存量 14 条没有这些键）。"""
    out = dict(item)
    for key, default in EXTRA_DEFAULTS.items():
        out.setdefault(key, default)
    if not out.get("limit_class"):
        out["limit_class"] = _classify(out)
    out["enabled"] = bool(out.get("enabled", True))
    out["source_type"] = str(out.get("source_type") or source_type_from(out.get("source")))
    return out


def source_type_from(source: Any) -> str:
    """老的 ``source`` 字符串 → 新的分类（向后兼容）。"""
    raw = str(source or "").strip().lower()
    if raw in ("drawing", "standard", "derived", "customer"):
        return raw
    if raw.startswith("bootstrap"):
        return "derived"
    return "manual"


@contextmanager
def _locked() -> Iterator[None]:
    """对锁文件加排他锁（进程内 + 跨进程）。"""
    paths.CONF_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(LOCK_PATH, "a+", encoding="utf-8")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:  # pragma: no cover
                pass
        handle.close()


def load() -> dict[str, Any]:
    """读整份账本。文件缺失/损坏时返回空账本（不抛错 —— 空账本是一次合法状态）。"""
    try:
        raw = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return json.loads(json.dumps(_EMPTY))
    if not isinstance(raw, dict):
        return json.loads(json.dumps(_EMPTY))
    data = json.loads(json.dumps(_EMPTY))
    data.update(
        {
            "revision": int(raw.get("revision") or 0),
            "updated_at": raw.get("updated_at") or "",
            "items": raw.get("items") if isinstance(raw.get("items"), dict) else {},
        }
    )
    return data


def revision() -> int:
    return int(load().get("revision") or 0)


def _write(data: dict[str, Any]) -> None:
    paths.CONF_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SPEC_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, SPEC_PATH)


def _append_history(record: dict[str, Any]) -> None:
    paths.CONF_DIR.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False)
    with open(HISTORY_PATH, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def get(table: str, column: str) -> dict[str, Any] | None:
    item = load()["items"].get(key_of(table, column))
    return _fill(item) if item else None


def spec_for(table: str, column: str) -> dict[str, Any] | None:
    """能力分析用：只取限值，取不到就是 ``None``（调用方据此给 ``spec_missing``）。"""
    item = get(table, column)
    if not item:
        return None
    if not item.get("enabled", True):
        return None
    if item.get("lsl") is None and item.get("usl") is None:
        return None
    return item


def list_items(*, table: str = "", keyword: str = "", enabled_only: bool = False) -> dict[str, Any]:
    """列规格（可按表 / 关键词过滤）。"""
    data = load()
    items = [_fill(item) for item in data["items"].values()]
    if enabled_only:
        items = [item for item in items if item.get("enabled", True)]
    if table:
        items = [item for item in items if str(item.get("table", "")).lower() == table.lower()]
    if keyword:
        needle = keyword.lower()
        items = [
            item
            for item in items
            if needle in str(item.get("table", "")).lower()
            or needle in str(item.get("column", "")).lower()
            or needle in str(item.get("note", "")).lower()
        ]
    items.sort(key=lambda item: (str(item.get("table", "")), str(item.get("column", ""))))
    return {
        "items": items,
        "total": len(items),
        "revision": data.get("revision", 0),
        "updated_at": data.get("updated_at", ""),
        "path": str(SPEC_PATH),
    }


def _validate(lsl: float | None, usl: float | None, target: float | None) -> None:
    if lsl is None and usl is None:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            "至少要给 lsl 或 usl 之一",
            hint="双侧规格给两个；单侧规格（如只用上限）另一个留空",
        )
    if lsl is not None and usl is not None and float(lsl) >= float(usl):
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"lsl({lsl}) 必须小于 usl({usl})",
            hint="上下限写反了？",
        )
    if target is not None:
        if lsl is not None and float(target) < float(lsl):
            raise ApiError(ErrorCode.BAD_PARAM, f"target({target}) 低于 lsl({lsl})")
        if usl is not None and float(target) > float(usl):
            raise ApiError(ErrorCode.BAD_PARAM, f"target({target}) 高于 usl({usl})")


def upsert(
    table: str,
    column: str,
    *,
    lsl: float | None = None,
    usl: float | None = None,
    target: float | None = None,
    unit: str = "",
    note: str = "",
    source: str = "manual",
    limit_class: str = "",
    enabled: bool | None = None,
    source_type: str = "",
    remark: str = "",
    material_batch: str = "",
    drawing_no: str = "",
) -> dict[str, Any]:
    """新增/修改一条规格。返回 ``{item, revision, action, before}``。

    新增字段全部**可选且有默认值** —— 老的 14 条记录、老调用方（
    ``tools/seed_spec_limits.py`` / ``/api/v1/quality/specifications``）不改也能跑。
    """
    table = str(table or "").strip()
    column = str(column or "").strip()
    if not table or not column:
        raise ApiError(ErrorCode.BAD_PARAM, "table 和 column 都不能为空")
    _validate(lsl, usl, target)
    if limit_class and limit_class not in ("engineering", "provisional", "none"):
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"limit_class 只能是 engineering / provisional / none，收到 {limit_class}",
        )

    key = key_of(table, column)
    with _locked():
        data = load()
        before = data["items"].get(key)
        previous = _fill(before) if before else {}
        rev = int(data.get("revision") or 0) + 1
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        item = {
            "table": table,
            "column": column,
            "lsl": None if lsl is None else float(lsl),
            "usl": None if usl is None else float(usl),
            "target": None if target is None else float(target),
            "unit": unit or previous.get("unit", ""),
            "note": note or previous.get("note", ""),
            "source": source,
            "revision": rev,
            "updated_at": now,
            "limit_class": limit_class or previous.get("limit_class", ""),
            "enabled": previous.get("enabled", True) if enabled is None else bool(enabled),
            "source_type": source_type or previous.get("source_type", "") or source_type_from(source),
            "remark": remark or previous.get("remark", ""),
            "material_batch": material_batch or previous.get("material_batch", ""),
            "drawing_no": drawing_no or previous.get("drawing_no", ""),
        }
        item = _fill(item)
        data["items"][key] = item
        data["revision"] = rev
        data["updated_at"] = now
        _write(data)
        _append_history(
            {
                "ts": now,
                "action": "update" if before else "create",
                "key": key,
                "table": table,
                "column": column,
                "revision": rev,
                "source": source,
                "before": before,
                "after": item,
            }
        )
    return {"item": item, "revision": rev, "action": "update" if before else "create", "before": before}


def delete(table: str, column: str) -> dict[str, Any]:
    """删一条规格（同时留痕 —— 删限值同样是「改判据」）。"""
    key = key_of(table, column)
    with _locked():
        data = load()
        before = data["items"].pop(key, None)
        if before is None:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                f"没有这条规格：{key}",
                hint="GET /api/v1/quality/specifications 可列出全部规格",
            )
        rev = int(data.get("revision") or 0) + 1
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        data["revision"] = rev
        data["updated_at"] = now
        _write(data)
        _append_history(
            {
                "ts": now,
                "action": "delete",
                "key": key,
                "table": before.get("table", table),
                "column": before.get("column", column),
                "revision": rev,
                "source": "manual",
                "before": before,
                "after": None,
            }
        )
    return {"deleted": before, "revision": rev}


def history(*, table: str = "", column: str = "", limit: int = 100) -> dict[str, Any]:
    """变更历史（新→旧）。只读尾部，账本再长也不全量解析。"""
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as handle:
            lines = handle.readlines()[-MAX_HISTORY:]
    except OSError:
        lines = []
    records: list[dict[str, Any]] = []
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if table and str(record.get("table", "")).lower() != table.lower():
            continue
        if column and str(record.get("column", "")).lower() != column.lower():
            continue
        records.append(record)
        if len(records) >= limit:
            break
    return {
        "items": records,
        "total": len(records),
        "limit": limit,
        "path": str(HISTORY_PATH),
        "revision": revision(),
    }


def coverage(*, table: str = "") -> dict[str, Any]:
    """覆盖率：每个表的**数值列**里，有多少列已经有规格限。

    没有规格限的数值列 = 能力分析算不出来的列，这是质量看板最常见的空洞。
    """
    from services import catalog_service  # 延迟导入：避免 routes → services 循环

    data = load()
    items = data["items"]
    rows: list[dict[str, Any]] = []
    # ``list_tables()`` 返回的是 list[dict]，``table_detail()`` 的 ``numeric_columns``
    # 是**列名字符串列表**（不是列对象）—— 别照直觉写。
    for brief in catalog_service.list_tables():
        name = brief["table"]
        if table and name.lower() != table.lower():
            continue
        try:
            detail = catalog_service.table_detail(name, with_audit=False)
        except ApiError:
            continue
        numeric = [str(col) for col in detail.get("numeric_columns", [])]
        if not numeric:
            continue
        def _active(col: str) -> bool:
            item = items.get(key_of(name, col)) or {}
            if not item.get("enabled", True):
                return False
            return item.get("lsl") is not None or item.get("usl") is not None

        covered = [col for col in numeric if _active(col)]
        missing = [col for col in numeric if not _active(col)]
        rows.append(
            {
                "table": name,
                "comment": brief.get("comment", ""),
                "numeric_columns": len(numeric),
                "covered": len(covered),
                "ratio": round(len(covered) / len(numeric), 4) if numeric else 0.0,
                "missing_columns": missing[:50],
            }
        )
    rows.sort(key=lambda row: (row["ratio"], -row["numeric_columns"]))
    total_numeric = sum(row["numeric_columns"] for row in rows)
    total_covered = sum(row["covered"] for row in rows)
    return {
        "tables": rows,
        "table_count": len(rows),
        "numeric_columns": total_numeric,
        "covered": total_covered,
        "ratio": round(total_covered / total_numeric, 4) if total_numeric else 0.0,
        "spec_items": len(items),
        "revision": data.get("revision", 0),
    }
