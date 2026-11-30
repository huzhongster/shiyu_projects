# -*- coding: utf-8 -*-
"""质量能力计算 —— Cpk/Ppk、I-MR 控制图、规格限解析。

## 口径必须与技能一致

``skills/fmg-mes-spc-cpk`` 里的 Cpk 用 ``meslib.cpk()`` 算（组内标准差 =
``statistics.stdev``，Pp/Ppk 用 ``pstdev``）。本模块**直接调同一个函数**，不重写
公式 —— 两套实现算出两个数是最难查的 bug，``tests/test_quality_stats_contract.py``
就是钉这一点的。

## 软失败要说清楚

算不出来不是错误，是**结论**。以下情况统一 HTTP 200 + ``status``：

* ``spec_missing`` —— 没有规格限（先去 ``/quality/specifications`` 配）
* ``insufficient_samples`` —— n < 2 无法算标准差（< 30 会额外给 ``warning``）
* ``constant_column`` —— 标准差为 0（整列同值，Cp/Cpk 无定义）
* ``not_analyzable`` —— 列里没有可用数值（全是空/文本）
* ``insufficient_history`` —— 趋势图还没有快照

只有「表不存在 / 列不存在 / SQL 被拒 / 连不上库」才走错误码。
"""
from __future__ import annotations

import math
import re
import statistics
import time
from typing import Any

from core.api_errors import ApiError, ErrorCode
from services import data_service, quality_store, spec_store

__all__ = [
    "MIN_SAMPLES",
    "TIME_RE",
    "capability",
    "spc",
    "trend",
    "dashboard",
    "overview",
]

#: SKILL.md 的口径：样本 < 30 时结论只能标注「推断」，不能作为放行依据。
MIN_SAMPLES = 30

#: 只接受这两种日期形态，避免把任意字符串拼进 SQL。
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")

#: I-MR 图 n=2 时的 d2 常数（移动极差 / sigma 的无偏换算）。
_D2 = 1.128

GRADES: tuple[tuple[float, str, str], ...] = (
    (1.67, "优秀", "维持现有控制，纳入日常监控"),
    (1.33, "合格", "保持；月度复核即可"),
    (1.0, "临界", "提工艺改进，改进前该参数不纳入放行判据"),
    (-math.inf, "不足", "阻断：先定位特殊原因，再谈能力"),
)


def _grade(cpk: float | None) -> tuple[str, str]:
    if cpk is None:
        return "未知", "没有足够的限值信息"
    for threshold, label, advice in GRADES:
        if cpk >= threshold:
            return label, advice
    return "不足", "阻断：先定位特殊原因，再谈能力"


def _meslib() -> Any:
    data_service.ensure_shared_path()
    import skillkit  # noqa: WPS433 - 延迟导入，避免无谓的启动开销

    return skillkit.meslib()


