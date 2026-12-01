"""质检卡点（QM-010 / QM-011）：来料、完工、出货、首件四个环节的放行闸门。

设计原则
--------
* **默认不拦截**：``settings.qc_gate_enabled`` 为 ``False`` 时本模块所有校验
  直接放行（返回 ``required=False``），保证升级前已存在的历史单据与自动化
  脚本不被阻断；
* **可覆盖**：调用方可以带 ``overrideReason`` 强制放行，是否必填原因由
  ``settings.qc_gate_override_reason_required`` 控制，覆盖信息记入返回值，
  由调用方写入审计日志；
* **可查询**：``check`` 只做判定不抛异常，供前端「能否放行」提示使用；
  ``require`` 在未通过时抛 ``RULE_VIOLATION``，供业务服务内部作为闸门。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Mapping

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.quality import ConcessionOrder, Inspection

#: 卡点环节
GATE_SCOPES = {
    "IQC": "来料检验",
    "FQC": "完工检验",
    "OQC": "出货检验",
    "FIRST": "首件检验",
}
#: 视为「已放行」的检验结论
RELEASED_RESULTS = ("PASS", "CONCESSION")


def gate_enabled() -> bool:
    return bool(settings.qc_gate_enabled)


def _as_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


async def _latest_inspection(
    session: AsyncSession,
    *,
    scope: str,
    tenant_id: int,
    product_id: int | None = None,
    batch_no: str | None = None,
    wo_id: int | None = None,
    receipt_id: int | None = None,
    shipment_id: int | None = None,
) -> Inspection | None:
    stmt = select(Inspection).where(
        Inspection.tenant_id == tenant_id,
        Inspection.is_deleted == 0,
        Inspection.status == "ARCHIVED",
        Inspection.gate_scope == scope,
    )
    if product_id:
        stmt = stmt.where(Inspection.product_id == product_id)
    if batch_no:
        stmt = stmt.where(Inspection.batch_no == batch_no)
    if wo_id:
        stmt = stmt.where(Inspection.wo_id == wo_id)
    if receipt_id:
        stmt = stmt.where(Inspection.receipt_id == receipt_id)
    if shipment_id:
        stmt = stmt.where(Inspection.shipment_id == shipment_id)
    stmt = stmt.order_by(Inspection.id.desc()).limit(1)
    return (await session.execute(stmt)).scalars().first()


async def _approved_concession(
    session: AsyncSession,
    *,
    tenant_id: int,
    inspection_id: int | None = None,
    batch_no: str | None = None,
    wo_id: int | None = None,
) -> ConcessionOrder | None:
    stmt = select(ConcessionOrder).where(
        ConcessionOrder.tenant_id == tenant_id,
        ConcessionOrder.is_deleted == 0,
        ConcessionOrder.status.in_(("APPROVED", "CLOSED")),
        # DM-4 让步接收是「限期放行」：有效期已过的让步单不再具备放行效力。
        # ``valid_until`` 为空表示长期有效（历史数据与内部件常见）。
        or_(
            ConcessionOrder.valid_until.is_(None),
            ConcessionOrder.valid_until >= dt.datetime.now(),
        ),
    )
    if inspection_id:
        stmt = stmt.where(ConcessionOrder.inspection_id == inspection_id)
    elif batch_no:
        stmt = stmt.where(ConcessionOrder.batch_no == batch_no)
    elif wo_id:
        stmt = stmt.where(ConcessionOrder.wo_id == wo_id)
    else:
        return None
    stmt = stmt.order_by(ConcessionOrder.id.desc()).limit(1)
    return (await session.execute(stmt)).scalars().first()


async def check(
    session: AsyncSession,
    *,
    scope: str,
    tenant_id: int,
    product_id: Any = None,
    batch_no: str | None = None,
    wo_id: Any = None,
    receipt_id: Any = None,
    shipment_id: Any = None,
    override_reason: str | None = None,
) -> dict:
    """判定某环节是否可放行（不抛异常）。"""
    scope = (scope or "").upper()
    if scope not in GATE_SCOPES:
        raise AppError(ErrorCode.ENUM_INVALID, f"未知的卡点环节：{scope}", detail={"field": "scope"})
    if not gate_enabled():
        return {
            "scope": scope,
            "scopeLabel": GATE_SCOPES[scope],
            "required": False,
            "passed": True,
            "reason": "质检卡点未启用",
            "overridden": False,
        }

    inspection = await _latest_inspection(
        session,
        scope=scope,
        tenant_id=tenant_id,
        product_id=_as_int(product_id),
        batch_no=batch_no or None,
        wo_id=_as_int(wo_id),
        receipt_id=_as_int(receipt_id),
        shipment_id=_as_int(shipment_id),
    )
    result = {
        "scope": scope,
        "scopeLabel": GATE_SCOPES[scope],
        "required": True,
        "passed": False,
        "reason": "",
        "inspectionId": None,
        "insNo": None,
        "inspectionResult": None,
        "concessionId": None,
        "overridden": False,
        "overrideReason": None,
    }

    concession_expired = False
    if inspection is not None:
        result.update(
            inspectionId=inspection.id,
            insNo=inspection.ins_no,
            inspectionResult=inspection.result,
        )
        if inspection.result in RELEASED_RESULTS:
            # PASS 直接放行；CONCESSION 的放行效力挂在让步单上，
            # 让步单过期/撤销后这条「已放行」结论就不该再被认（D-1）。
            concession = (
                await _approved_concession(
                    session,
                    tenant_id=tenant_id,
                    inspection_id=inspection.id,
                    batch_no=batch_no or None,
                    wo_id=_as_int(wo_id),
                )
                if inspection.result == "CONCESSION"
                else None
            )
            if inspection.result == "PASS" or concession is not None:
                result.update(passed=True, reason="检验已放行")
                if concession is not None:
                    result["concessionId"] = concession.id
                return result
            concession_expired = True

    concession = await _approved_concession(
        session,
        tenant_id=tenant_id,
        inspection_id=inspection.id if inspection is not None else None,
        batch_no=batch_no or None,
        wo_id=_as_int(wo_id),
    )
    if concession is not None:
        result.update(
            passed=True,
            reason="已办让步接收",
            concessionId=concession.id,
        )
        return result

    reason = (override_reason or "").strip()
    if reason:
        if settings.qc_gate_override_reason_required and len(reason) < 2:
            raise AppError(
                ErrorCode.VALIDATION,
                "强制放行必须填写原因",
                detail={"field": "overrideReason"},
            )
        result.update(passed=True, reason=f"强制放行：{reason}", overridden=True, overrideReason=reason)
        return result

    if inspection is None:
        result["reason"] = f"{GATE_SCOPES[scope]}未登记或未归档，禁止放行"
    elif concession_expired:
        result["reason"] = f"让步接收单已失效（原检验 {inspection.ins_no}），禁止放行"
    else:
        result["reason"] = f"最近一次检验 {inspection.ins_no} 结论为不合格，禁止放行"
    return result


async def require_gate(
    session: AsyncSession,
    *,
    scope: str,
    tenant_id: int,
    **kwargs: Any,
) -> dict:
    """闸门版：未通过时抛 ``RULE_VIOLATION``。"""
    verdict = await check(session, scope=scope, tenant_id=tenant_id, **kwargs)
    if not verdict.get("passed"):
        raise AppError(
            ErrorCode.RULE_VIOLATION,
            verdict.get("reason") or "未通过质检卡点",
            detail={
                "scope": verdict.get("scope"),
                "scopeLabel": verdict.get("scopeLabel"),
                "inspectionId": verdict.get("inspectionId"),
                "insNo": verdict.get("insNo"),
                "inspectionResult": verdict.get("inspectionResult"),
                "gateEnabled": True,
            },
        )
    return verdict


def override_from(payload: Mapping[str, Any] | None) -> str | None:
    """从业务单据 payload 里读取强制放行原因。"""
    if not payload:
        return None
    for key in ("qcOverrideReason", "gateOverrideReason", "overrideReason"):
        value = payload.get(key)
        if value not in (None, ""):
            return str(value)
    return None


__all__ = [
    "GATE_SCOPES",
    "RELEASED_RESULTS",
    "check",
    "gate_enabled",
    "override_from",
    "require_gate",
]
