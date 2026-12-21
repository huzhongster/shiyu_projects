# -*- coding: utf-8 -*-
"""services.iqc —— 来料检验（``/iqc/list`` 的 ``data``）。

## 数据源

``mes_iqc_inspection`` 60 行（8 月 11 日 – 11 月 10 日，4 个批次 × 5 个检验项 × 3 家供应商）。

## 11 个字段（``check_iqc`` 断言）

``no / material / batch / supplier / item / std / lo / hi / val / result / date``

## ``lo`` / ``hi`` 允许为 ``null``

``lower_limit`` / ``upper_limit`` 是 **VARCHAR**：数值型检验项存 ``'0.10'``，
而「螺纹通止规」「外观」这类**属性检验项**在库里就是 **NULL**（60 条里有 20 条）。
早期 mock 用字面量 ``"\\N"`` 占位，前端 `Number("\\N")` 得到 ``NaN`` 后画出一条
横贯全图的区间线；这里统一输出 ``null``，前端显示「—」并按"无区间"渲染。

## ``std`` / ``val`` 保持字符串

属性项取值是 ``通 / 止``，数值项是 ``'0.12'``。不做 ``float()`` 强转，
否则 ``通`` 会变成 ``NaN``。真要比较时用 ``as_float()`` 安全转换。

## ``supplier_code`` 怎么来

``mes_iqc_inspection`` **没有** ``supplier_code`` 列，只有 ``supplier_name``。
路由上的 ``supplier_code`` 过滤参数经 ``mes_supplier`` 换成名称后再匹配。
"""
from __future__ import annotations

from typing import Any

from core.cache import ttl_cache
from routes.api_v1.envelope import as_float, fmt_time, nn, normalize_page, now, round_or_none
from skills._shared import jac_db

__all__ = ["listing", "stats", "detail", "RESULTS"]

RESULTS = ("合格", "不合格", "让步接收", "待检")

#: 判定结果 → 统计桶。``合格``/``不合格`` 才算「已判定」，另两个不进合格率分母。
_BUCKET = {"合格": "ok", "不合格": "ng", "让步接收": "concession", "待检": "pending"}


def _bucket_of(result: str) -> str:
    """把判定结果映射到统计桶。

    未识别的结果一律归入 ``pending``（不计入合格率分母）—— 保守方向：
    宁可让合格率\"少算一个合格\"，也不要让一个没弄懂的状态被当成合格。
    """
    return _BUCKET.get(str(result or "").strip(), "pending")


def _text(value: Any) -> str:
    cleaned = nn(value)
    return "" if cleaned is None else str(cleaned).strip()


def _num(value: Any) -> float | None:
    """``VARCHAR`` 数值列 → ``float``；``NULL`` / 空串 / 非数值 → ``None``。"""
    text = _text(value)
    if not text:
        return None
    try:
        return round_or_none(as_float(text), 4)
    except Exception:  # pragma: no cover
        return None


def _row(raw: dict[str, Any]) -> dict[str, Any]:
    lo = _num(raw.get("lower_limit"))
    hi = _num(raw.get("upper_limit"))
    return {
        "no": _text(raw.get("inspect_no")),
        "material": _text(raw.get("material_no")),
        "batch": _text(raw.get("batch_no")),
        "supplier": _text(raw.get("supplier_name")),
        "item": _text(raw.get("inspect_item")),
        "std": _text(raw.get("standard_val")) or None,
        "lo": lo,
        "hi": hi,
        "val": _text(raw.get("actual_val")) or None,
        "result": _text(raw.get("judge_result")),
        "date": fmt_time(raw.get("inspect_date"))[:10] or None,
        "rangeCheck": (lo is None and hi is None) or (lo is not None and hi is not None and lo <= hi),
    }


@ttl_cache(120, name="services.iqc.rows")
def _rows() -> list[dict[str, Any]]:
    raw = jac_db.query(
        "SELECT inspect_no, material_no, batch_no, supplier_name, inspect_item, "
        "       standard_val, lower_limit, upper_limit, actual_val, judge_result, inspect_date "
        "FROM mes_iqc_inspection ORDER BY inspect_date DESC, inspect_no",
        limit=1000,
    )
    return [_row(r) for r in raw]


@ttl_cache(300, name="services.iqc.supplier_names")
def _supplier_names() -> dict[str, str]:
    """``供应商编码 → 名称``（IQC 表里只有名称）。"""
    try:
        rows = jac_db.query(
            "SELECT supplier_code, supplier_name FROM mes_supplier", limit=100
        )
    except Exception:  # pragma: no cover
        return {}
    return {
        _text(r.get("supplier_code")): _text(r.get("supplier_name"))
        for r in rows
        if _text(r.get("supplier_code"))
    }


