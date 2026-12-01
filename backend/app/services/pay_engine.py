"""计薪引擎：表达式求值、阶梯计价、不良/返工扣减、多人分配。

设计约束（``docs/05``、``docs/00`` §七）：
- 表达式使用 AST 白名单求值，禁止 ``eval``；
- 金额一律 ``Decimal`` 且 ``ROUND_HALF_UP`` 保留 2 位；
- 分配采用「最大余额法」，保证分项之和等于总额。
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping, Sequence

from app.core.errors import AppError, ErrorCode

TWO = Decimal("0.01")
FOUR = Decimal("0.0001")

#: 表达式允许出现的变量
VARIABLES = frozenset(
    {
        "good_qty",
        "defect_qty",
        "report_qty",
        "metric_value",
        "unit_price",
        "duration_min",
        "point_qty",
        "tier_price",
        "tier_qty",
        "fixed_amount",
        "hourly_rate",
        "hourly_rate_amount",
        "process_minutes",
    }
)

FUNCTIONS: dict[str, Any] = {
    "min": min,
    "max": max,
    "round": lambda value, digits=0: round(value, int(digits)),
    "abs": abs,
    "ceil": math.ceil,
    "floor": math.floor,
    # BR-PLT-001：白名单固定 8 个，IF/ZEROIF 用安全别名实现（if 是 Python 关键字）
    "if_": lambda condition, when_true, when_false: when_true if condition else when_false,
    "zeroif": lambda value, condition: 0 if condition else value,
}

#: 公式中可写出的大小写不敏感名称 → 实际注册名（BR-PLT-001）
FUNCTION_ALIASES: dict[str, str] = {
    "min": "min",
    "max": "max",
    "round": "round",
    "abs": "abs",
    "ceil": "ceil",
    "floor": "floor",
    "if": "if_",
    "if_": "if_",
    "zeroif": "zeroif",
}

_FUNC_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def normalize_functions(expression: str) -> str:
    """把公式里的白名单函数名归一化为可解析的标识符（``IF(`` → ``if_(``）。"""

    def _repl(match: re.Match[str]) -> str:
        name = match.group(1)
        return f"{FUNCTION_ALIASES.get(name.lower(), name)}("

    return _FUNC_CALL.sub(_repl, expression)


_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
    ast.Call,
    ast.IfExp,
    ast.Compare,
    ast.Gt,
    ast.GtE,
    ast.Lt,
    ast.LtE,
    ast.Eq,
    ast.NotEq,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.Tuple,
)


def money(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(TWO, rounding=ROUND_HALF_UP)


def qty(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(FOUR, rounding=ROUND_HALF_UP)


def _check_ast(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise AppError(ErrorCode.EXPRESSION_INVALID, f"表达式包含不允许的语法：{type(node).__name__}")
        if isinstance(node, ast.Name) and node.id not in VARIABLES and node.id not in FUNCTIONS:
            raise AppError(ErrorCode.EXPRESSION_INVALID, f"表达式包含未知变量：{node.id}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                name = getattr(node.func, "id", type(node.func).__name__)
                position = int(getattr(node, "col_offset", 0)) + 1
                raise AppError(
                    ErrorCode.EXPRESSION_INVALID,
                    f"不支持函数 {name}（第 {position} 字符）",
                    detail={"function": name, "position": position},
                )


def evaluate(expression: str, variables: Mapping[str, Any]) -> Decimal:
    """安全求值计薪表达式。"""
    if not expression or not expression.strip():
        return Decimal("0")
    expression = normalize_functions(expression)
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise AppError(ErrorCode.EXPRESSION_INVALID, f"表达式语法错误：{exc.msg}") from exc
    _check_ast(tree)
    scope = {name: float(variables.get(name, 0) or 0) for name in VARIABLES}
    try:
        result = eval(  # noqa: S307 - 已通过 AST 白名单校验
            compile(tree, "<pay-expression>", "eval"),
            {"__builtins__": {}},
            {**scope, **FUNCTIONS},
        )
    except ZeroDivisionError as exc:
        raise AppError(ErrorCode.EXPRESSION_INVALID, "表达式出现除零") from exc
    except TypeError as exc:
        raise AppError(ErrorCode.EXPRESSION_INVALID, f"表达式类型错误：{exc}") from exc
    if isinstance(result, bool):
        result = int(result)
    if not isinstance(result, (int, float)):
        raise AppError(ErrorCode.EXPRESSION_INVALID, "表达式结果必须为数值")
    if not math.isfinite(float(result)):
        raise AppError(ErrorCode.EXPRESSION_INVALID, "表达式结果非有限数值")
    return money(result)


def resolve_tier(tiers: Sequence[Any], value: Decimal) -> Any | None:
    """按累计量选择阶梯；``min_qty <= value < max_qty``，最高阶不限上限。"""
    ordered = sorted(tiers, key=lambda row: Decimal(str(row.min_qty or 0)))
    chosen = None
    for tier in ordered:
        lower = Decimal(str(tier.min_qty or 0))
        upper = tier.max_qty
        if value >= lower and (upper is None or value < Decimal(str(upper))):
            chosen = tier
    return chosen


def cumulative_tier_amount(tiers: Sequence[Any], value: Decimal) -> Decimal:
    """阶梯累计法（AC-PLT-001）：按分段区间累加，最后一段上限为空视为无穷。

    ``1000 件内 0.35、超出 0.32``，1200 件 → ``1000×0.35 + 200×0.32 = 414.00``。
    """
    total = Decimal("0")
    if value is None or value <= 0:
        return total
    ordered = sorted(tiers, key=lambda row: Decimal(str(row.min_qty or 0)))
    for index, tier in enumerate(ordered):
        lower = Decimal(str(tier.min_qty or 0))
        upper = tier.max_qty
        upper_value = Decimal(str(upper)) if upper is not None else None
        # 「≤1000 0.35 / >1000 0.32」这类配置只给 min_qty，上一段的上限由
        # 下一段的 min_qty 隐式决定
        if index + 1 < len(ordered):
            next_lower = Decimal(str(ordered[index + 1].min_qty or 0))
            upper_value = (
                next_lower if upper_value is None else min(upper_value, next_lower)
            )
        if value <= lower:
            continue
        top = value if upper_value is None else min(value, upper_value)
        span = top - lower
        if span > 0:
            total += span * Decimal(str(tier.price or 0))
    return total


@dataclass(slots=True)
class PayInput:
    good_qty: Decimal = Decimal("0")
    defect_qty: Decimal = Decimal("0")
    report_qty: Decimal = Decimal("0")
    duration_min: Decimal = Decimal("0")
    point_qty: Decimal = Decimal("0")
    metric_value: Decimal = Decimal("0")
    unit_price: Decimal = Decimal("0")
    hourly_rate: Decimal = Decimal("0")
    standard_minutes: Decimal = Decimal("0")
    template: str = "PIECE"
    expression: str | None = None
    tiers: Sequence[Any] = field(default_factory=tuple)
    defect_pricing: str = "ZERO"
    rework_pricing: str = "ZERO"
    is_rework: bool = False
    round_mode: str = "ROUND_HALF_UP"
    #: 计量维度（F-PLT-001）：空串表示沿用旧的三模板行为（向后兼容）
    metric: str = ""
    metric_unit_id: int | None = None
    #: 阶梯累计口径（无/日/月/单/批）与计价方式（FLAT 命中段 / PROGRESSIVE 分段累加）
    tier_scope: str = "NONE"
    tier_mode: str = "FLAT"
    #: 本单之前在同一累计口径内已产生的计量值，用于阶梯/累计判断
    tier_offset: Decimal = Decimal("0")


@dataclass(slots=True)
class PayResult:
    amount: Decimal
    metric_value: Decimal
    unit_price: Decimal
    tier_min_qty: Decimal | None = None
    breakdown: dict[str, Any] = field(default_factory=dict)


def _base_metric(payload: PayInput) -> Decimal:
    mode = (payload.metric or "").strip().upper()
    if mode:
        if mode in ("QTY", "GOOD_QTY"):
            return payload.metric_value or payload.good_qty
        if mode == "TIME":
            return payload.metric_value or payload.duration_min
        if mode == "POINT":
            return payload.metric_value or payload.point_qty
        # BR-PLT-007：计重/计米等维度必须采集计量值，缺省不静默退化为数量
        return payload.metric_value
    if payload.template == "TIME":
        return payload.duration_min
    if payload.template == "POINT":
        return payload.point_qty
    if payload.metric_value:
        return payload.metric_value
    return payload.good_qty


def calculate(payload: PayInput) -> PayResult:
    """计算单条报工的计薪金额。"""
    metric = _base_metric(payload)
    offset = Decimal(str(payload.tier_offset or 0))
    tier_mode = (payload.tier_mode or "FLAT").strip().upper()
    progressive = tier_mode == "PROGRESSIVE" and bool(payload.tiers)
    unit_price = payload.unit_price or Decimal("0")
    tier = resolve_tier(payload.tiers, metric + offset)
    tier_price = None
    if tier is not None:
        tier_price = Decimal(str(tier.price or 0))
        if not progressive:
            unit_price = tier_price
    variables = {
        "good_qty": payload.good_qty,
        "defect_qty": payload.defect_qty,
        "report_qty": payload.report_qty,
        "metric_value": metric,
        "unit_price": unit_price,
        "duration_min": payload.duration_min,
        "point_qty": payload.point_qty,
        "tier_price": tier_price or Decimal("0"),
        "tier_qty": metric + offset,
        "fixed_amount": Decimal("0"),
        "hourly_rate": payload.hourly_rate,
        "hourly_rate_amount": Decimal(payload.hourly_rate) * Decimal(payload.duration_min) / Decimal(60),
        "process_minutes": payload.standard_minutes,
    }
    if payload.expression:
        amount = evaluate(payload.expression, variables)
    elif progressive:
        # 分段累加：本单金额 = 累计到 (offset+qty) 的钱 - 累计到 offset 的钱
        amount = money(
            cumulative_tier_amount(payload.tiers, metric + offset)
            - cumulative_tier_amount(payload.tiers, offset)
        )
        if tier_price is not None:
            unit_price = tier_price
    elif payload.template == "TIME" and payload.hourly_rate:
        amount = money(variables["hourly_rate_amount"])
    else:
        amount = money(metric * unit_price)

    defect_amount = Decimal("0")
    if payload.defect_qty and payload.defect_pricing != "ZERO":
        ratio = Decimal("0.5") if payload.defect_pricing == "HALF" else Decimal("1")
        defect_amount = money(payload.defect_qty * unit_price * ratio)
        amount = money(amount + defect_amount) if payload.defect_pricing != "DEDUCT" else money(
            amount - defect_amount
        )

    if payload.is_rework and payload.rework_pricing == "ZERO":
        amount = money(0)

    return PayResult(
        amount=amount,
        metric_value=qty(metric),
        unit_price=Decimal(str(unit_price)).quantize(FOUR, rounding=ROUND_HALF_UP),
        tier_min_qty=Decimal(str(tier.min_qty)) if tier is not None else None,
        breakdown={
            "template": payload.template,
            "expression": payload.expression,
            "metric": float(metric),
            "metricMode": payload.metric,
            "metricUnitId": payload.metric_unit_id,
            "unitPrice": float(unit_price or 0),
            "defectAmount": float(defect_amount),
            "defectPricing": payload.defect_pricing,
            "reworkPricing": payload.rework_pricing,
            "tierScope": payload.tier_scope,
            "tierMode": tier_mode,
            "tierOffset": float(offset),
            "tierMinQty": float(tier.min_qty) if tier is not None else None,
            "tierPrice": float(tier_price) if tier_price is not None else None,
        },
    )


def split_amount(total: Decimal, ratios: Sequence[Any]) -> list[Decimal]:
    """按比例分配金额，最大余额法保证合计等于总额。"""
    weights = [Decimal(str(ratio or 0)) for ratio in ratios]
    total_weight = sum(weights, Decimal("0"))
    if not weights or total_weight <= 0:
        return [money(0) for _ in weights]
    total = money(total)
    allocated = [money(total * weight / total_weight) for weight in weights]
    diff = money(total - sum(allocated, Decimal("0")))
    if diff != 0:
        index = max(range(len(allocated)), key=lambda i: weights[i])
        allocated[index] = money(allocated[index] + diff)
    return allocated


def apply_clamp(amount: Decimal, min_amount: Any, max_amount: Any) -> Decimal:
    value = money(amount)
    if min_amount is not None and value < Decimal(str(min_amount)):
        value = money(min_amount)
    if max_amount is not None and value > Decimal(str(max_amount)):
        value = money(max_amount)
    return value


__all__ = [
    "PayInput",
    "PayResult",
    "calculate",
    "evaluate",
    "normalize_functions",
    "resolve_tier",
    "cumulative_tier_amount",
    "split_amount",
    "apply_clamp",
    "money",
    "qty",
    "VARIABLES",
    "FUNCTIONS",
    "FUNCTION_ALIASES",
]
