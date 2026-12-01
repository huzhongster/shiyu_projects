"""多单位换算内核（F-PLT-002 / BR-PLT-020 ~ BR-PLT-025）。

设计约定（与 ``docs/15`` 对齐，落地时做了两处收敛）：

1. **产品-单位换算的唯一真相源是 ``product_unit`` 表**：``1 <unit> = rate <主单位>``。
   ``unit.rate / unit.base_unit_id`` 只在「产品没有显式配置该单位，且该单位的基准单位
   正好是本产品主单位」时作为兜底读取（``_fallback_rate``），优先级明确低于
   ``product_unit``，避免出现第二个 ``is_counted`` 式的双真相源。
2. **``qty`` 恒为主单位**（BR-PLT-020）。辅单位只落 ``input_qty / input_unit_id /
   unit_rate_snapshot``，换率变化不重算历史（BR-PLT-021）。

换算率方向：``qty_主单位 = input_qty × rate``。故「1 卷 = 500 米」记 ``rate = 500``。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models.master import ProductUnit, Unit
from app.services.base import ZERO, dec, q4

#: 计量类别（BR-PLT-023：跨类别必须拒绝）
DIMENSIONS = ("COUNT", "WEIGHT", "LENGTH", "AREA", "VOLUME", "TIME")
#: 换算类型：固定 / 浮动（浮动＝录入端按实际值填写，如「卷」按实际米数）
CONVERT_TYPES = ("FIXED", "FLOAT")
#: 产品单位模式
UNIT_MODES = ("SINGLE", "MULTI")

_ONE = Decimal("1")


@dataclass(slots=True, frozen=True)
class UnitSpec:
    """某个单位在产品上下文中的换算规格。``rate`` 为「换成主单位」的倍数。"""

    unit_id: int | None
    name: str | None
    code: str | None
    dimension: str | None
    rate: Decimal
    decimal_places: int
    is_base: bool


def _spec_from_unit(unit: Any, *, rate: Decimal, is_base: bool = False) -> UnitSpec:
    return UnitSpec(
        unit_id=getattr(unit, "id", None),
        name=getattr(unit, "name", None),
        code=getattr(unit, "code", None),
        dimension=getattr(unit, "dimension", None),
        rate=q4(rate),
        decimal_places=int(getattr(unit, "decimal_places", 0) or 0),
        is_base=is_base,
    )


class UnitConverter:
    """产品维度的单位换算器；按实例缓存，单次请求内复用。"""

    def __init__(self, session: AsyncSession, tenant_id: int) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self._units: dict[int, Unit] | None = None
        self._profiles: dict[int, dict[int, UnitSpec]] = {}

    # ------------------------------------------------------------------ 载入
    async def units(self) -> dict[int, Unit]:
        if self._units is None:
            stmt = select(Unit).where(
                Unit.tenant_id == self.tenant_id, Unit.is_deleted == 0
            )
            rows = (await self.session.execute(stmt)).scalars().all()
            self._units = {int(row.id): row for row in rows}
        return self._units

    async def profile(self, product: Any) -> dict[int, UnitSpec]:
        """产品的单位映射：``unit_id -> UnitSpec``，主单位恒 ``rate = 1``。"""
        product_id = int(getattr(product, "id", 0) or 0)
        cached = self._profiles.get(product_id)
        if cached is not None:
            return cached

        units = await self.units()
        base_unit_id = getattr(product, "unit_id", None)
        mapping: dict[int, UnitSpec] = {}
        if base_unit_id:
            base_unit = units.get(int(base_unit_id))
            if base_unit is None:
                raise AppError(
                    ErrorCode.VALIDATION,
                    f"产品 {getattr(product, 'code', product_id)} 的主单位不存在",
                    detail={"productId": product_id, "unitId": base_unit_id},
                )
            mapping[int(base_unit_id)] = _spec_from_unit(base_unit, rate=_ONE, is_base=True)

        if str(getattr(product, "unit_mode", "SINGLE") or "SINGLE").upper() != "MULTI":
            self._profiles[product_id] = mapping
            return mapping

        stmt = select(ProductUnit).where(
            ProductUnit.tenant_id == self.tenant_id,
            ProductUnit.product_id == product_id,
            ProductUnit.is_deleted == 0,
            ProductUnit.status == "ACTIVE",
        )
        for row in (await self.session.execute(stmt)).scalars().all():
            unit = units.get(int(row.unit_id))
            is_base = bool(int(row.is_base or 0))
            rate = _ONE if is_base else q4(dec(row.rate, "1"))
            if unit is not None:
                mapping[int(row.unit_id)] = _spec_from_unit(
                    unit, rate=rate, is_base=is_base
                )
            else:
                mapping[int(row.unit_id)] = UnitSpec(
                    unit_id=int(row.unit_id),
                    name=row.unit_name,
                    code=row.unit_code,
                    dimension=None,
                    rate=rate,
                    decimal_places=0,
                    is_base=is_base,
                )
            if is_base and base_unit_id and int(row.unit_id) != int(base_unit_id):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "产品主单位配置冲突：product.unit_id 与 product_unit.is_base 不一致",
                    detail={
                        "productId": product_id,
                        "productUnitId": base_unit_id,
                        "isBaseUnitId": int(row.unit_id),
                    },
                )
        self._profiles[product_id] = mapping
        return mapping

    # ------------------------------------------------------------------ 解析
    async def base_spec(self, product: Any) -> UnitSpec:
        base_unit_id = getattr(product, "unit_id", None)
        units = await self.units()
        unit = units.get(int(base_unit_id)) if base_unit_id else None
        if unit is None:
            # 历史产品允许无单位：按「无换算」处理，保证 BR-PLT-025 向后兼容
            return UnitSpec(None, getattr(product, "unit_name", None), None, None, _ONE, 0, True)
        return _spec_from_unit(unit, rate=_ONE, is_base=True)

    async def _fallback_rate(self, product: Any, unit: Any) -> Decimal:
        """``product_unit`` 未配置时的兜底：``unit.base_unit_id`` 指向产品主单位才认。"""
        base_unit_id = getattr(product, "unit_id", None)
        if not base_unit_id or int(getattr(unit, "base_unit_id", 0) or 0) != int(base_unit_id):
            return _ONE
        return q4(dec(getattr(unit, "rate", 1), "1"))

    async def spec(self, product: Any, unit_id: int | None) -> UnitSpec:
        base = await self.base_spec(product)
        if not unit_id or (base.unit_id and int(unit_id) == int(base.unit_id)):
            return base
        mapping = await self.profile(product)
        found = mapping.get(int(unit_id))
        if found is not None:
            self._assert_same_dimension(base, found, product)
            return found
        units = await self.units()
        unit = units.get(int(unit_id))
        if unit is None:
            raise AppError(
                ErrorCode.VALIDATION,
                "单位不存在",
                detail={"unitId": int(unit_id)},
            )
        spec = _spec_from_unit(unit, rate=await self._fallback_rate(product, unit))
        self._assert_same_dimension(base, spec, product)
        return spec

    @staticmethod
    def _assert_same_dimension(base: UnitSpec, spec: UnitSpec, product: Any) -> None:
        if not base.dimension or not spec.dimension:
            return
        if str(base.dimension).upper() == str(spec.dimension).upper():
            return
        raise AppError(
            ErrorCode.VALIDATION,
            f"单位『{spec.name}』与产品主单位『{base.name}』计量类别不同，不能换算",
            detail={
                "productId": getattr(product, "id", None),
                "unitId": spec.unit_id,
                "unitDimension": spec.dimension,
                "baseUnitId": base.unit_id,
                "baseDimension": base.dimension,
            },
        )

    # ------------------------------------------------------------------ 换算
    async def rate(self, product: Any, unit_id: int | None) -> Decimal:
        return (await self.spec(product, unit_id)).rate

    async def to_base(
        self, product: Any, qty: Any, unit_id: int | None = None
    ) -> tuple[Decimal, UnitSpec, UnitSpec]:
        """把录入端数量换算成主单位，返回 ``(主单位数量, 录入规格, 主单位规格)``。"""
        base = await self.base_spec(product)
        spec = await self.spec(product, unit_id)
        return q4(dec(qty) * spec.rate), spec, base

    async def snapshot(
        self, product: Any, qty: Any, unit_id: int | None = None
    ) -> dict[str, Any]:
        """生成可直接铺进 ORM 的换算列字典（``qty`` 为主单位值）。"""
        base_qty, spec, base = await self.to_base(product, qty, unit_id)
        return {
            "qty": base_qty,
            "unit_id": base.unit_id,
            "unit_name": base.name,
            "input_qty": q4(qty),
            "input_unit_id": spec.unit_id,
            "input_unit_name": spec.name,
            "unit_rate_snapshot": spec.rate,
        }

    async def convert_to(
        self, product: Any, value: Any, *, from_unit_id: int | None, to_unit_id: int | None
    ) -> Decimal:
        """单位之间直接换算（``None`` 表示主单位）。用于报工计量值与计价单位不一致。"""
        if from_unit_id and to_unit_id and int(from_unit_id) == int(to_unit_id):
            return q4(value)
        source = await self.spec(product, from_unit_id)
        target = await self.spec(product, to_unit_id)
        if not source.rate:
            return q4(value)
        return q4(dec(value) * source.rate / target.rate)


# --------------------------------------------------------------------------- 校验工具
def normalize_dimension(value: Any) -> str:
    dimension = str(value or "COUNT").strip().upper()
    if dimension not in DIMENSIONS:
        raise AppError(
            ErrorCode.ENUM_INVALID,
            f"计量类别不合法：{dimension}",
            detail={"field": "dimension", "allowed": list(DIMENSIONS)},
        )
    return dimension


def normalize_convert_type(value: Any) -> str:
    convert_type = str(value or "FIXED").strip().upper()
    if convert_type not in CONVERT_TYPES:
        raise AppError(
            ErrorCode.ENUM_INVALID,
            f"换算类型不合法：{convert_type}",
            detail={"field": "convertType", "allowed": list(CONVERT_TYPES)},
        )
    return convert_type


def normalize_unit_mode(value: Any) -> str:
    mode = str(value or "SINGLE").strip().upper()
    if mode not in UNIT_MODES:
        raise AppError(
            ErrorCode.ENUM_INVALID,
            f"单位模式不合法：{mode}",
            detail={"field": "unitMode", "allowed": list(UNIT_MODES)},
        )
    return mode


def validate_product_units(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    """校验一组辅助单位配置（供主数据服务与导入器共用）。

    返回 ``{"baseCount": n, "defaultInput": unitId|None}``；不合法直接抛 AppError。
    """
    if not rows:
        raise AppError(ErrorCode.VALIDATION, "至少需要配置一个主单位")
    seen: set[int] = set()
    base_count = 0
    default_input: int | None = None
    for index, row in enumerate(rows, start=1):
        unit_id = int(row.get("unit_id") or row.get("unitId") or 0)
        if unit_id <= 0:
            raise AppError(
                ErrorCode.MISSING_PARAM, "单位必填", detail={"line": index, "field": "unitId"}
            )
        if unit_id in seen:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "同一产品的单位不能重复",
                detail={"line": index, "unitId": unit_id},
            )
        seen.add(unit_id)
        is_base = int(row.get("is_base") if "is_base" in row else row.get("isBase") or 0)
        rate = dec(row.get("rate", 1), "1")
        if is_base:
            base_count += 1
            if rate != _ONE:
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "主单位的换算率必须为 1",
                    detail={"line": index, "unitId": unit_id, "rate": str(rate)},
                )
            if default_input is None:
                default_input = unit_id
        elif rate <= 0:
            raise AppError(
                ErrorCode.QTY_RULE,
                "换算率必须大于 0",
                detail={"line": index, "unitId": unit_id, "rate": str(rate)},
            )
        if int(row.get("is_default_input") or row.get("isDefaultInput") or 0):
            default_input = unit_id
    if base_count != 1:
        raise AppError(
            ErrorCode.RULE_VIOLATION,
            f"每个产品必须有且仅有一个主单位（当前 {base_count} 个）",
            detail={"baseCount": base_count},
        )
    return {"baseCount": base_count, "defaultInput": default_input}


__all__ = [
    "DIMENSIONS",
    "CONVERT_TYPES",
    "UNIT_MODES",
    "UnitSpec",
    "UnitConverter",
    "normalize_dimension",
    "normalize_convert_type",
    "normalize_unit_mode",
    "validate_product_units",
    "ZERO",
]