def listing(
    *,
    supplier_code: str | None = None,
    supplier_name: str | None = None,
    material_no: str | None = None,
    batch_no: str | None = None,
    judge_result: str | None = None,
    inspect_item: str | None = None,
    start: str | None = None,
    end: str | None = None,
    days: int = 0,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """检验单列表（``GET /api/v1/iqc/list``），返回 ``(当页 items, total)``。"""
    page_no, size = normalize_page(page, page_size)
    code = _text(supplier_code)
    name = _text(supplier_name)
    if code and not name:
        # 表里只有名称列 —— 用 mes_supplier 把编码翻成名称
        name = _supplier_names().get(code, "")
    want_material = _text(material_no)
    want_batch = _text(batch_no)
    want_result = _text(judge_result)
    want_item = _text(inspect_item)
    lo = _text(start)[:10]
    hi = _text(end)[:10]
    if not lo and not hi and int(days or 0) > 0:
        from datetime import date, timedelta

        today = date.fromisoformat(fmt_time(now())[:10])
        lo = (today - timedelta(days=int(days) - 1)).isoformat()
        hi = today.isoformat()

    def keep(x: dict[str, Any]) -> bool:
        if name and x["supplier"] != name:
            return False
        if want_material and x["material"] != want_material:
            return False
        if want_batch and x["batch"] != want_batch:
            return False
        if want_result and x["result"] != want_result:
            return False
        if want_item and want_item not in x["item"]:
            return False
        day = x["date"] or ""
        if lo and day < lo:
            return False
        if hi and day > hi:
            return False
        return True

    items = [x for x in _rows() if keep(x)]
    total = len(items)
    begin = (page_no - 1) * size
    return items[begin : begin + size], total


def stats(
    *,
    days: int = 0,
    start: str | None = None,
    end: str | None = None,
    group_by: str = "supplier",
) -> dict[str, Any]:
    """IQC 统计（``GET /api/v1/iqc/stats``）。

    Args:
        days: 未给 ``start`` 时的回溯天数，``0`` = 全部。
        start: 检验起始日（含）。
        end: 检验结束日（含）。
        group_by: ``supplier`` / ``item`` / ``material`` / ``month``，决定
            ``groups`` 那一栏按哪个维度切。
    """
    items = _rows()
    if start:
        items = [x for x in items if (x["date"] or "") >= start[:10]]
    elif int(days or 0) > 0:
        from datetime import date, timedelta

        floor = (date.fromisoformat(fmt_time(now())[:10]) - timedelta(days=int(days) - 1)).isoformat()
        items = [x for x in items if (x["date"] or "") >= floor]
    if end:
        items = [x for x in items if (x["date"] or "") <= end[:10]]
    # 先按 RESULTS 铺 0，再把实际出现的值（包括未登记的）补进去 ——
    # 否则一个没见过的判定结果会从 ``byResult`` 里直接消失，页面上看不出异常。
    by_result: dict[str, int] = {r: 0 for r in RESULTS}
    buckets = {"ok": 0, "ng": 0, "concession": 0, "pending": 0}
    for x in items:
        key = str(x["result"] or "")
        by_result[key] = by_result.get(key, 0) + 1
        buckets[_bucket_of(key)] += 1

    def _slot() -> dict[str, Any]:
        """一个统计桶。``decided`` = 已有结论（合格 + 不合格）的批次。"""
        return {"total": 0, "ok": 0, "ng": 0, "concession": 0, "pending": 0, "decided": 0}

    def _finish(slot: dict[str, Any]) -> dict[str, Any]:
        # 合格率分母只用**已判定**批次。
        # 旧实现算 ``passRate = (total - ng)/total``，把「待检」和「让步接收」都
        # 当成合格算进去了：一批还没检验的料，在看板上等于"质量很好"。
        # 后果比数字偏大更糟 —— 供应商排名会被"送检但从不判定"的花活刷高，
        # 而真正需要盯的正是那些长期停在「待检」的单。
        slot["passRate"] = (
            round(100.0 * slot["ok"] / slot["decided"], 1) if slot["decided"] else 0.0
        )
        return slot

    by_supplier: dict[str, dict[str, Any]] = {}
    for x in items:
        slot = by_supplier.setdefault(
            x["supplier"], {"supplier": x["supplier"], **_slot()}
        )
        slot["total"] += 1
        slot[_bucket_of(x["result"])] += 1
        if x["result"] in ("合格", "不合格"):
            slot["decided"] += 1
    for slot in by_supplier.values():
        _finish(slot)
    fields = {"supplier": "supplier", "item": "item", "material": "material", "month": "date"}
    mode = (nn(group_by) or "supplier").strip().lower()
    if mode not in fields:
        mode = "supplier"
    key_field = fields[mode]
    groups: dict[str, dict[str, Any]] = {}
    for x in items:
        key = str(x.get(key_field) or "—")[:7] if mode == "month" else str(x.get(key_field) or "—")
        slot = groups.setdefault(key, {"key": key, **_slot()})
        slot["total"] += 1
        slot[_bucket_of(x["result"])] += 1
        if x["result"] in ("合格", "不合格"):
            slot["decided"] += 1
    for slot in groups.values():
        _finish(slot)

    ok = buckets["ok"]
    ng = buckets["ng"]
    decided = ok + ng
    return {
        "total": len(items),
        "ok": ok,
        # ``pass`` 保留旧字段名（下游/文档已引用），语义修正为"真的判合格的批次"
        "pass": ok,
        "ng": ng,
        "concession": buckets["concession"],
        "pending": buckets["pending"],
        "decided": decided,
        # 分母是 decided 而非 total —— 见 ``_finish`` 里的说明
        "passRate": round(100.0 * ok / decided, 1) if decided else 0.0,
        "passRateBasis": "decided",
        "byResult": by_result,
        "bySupplier": sorted(by_supplier.values(), key=lambda s: (-s["ng"], s["supplier"])),
        "groupBy": mode,
        "groups": sorted(groups.values(), key=lambda s: (-s["ng"], s["key"])),
        "materials": sorted({x["material"] for x in items}),
        "batches": sorted({x["batch"] for x in items}),
        "items": sorted({x["item"] for x in items}),
        "filters": {"days": int(days or 0), "start": start, "end": end},
        "generatedAt": fmt_time(now()),
    }


def detail(inspect_no: str) -> dict[str, Any]:
    """单张检验单（``GET /api/v1/iqc/{inspect_no}``）。"""
    from core.api_errors import not_found

    key = _text(inspect_no).upper()
    hit = next((x for x in _rows() if x["no"].upper() == key), None)
    if hit is None:
        raise not_found(f"检验单 {inspect_no} 不存在", hint="检验单号形如 IQC-0001")
    return {**hit, "generatedAt": fmt_time(now())}