def _num(value: Any) -> float | None:
    """把驱动返回值转成 float（容忍 Decimal / 千分位 / 空串）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _dictionary(table: str, *, action: str) -> None:
    """把 dbkit 的 ``SystemExit``（字典里没有这张表）转成 40003。"""
    raise ApiError(
        ErrorCode.UNKNOWN_TABLE,
        f"未知表：{table}",
        hint="GET /api/v1/catalog/tables 可列出全部表",
        detail=action,
    )


def _safe(call: Any, table: str, *args: Any, **kwargs: Any) -> Any:
    try:
        return call(*args, **kwargs)
    except SystemExit as exc:
        _dictionary(table, action=str(exc))


def _check_time(label: str, value: str) -> str:
    value = (value or "").strip()
    if value and not TIME_RE.match(value):
        raise ApiError(
            ErrorCode.BAD_TIME_RANGE,
            f"{label} 格式不对：{value}",
            hint="用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS",
        )
    return value


def _compile(
    table: str,
    columns: list[str],
    *,
    where: str = "",
    start_time: str = "",
    end_time: str = "",
    order_by: str = "",
    top: int = 5000,
) -> str:
    """校验表/列/时间后拼一条只读 SELECT（列名错 → 40004）。"""
    kit = data_service.kernel()
    available = _safe(kit.column_names, table, table)
    unknown = [name for name in columns if name not in available]
    if unknown:
        raise ApiError(
            ErrorCode.UNKNOWN_COLUMN,
            f"{table} 没有列：{', '.join(unknown)}",
            hint=f"相近的列：{', '.join(n for n in available if unknown[0].lower()[:3] in n.lower())[:200]}",
            detail={"table": table, "unknown": unknown},
        )

    start = _check_time("start_time", start_time)
    end = _check_time("end_time", end_time)
    conditions: list[str] = []
    if start or end:
        time_columns = _safe(kit.time_columns, table, table)
        if not time_columns:
            raise ApiError(
                ErrorCode.BAD_PARAM,
                f"{table} 没有时间列，不能按时间过滤",
                hint=f"该表的列：{', '.join(available[:20])}",
            )
        time_col = time_columns[0]
        if start:
            conditions.append(f"[{time_col}] >= '{start}'")
        if end:
            conditions.append(f"[{time_col}] < '{end}'")
    if where:
        conditions.append(f"({where.strip()})")

    try:
        return kit.build_select(
            table,
            columns_=columns,
            where=" AND ".join(conditions),
            order_by=order_by,
            top=top,
        )
    except SystemExit as exc:
        raise ApiError(ErrorCode.BAD_PARAM, f"查询条件不被接受：{exc}", detail=str(exc)) from None


def _fetch(
    table: str,
    columns: list[str],
    *,
    where: str = "",
    start_time: str = "",
    end_time: str = "",
    order_by: str = "",
    max_rows: int = 5000,
) -> dict[str, Any]:
    sql = _compile(
        table, columns, where=where, start_time=start_time, end_time=end_time,
        order_by=order_by, top=max_rows,
    )
    # ``data_service.query`` 已经把 sql / title / warnings 放进结果里，不用再补
    return data_service.query(sql, max_rows=max_rows, title=f"quality:{table}")


def _resolve_spec(
    table: str, column: str, lsl: float | None, usl: float | None, target: float | None
) -> dict[str, Any]:
    """显式传的限值优先；没传就查账本；再没有就是 ``spec_missing``。"""
    stored = spec_store.spec_for(table, column) or {}
    resolved = {
        "lsl": lsl if lsl is not None else stored.get("lsl"),
        "usl": usl if usl is not None else stored.get("usl"),
        "target": target if target is not None else stored.get("target"),
        "source": "request" if (lsl is not None or usl is not None) else ("ledger" if stored else "none"),
        "revision": stored.get("revision"),
        "unit": stored.get("unit", ""),
        "note": stored.get("note", ""),
    }
    if resolved["lsl"] is None and resolved["usl"] is None:
        resolved["status"] = "spec_missing"
    elif resolved["lsl"] is not None and resolved["usl"] is not None and resolved["lsl"] >= resolved["usl"]:
        raise ApiError(
            ErrorCode.BAD_PARAM,
            f"lsl({resolved['lsl']}) 必须小于 usl({resolved['usl']})",
            hint="上下限写反了？",
        )
    return resolved


def _capability(values: list[float], spec: dict[str, Any]) -> dict[str, Any]:
    """算一组数的能力指标。双侧走 ``meslib.cpk``（与技能同源），单侧自己算。"""
    n = len(values)
    result: dict[str, Any] = {
        "n": n,
        "mean": statistics.fmean(values) if values else None,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "status": "ok",
        "warnings": [],
    }
    if n < 2:
        result["status"] = "insufficient_samples"
        result["warnings"].append(f"样本量 {n} < 2，标准差无定义")
        return result

    stdev = statistics.stdev(values)
    result["stdev"] = stdev
    result["pstdev"] = statistics.pstdev(values)
    if stdev == 0:
        result["status"] = "constant_column"
        result["warnings"].append("整列同值（标准差为 0），Cp/Cpk 无定义")
        return result
    if n < MIN_SAMPLES:
        result["warnings"].append(f"样本量 {n} < {MIN_SAMPLES}，结论只能标注「推断」，不可作为放行依据")

    lsl, usl = spec.get("lsl"), spec.get("usl")
    if lsl is None and usl is None:
        result["status"] = "spec_missing"
        return result

    mu = result["mean"]
    if lsl is not None and usl is not None:
        raw = _meslib().cpk(values, lsl=lsl, usl=usl, target=spec.get("target"))
        for key in ("cp", "cpk", "pp", "ppk", "ooc", "ooc_ppm", "ca"):
            if key in raw:
                result[key] = raw[key]
    else:
        # 单侧规格：只有一边限值，Cp/Pp 无定义，只给 Cpk/Ppk 的单侧表达
        side = usl if usl is not None else lsl
        sign = 1.0 if usl is not None else -1.0
        result["cpk"] = sign * (side - mu) / (3 * stdev)
        result["ppk"] = sign * (side - mu) / (3 * statistics.pstdev(values))
        result["ooc"] = sum(1 for v in values if (v > usl if usl is not None else v < lsl))
        result["ooc_ppm"] = result["ooc"] / n * 1e6
        result["sided"] = "upper" if usl is not None else "lower"

    grade, advice = _grade(result.get("cpk"))
    result["grade"] = grade
    result["advice"] = advice
    if result.get("cpk") is not None and result.get("ppk") is not None:
        gap = result["cpk"] - result["ppk"]
        result["cpk_ppk_gap"] = gap
        if gap > 0.3:
            result["warnings"].append("Cpk - Ppk > 0.3：过程存在特殊原因波动（换批/换人/换设备），不要只看偏移")
    return result


def capability(
    *,
    table: str,
    column: str,
    lsl: float | None = None,
    usl: float | None = None,
    target: float | None = None,
    group_by: str = "",
    where: str = "",
    start_time: str = "",
    end_time: str = "",
    max_rows: int = 5000,
    persist: bool = True,
) -> dict[str, Any]:
    """过程能力分析。``group_by`` 给逗号分隔的列名，逐组各算一份。"""
    groups = [item.strip() for item in (group_by or "").split(",") if item.strip()]
    columns = [column, *[g for g in groups if g != column]]
    payload = _fetch(
        table, columns, where=where, start_time=start_time, end_time=end_time, max_rows=max_rows
    )
    spec = _resolve_spec(table, column, lsl, usl, target)

    rows = payload["rows"]
    values = [v for v in (_num(row.get(column)) for row in rows) if v is not None]
    if not values:
        return {
            "table": table,
            "column": column,
            "status": "not_analyzable",
            "message": f"{table}.{column} 里没有可用数值",
            "spec": spec,
            "sql": payload["sql"],
            "row_count": payload["row_count"],
        }

    overall = _capability(values, spec)
    buckets: list[dict[str, Any]] = []
    if groups:
        keyed: dict[tuple, list[float]] = {}
        for row in rows:
            value = _num(row.get(column))
            if value is None:
                continue
            key = tuple(str(row.get(name)) for name in groups)
            keyed.setdefault(key, []).append(value)
        for key, group_values in sorted(keyed.items(), key=lambda item: -len(item[1])):
            group_spec = dict(spec)
            entry = _capability(group_values, group_spec)
            entry["key"] = " / ".join(key)
            entry["group"] = {name: key[i] for i, name in enumerate(groups)}
            buckets.append(entry)
        if len({len(v) for v in keyed.values()}) > 1:
            overall["warnings"].append("各组样本量不一致，合并 Cpk 仅供参考")

    if persist:
        quality_store.save(
            {
                "table_name": table,
                "column_name": column,
                "group_key": group_by or "",
                "n": overall["n"],
                "mean": overall.get("mean"),
                "stdev": overall.get("stdev"),
                "minimum": overall.get("min"),
                "maximum": overall.get("max"),
                "lsl": spec.get("lsl"),
                "usl": spec.get("usl"),
                "target": spec.get("target"),
                "cp": overall.get("cp"),
                "cpk": overall.get("cpk"),
                "pp": overall.get("pp"),
                "ppk": overall.get("ppk"),
                "ooc": overall.get("ooc"),
                "ooc_ppm": overall.get("ooc_ppm"),
                "window_start": _check_time("start_time", start_time),
                "window_end": _check_time("end_time", end_time),
                "status": overall["status"],
                "note": f"spec_revision={spec.get('revision')}; source={spec.get('source')}",
            }
        )

    return {
        "table": table,
        "column": column,
        "status": overall["status"],
        "spec": spec,
        "overall": overall,
        "groups": buckets,
        "group_by": group_by,
        "row_count": payload["row_count"],
        "truncated": payload["truncated"],
        "driver": payload["driver"],
        "sql": payload["sql"],
        "message": "ok"
        if overall["status"] == "ok"
        else {
            "spec_missing": "没有规格限，先去 POST /api/v1/quality/specifications 配置",
            "constant_column": "整列同值，Cp/Cpk 无定义",
            "insufficient_samples": "样本不足，无法计算",
            "not_analyzable": "列里没有可用数值",
        }.get(overall["status"], overall["status"]),
    }


def spc(
    *,
    table: str,
    column: str,
    where: str = "",
    start_time: str = "",
    end_time: str = "",
    max_rows: int = 2000,
) -> dict[str, Any]:
    """I-MR 控制图（单值 + 移动极差），含两类判异。"""
    kit = data_service.kernel()
    time_columns = _safe(kit.time_columns, table, table)
    order_by = f"[{time_columns[0]}]" if time_columns else ""
    columns = [column] + ([time_columns[0]] if time_columns and time_columns[0] != column else [])
    payload = _fetch(
        table, columns, where=where, start_time=start_time, end_time=end_time,
        order_by=order_by, max_rows=max_rows,
    )
    time_col = time_columns[0] if time_columns else ""
    series = [
        {"index": index, "value": value, "ts": str(row.get(time_col, "")) if time_col else ""}
        for index, row in enumerate(payload["rows"])
        for value in [_num(row.get(column))]
        if value is not None
    ]
    values = [point["value"] for point in series]
    if len(values) < 2:
        return {
            "table": table,
            "column": column,
            "status": "insufficient_samples",
            "message": f"可用数值 {len(values)} 个，控制图至少需要 2 个",
            "points": series,
            "sql": payload["sql"],
        }

    center = statistics.fmean(values)
    moving = [abs(values[i] - values[i - 1]) for i in range(1, len(values))]
    mr_bar = statistics.fmean(moving)
    sigma = mr_bar / _D2 if mr_bar else 0.0
    ucl = center + 3 * sigma
    lcl = center - 3 * sigma

    for index, point in enumerate(series):
        point["mr"] = abs(values[index] - values[index - 1]) if index else None

    violations: list[dict[str, Any]] = []
    for index, point in enumerate(series):
        if sigma and (point["value"] > ucl or point["value"] < lcl):
            violations.append(
                {
                    "rule": "rule1_beyond_3sigma",
                    "index": index,
                    "value": point["value"],
                    "ts": point["ts"],
                    "note": f"超出控制限（{lcl:.4f} ~ {ucl:.4f}）",
                }
            )
    run = 1
    for index in range(1, len(values)):
        same_side = (values[index] - center) * (values[index - 1] - center) > 0
        run = run + 1 if same_side else 1
        if run == 7:
            violations.append(
                {
                    "rule": "rule2_seven_same_side",
                    "index": index,
                    "value": values[index],
                    "ts": series[index]["ts"],
                    "note": "连续 7 点在中心线同一侧 —— 过程存在系统性偏移",
                }
            )

    return {
        "table": table,
        "column": column,
        "chart": "I-MR",
        "status": "constant_column" if sigma == 0 else "ok",
        "message": "移动极差为 0，控制限无意义（整批同值或只有一个批次）" if sigma == 0 else "ok",
        "n": len(values),
        "center": center,
        "sigma": sigma,
        "mr_bar": mr_bar,
        "ucl": ucl,
        "lcl": lcl,
        "points": series,
        "violations": violations,
        "violation_count": len(violations),
        "row_count": payload["row_count"],
        "truncated": payload["truncated"],
        "sql": payload["sql"],
    }


def trend(*, table: str, column: str, limit: int = 100) -> dict[str, Any]:
    """历史能力趋势（读快照，不重算）。"""
    rows = quality_store.series(table=table, column=column, limit=limit)
    current = spec_store.spec_for(table, column) or {}
    stale = 0
    points = []
    for row in rows:
        same_spec = (
            _same(row.get("lsl"), current.get("lsl"))
            and _same(row.get("usl"), current.get("usl"))
        )
        stale += 0 if same_spec else 1
        points.append(
            {
                "id": row["id"],
                "ts": row["ts"],
                "n": row["n"],
                "cpk": row["cpk"],
                "ppk": row["ppk"],
                "mean": row["mean"],
                "stdev": row["stdev"],
                "lsl": row["lsl"],
                "usl": row["usl"],
                "status": row["status"],
                "spec_changed": not same_spec,
            }
        )
    return {
        "table": table,
        "column": column,
        "status": "ok" if points else "insufficient_history",
        "message": "ok" if points else "还没有快照；先 POST /api/v1/quality/capability 算一次",
        "points": points,
        "count": len(points),
        "stale_points": stale,
        "current_spec": current,
        "note": "spec_changed=true 的点用的是旧限值，不能与当前点直接连成一条线"
        if stale
        else "",
    }


def _same(left: Any, right: Any) -> bool:
    if left is None and right is None:
        return True
    try:
        return left is not None and right is not None and abs(float(left) - float(right)) < 1e-9
    except (TypeError, ValueError):
        return False


def dashboard(*, limit: int = 100) -> dict[str, Any]:
    """能力看板：每列最新一条快照，按 Cpk 升序（最差的在最前）。"""
    rows = quality_store.latest_by_key(limit=limit)
    items = []
    for row in rows:
        grade, advice = _grade(row.get("cpk"))
        items.append(
            {
                "table": row["table_name"],
                "column": row["column_name"],
                "ts": row["ts"],
                "n": row["n"],
                "cpk": row["cpk"],
                "ppk": row["ppk"],
                "mean": row["mean"],
                "stdev": row["stdev"],
                "lsl": row["lsl"],
                "usl": row["usl"],
                "status": row["status"],
                "grade": grade,
                "advice": advice,
            }
        )
    return {
        "items": items,
        "count": len(items),
        "weakest": [item for item in items if (item["cpk"] or 0) < 1.33][:10],
        "snapshots": quality_store.count(),
    }


def overview() -> dict[str, Any]:
    """质量总览：规格覆盖 + 能力看板 + 快照量。"""
    coverage = spec_store.coverage()
    board = dashboard(limit=50)
    ok_count = sum(1 for item in board["items"] if item["status"] == "ok")
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "spec": {
            "items": coverage["spec_items"],
            "revision": coverage["revision"],
            "numeric_columns": coverage["numeric_columns"],
            "covered": coverage["covered"],
            "ratio": coverage["ratio"],
        },
        "capability": {
            "snapshots": board["snapshots"],
            "columns_tracked": board["count"],
            "columns_ok": ok_count,
            "weakest": board["weakest"],
        },
        "uncovered_tables": [row for row in coverage["tables"] if row["covered"] == 0][:10],
    }
