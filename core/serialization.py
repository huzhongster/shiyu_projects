# -*- coding: utf-8 -*-
"""结果集序列化 —— 把数据库原始值转成 JSON 可编码的值。

## 为什么需要单独一层

SQL Server 驱动（``pymssql`` / ``pyodbc``）返回的单元格可能是 ``decimal.Decimal``、
``datetime.datetime``、``datetime.date``、``datetime.time``、``bytes``（``varbinary`` /
``timestamp`` 列）、``uuid.UUID``。``fastapi`` 的 ``jsonable_encoder`` 能处理其中一部分，
但有三处会出问题：

1. ``decimal.Decimal`` 转成 ``float`` 会丢精度（``decimal(18,6)`` 的扭矩值不能变），
   所以走 ``str``；
2. ``bytes`` 直接进 JSON 会抛 ``TypeError``，必须先转 base64 或显式占位；
3. 一个结果集里混着 ``Decimal`` 与 ``float`` 时，前端 TypeScript 侧无法判断该不该做数值运算。

因此这里对每个值做**确定性的类型收敛**，并在返回里附带 ``column_types``，
让前端不必猜。

## 契约（前端与测试都依赖，别改形状）

```json
{
  "columns": ["DeviceId", "Torque"],
  "column_types": [{"name": "DeviceId", "type": "str", "nullable": true},
                   {"name": "Torque",   "type": "number", "nullable": false}],
  "rows": [{"DeviceId": "A01", "Torque": 12.35}],
  "row_count": 1,
  "truncated": false
}
```

``rows`` 用 **dict 列表**而不是二维数组：前端按列名取值，避免列顺序变化导致字段错位。
"""
from __future__ import annotations

import base64
import datetime as _dt
import decimal
import json
import uuid
from typing import Any, Iterable, Sequence

__all__ = [
    "DECIMAL_MARKER_KEY",
    "jsonable",
    "jsonable_row",
    "rows_to_dicts",
    "infer_column_types",
    "result_payload",
]

#: 超长 ``decimal`` 转 float 会丢精度，所以整列走字符串时用这个标记提示前端。
DECIMAL_MARKER_KEY = "decimal_as_str"

#: ``decimal`` 转 ``float`` 的精度阈值：超过有效位数就保留字符串。
_SAFE_DECIMAL_DIGITS = 15

#: 单次响应里 ``bytes`` 的总预算，超过就只给占位符，避免把响应撑爆。
_BYTES_BUDGET = 64 * 1024


def jsonable(value: Any, *, bytes_budget: int = _BYTES_BUDGET) -> Any:
    """把单个数据库值转成 JSON 可编码的值。

    * ``decimal.Decimal`` → ``float``（有效位数 ≤15）或 ``str``（超出，保精度）
    * ``datetime``/``date``/``time`` → ISO-8601 字符串
    * ``timedelta`` → 秒数（浮点）
    * ``bytes``/``bytearray``/``memoryview`` → base64 字符串（超出预算则给占位符）
    * ``uuid.UUID`` → 字符串
    * 其余原样返回
    """
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, decimal.Decimal):
        if value.is_nan() or value.is_infinite():
            return str(value)
        is_integral = value == value.to_integral_value()
        # 整数型 decimal 直接给 int，前端不用再判断 12.0 还是 12
        if is_integral:
            try:
                return int(value)
            except (ValueError, OverflowError):  # pragma: no cover - 极端值
                return str(value)
        digits = len(value.as_tuple().digits)
        if digits > _SAFE_DECIMAL_DIGITS:
            return str(value)
        return float(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, _dt.timedelta):
        return value.total_seconds()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if len(raw) > bytes_budget:
            return f"<bytes len={len(raw)} omitted>"
        return base64.b64encode(raw).decode("ascii")
    if isinstance(value, (list, tuple)):
        return [jsonable(item, bytes_budget=bytes_budget) for item in value]
    if isinstance(value, dict):
        return {str(k): jsonable(v, bytes_budget=bytes_budget) for k, v in value.items()}
    # 兜底：转字符串而不是抛异常，一个怪值不能毁掉整个结果集
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return str(value)
    return value


def jsonable_row(headers: Sequence[str], row: Sequence[Any]) -> dict[str, Any]:
    """一行 tuple → ``{列名: 值}``；缺列的位置补 ``None`` 而不是丢键。"""
    out: dict[str, Any] = {}
    for index, name in enumerate(headers):
        out[str(name)] = jsonable(row[index] if index < len(row) else None)
    return out


def rows_to_dicts(headers: Sequence[str], rows: Iterable[Sequence[Any]],
                  *, bytes_budget: int = _BYTES_BUDGET) -> list[dict[str, Any]]:
    """整个结果集 → dict 列表。逐行扣减 bytes 预算，避免一次性爆响应。"""
    remaining = bytes_budget
    out: list[dict[str, Any]] = []
    for row in rows:
        record: dict[str, Any] = {}
        for index, name in enumerate(headers):
            value = row[index] if index < len(row) else None
            if isinstance(value, (bytes, bytearray, memoryview)) and remaining > 0:
                size = len(bytes(value))
                remaining -= size
                record[str(name)] = jsonable(value, bytes_budget=max(0, remaining) or size)
            else:
                record[str(name)] = jsonable(value)
        out.append(record)
    return out


def _type_of(value: Any) -> str:
    """把已序列化的值归类成前端可直接用的类型名。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "str"


def infer_column_types(headers: Sequence[str],
                       rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """逐列推断类型与可空性（按已序列化的行）。

    判定规则：跳过 ``None`` 汇总非空值的类型集合；
    集合只有一个成员就用它，混合 ``number``+``str`` 统一降级为 ``str``（保守），
    全部为 ``None`` 时给 ``null`` 并标 ``all_null=True`` ——
    「整列没值」与「整列是 0」必须能区分，否则前端会把空列画成一条贴底的线。
    """
    out: list[dict[str, Any]] = []
    for name in headers:
        seen: set[str] = set()
        nullable = False
        for row in rows:
            value = row.get(str(name))
            if value is None:
                nullable = True
                continue
            seen.add(_type_of(value))
        if not seen:
            kind = "null"
        elif len(seen) == 1:
            kind = next(iter(seen))
        elif seen <= {"number", "bool"}:
            kind = "number"
        else:
            kind = "str"
        out.append(
            {
                "name": str(name),
                "type": kind,
                "nullable": nullable,
                "all_null": not seen,
            }
        )
    return out


def result_payload(
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    truncated: bool = False,
    latency_ms: int = 0,
    driver: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """拼装标准结果集响应体。

    这是 ``/data/query``、``/data/bundle``、``/data/sample``、``/quality/*`` 的
    共同返回形状 —— 只在这里定义一次，避免各路由写出不同的字段名。
    """
    dicts = rows_to_dicts(headers, rows)
    payload: dict[str, Any] = {
        "columns": [str(h) for h in headers],
        "column_types": infer_column_types(headers, dicts),
        "rows": dicts,
        "row_count": len(dicts),
        "truncated": bool(truncated),
        "latency_ms": int(latency_ms),
        "driver": driver,
    }
    payload.update(extra)
    return payload
