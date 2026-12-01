"""PDA 扫码解析（KIO-03）：把扫描内容解析成业务对象与可执行动作。

优先识别带校验位的二维码（``WO:``/``EMP:``），否则退化为按单号/编码
在前缀约定的实体中查找：工单号 → 员工工号 → 批次号 → 产品编码。
"""

from __future__ import annotations

from typing import Any

from app.core.errors import AppError, ErrorCode
from app.core.security import parse_qr_payload
from app.repositories.master_repo import EmployeeRepo, ProductRepo
from app.repositories.production_repo import WorkOrderRepo
from app.repositories.stock_repo import BatchRepo
from app.services.base import BaseService

_KIND_LABELS = {
    "WORK_ORDER": "生产工单",
    "EMPLOYEE": "员工",
    "BATCH": "批次",
    "PRODUCT": "产品",
}


class ScanService(BaseService):
    def __init__(self, session) -> None:
        super().__init__(session)
        self.wos = WorkOrderRepo(session)
        self.employees = EmployeeRepo(session)
        self.batches = BatchRepo(session)
        self.products = ProductRepo(session)

    async def resolve(self, content: str) -> dict[str, Any]:
        raw = (content or "").strip()
        if not raw:
            raise AppError(ErrorCode.MISSING_PARAM, "扫描内容不能为空",
                           detail={"field": "content"})

        if ":" in raw:
            try:
                kind, _tenant, code = parse_qr_payload(raw)
            except AppError:
                raise
            if kind == "WO":
                wo = await self.wos.by_no(code)
                if wo is None:
                    raise AppError(ErrorCode.NOT_FOUND, "工单不存在",
                                   detail={"code": code})
                return await self._work_order(wo)
            if kind == "EMP":
                emp = await self.employees.by_no(code)
                if emp is None:
                    raise AppError(ErrorCode.NOT_FOUND, "员工不存在",
                                   detail={"code": code})
                return self._employee(emp)
            raise AppError(ErrorCode.VALIDATION, "无法识别的二维码类型",
                           detail={"content": raw})

        # 明文：按实体优先级查找
        wo = await self.wos.by_no(raw)
        if wo is not None:
            return await self._work_order(wo)
        emp = await self.employees.by_no(raw)
        if emp is not None:
            return self._employee(emp)
        batch = await self.batches.by_no(raw)
        if batch is not None:
            return {
                "type": "BATCH",
                "id": batch.id,
                "code": batch.batch_no,
                "label": _KIND_LABELS["BATCH"],
                "productId": batch.product_id,
                "qty": float(batch.qty or 0),
                "actions": ["追溯", "查看库存"],
            }
        product = await self.products.by_code(raw)
        if product is not None:
            return {
                "type": "PRODUCT",
                "id": product.id,
                "code": product.code,
                "label": _KIND_LABELS["PRODUCT"],
                "name": product.name,
                "spec": product.spec,
                "unitName": product.unit_name,
                "actions": ["查看", "打印标签"],
            }
        raise AppError(ErrorCode.NOT_FOUND, "未找到对应业务对象，请确认扫描内容",
                       detail={"content": raw})

    @staticmethod
    def _employee(emp) -> dict[str, Any]:
        return {
            "type": "EMPLOYEE",
            "id": emp.id,
            "code": emp.employee_no,
            "label": _KIND_LABELS["EMPLOYEE"],
            "name": emp.name,
            "actions": ["报工", "查看"],
            "extra": {"position": emp.position, "payType": emp.pay_type},
        }

    async def _work_order(self, wo) -> dict[str, Any]:
        # 未结案状态（PLANNED/DISPATCHED/RUNNING/PAUSED）才有「报工」入口
        actions = ["查看"]
        if wo.status in ("PLANNED", "DISPATCHED", "RUNNING", "PAUSED"):
            actions = ["报工", "查看", "打印标签"]
        product = None
        if wo.product_id:
            product = await self.products.get_by_id(wo.product_id)
        return {
            "type": "WORK_ORDER",
            "id": wo.id,
            "code": wo.wo_no,
            "label": _KIND_LABELS["WORK_ORDER"],
            "name": wo.wo_no,
            "woStatus": wo.status,
            "productId": wo.product_id,
            # 扫码卡片直接展示物料，避免操作工再手敲一遍编码
            "productName": product.name if product else None,
            "spec": product.spec if product else None,
            "unitName": product.unit_name if product else None,
            "planQty": float(wo.plan_qty or 0),
            "actions": actions,
            "extra": {"routeId": wo.route_id},
        }


__all__ = ["ScanService"]
