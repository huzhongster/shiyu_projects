"""服务层基类与通用工具。"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import RequestContext, get_ctx
from app.core.errors import AppError, ErrorCode

ZERO = Decimal("0")


def dec(value: Any, default: str = "0") -> Decimal:
    """安全转 Decimal（金额/数量统一走 Decimal）。"""
    if value is None or value == "":
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION, f"数值格式不正确：{value}") from exc


def q2(value: Any) -> Decimal:
    """金额保留 2 位，一律 ROUND_HALF_UP（对齐 ``docs/00`` §七）。"""
    return dec(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def q4(value: Any) -> Decimal:
    """数量保留 4 位，ROUND_HALF_UP。"""
    return dec(value).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def q6(value: Any) -> Decimal:
    """成本单价等需要 6 位小数的场景，ROUND_HALF_UP。"""
    return dec(value).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def num(value: Any) -> float:
    return float(dec(value))


def get(payload: Mapping[str, Any] | None, key: str, default: Any = None) -> Any:
    if not payload:
        return default
    if key in payload:
        return payload[key]
    # 允许前端传下划线命名
    snake = "".join("_" + ch.lower() if ch.isupper() else ch for ch in key)
    return payload.get(snake, default)


def required(payload: Mapping[str, Any], key: str, label: str) -> Any:
    value = get(payload, key)
    if value is None or value == "":
        raise AppError(
            ErrorCode.VALIDATION,
            f"{label}不能为空",
            detail={"field": key},
            errors=[{"field": key, "message": f"{label}不能为空"}],
        )
    return value


def as_int(value: Any, label: str = "参数") -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION, f"{label}必须为整数") from exc


def as_id_list(value: Any) -> list[int]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [int(item) for item in value if item not in (None, "")]
    if isinstance(value, str):
        return [int(part) for part in value.split(",") if part.strip()]
    return [int(value)]


def parse_date(value: Any, label: str = "日期") -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not value:
        raise AppError(ErrorCode.VALIDATION, f"{label}不能为空", detail={"field": "date"})
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION, f"{label}格式应为 YYYY-MM-DD") from exc


def parse_datetime(value: Any, label: str = "时间") -> dt.datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, dt.datetime):
        return value
    text = str(value).replace("Z", "").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text[: len(fmt) + 4], fmt)
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise AppError(ErrorCode.VALIDATION, f"{label}格式不正确") from exc


def month_of(value: Any) -> str:
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m")
    text = str(value or "").strip()
    if len(text) >= 7 and text[4] == "-":
        return text[:7]
    raise AppError(ErrorCode.VALIDATION, "月份格式应为 YYYY-MM", detail={"field": "periodMonth"})


class BaseService:
    """服务基类：持有会话与上下文，禁止在服务内手工 commit。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @property
    def ctx(self) -> RequestContext:
        return get_ctx()

    @property
    def tenant_id(self) -> int:
        return self.ctx.tenant_id or 1

    @property
    def user_id(self) -> int | None:
        return self.ctx.user_id

    @property
    def employee_id(self) -> int | None:
        return self.ctx.employee_id

    def data_scope(self) -> dict[str, list[int]] | None:
        """按角色数据范围生成过滤条件；全量可见返回 ``None``。"""
        ctx = self.ctx
        if ctx.is_admin:
            return None
        scope = ctx.data_scope or {}
        if not isinstance(scope, dict):
            return None
        stype = str(scope.get("type") or "ALL").upper()
        if stype == "ALL":
            return None
        if stype == "SELF":
            return {"userIds": [ctx.user_id]} if ctx.user_id else None
        if stype == "CUSTOM":
            dept_ids = [int(x) for x in (scope.get("deptIds") or [])]
            user_ids = [int(x) for x in (scope.get("userIds") or [])]
            result: dict[str, list[int]] = {}
            if dept_ids:
                result["deptIds"] = dept_ids
            if user_ids:
                result["userIds"] = user_ids
            return result or None
        # DEPT / DEPT_AND_CHILDREN
        dept_ids = [int(x) for x in (scope.get("deptIds") or [])]
        if not dept_ids and ctx.dept_id:
            dept_ids = [ctx.dept_id]
        return {"deptIds": dept_ids} if dept_ids else None

    # ------------------------------------------------------------------ 自定义字段
    async def write_custom_fields(
        self,
        entity: str,
        biz_id: int | None,
        payload: Mapping[str, Any],
        *,
        enforce_required: bool = False,
    ) -> None:
        """把 ``payload.customFields`` 写进 EAV 并刷新 ``cf_ext`` 投影。

        手工实现创建/更新逻辑的服务（库存单、销售单、采购单、用户……）不是
        ``CrudService`` 的子类，容易漏掉这一步，于是接口返回 200 而自定义字段被
        静默丢弃。统一走这里，语义与 ``CrudService`` 保持一致：

        - 键缺省（``None``）→ 本次没提交，不触碰已有值；
        - ``{}`` → 显式清空；
        - ``enforce_required=True`` 用于新建：必填字段缺值直接 40001。
        """
        values = payload.get("customFields", payload.get("custom_fields"))
        if values is None or biz_id is None:
            return
        from app.services.custom_field_service import CustomFieldService

        await CustomFieldService(self.session).write(
            entity, int(biz_id), values, enforce_required=enforce_required
        )

    async def read_custom_fields(self, entity: str, biz_id: int) -> dict[str, Any]:
        """读取某行的自定义字段值（键为 ``field_key``），供详情接口回填。"""
        from app.services.custom_field_service import CustomFieldService

        return dict(await CustomFieldService(self.session).read(entity, int(biz_id)))

    async def clear_custom_fields(self, entity: str, biz_id: int | None) -> None:
        """清空某行的自定义字段值。

        手写删除逻辑的服务容易漏这一步，软删业务行后 EAV 值还在，
        按自定义字段做的统计/报表就会把已删除的单据算进来。
        """
        if biz_id is None:
            return
        from app.services.custom_field_service import CustomFieldService

        await CustomFieldService(self.session).clear(entity, int(biz_id))


__all__ = [
    "BaseService",
    "dec",
    "q2",
    "q4",
    "num",
    "get",
    "required",
    "as_int",
    "as_id_list",
    "parse_date",
    "parse_datetime",
    "month_of",
    "ZERO",
]
