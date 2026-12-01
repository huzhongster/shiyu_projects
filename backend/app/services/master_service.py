"""基础资料服务：单位、产品、BOM、工序、工艺路线、仓库、往来单位、员工、计价方案。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping, Sequence

from sqlalchemy import delete, func, select, update

from app.core.errors import AppError, ErrorCode
from app.infra.db import transactional
from app.models.master import (
    BomLine,
    Customer,
    Employee,
    Location,
    PayScheme,
    PaySplit,
    PayTier,
    PriceListLine,
    Process,
    Product,
    ProductUnit,
    Route,
    RouteStep,
    Supplier,
    Unit,
    UnitChangeLog,
    Warehouse,
)
from app.models.purchase import PurchaseOrder
from app.models.quality import DefectRecord
from app.models.sales import SalesOrder
from app.models.stock import StockBalance, StockTxn
from app.models.work_order import WorkOrder, WorkOrderTask
from app.models.work_report import ReportDefect, WorkReport
from app.repositories.master_repo import (
    BomRepo,
    CustomerRepo,
    DefectItemRepo,
    DeviceRepo,
    EmployeeRepo,
    LocationRepo,
    PaySchemeRepo,
    PriceConfigRepo,
    PriceListRepo,
    ProcessRepo,
    ProductRepo,
    ProductUnitRepo,
    RouteRepo,
    SopDocRepo,
    SupplierRepo,
    UnitRepo,
    WarehouseRepo,
)
from app.schemas.serializer import serialize_list, serialize_row
from app.services.base import BaseService, dec, get, q4, required
from app.services.crud import CrudService


# ---------------------------------------------------------------------------
# 列表富化小工具（列表页只允许「一次批量查询」，禁止逐行 N+1）
# ---------------------------------------------------------------------------
async def rows_by_id(session, tenant_id: int, model: Any, ids: Sequence[Any]) -> dict[int, Any]:
    """批量取 ``id -> 行`` 映射；空 id 集合直接返回 ``{}``，不查库。"""

    keys = sorted({int(item) for item in ids if item})
    if not keys:
        return {}
    stmt = select(model).where(model.tenant_id == tenant_id, model.id.in_(keys))
    return {row.id: row for row in (await session.execute(stmt)).scalars().all()}


async def count_by(
    session,
    tenant_id: int,
    column: Any,
    keys: Sequence[Any],
    *,
    model: Any,
) -> dict[int, int]:
    """按外键分组计数（例如某 BOM 有多少行子件）。"""

    values = sorted({int(item) for item in keys if item})
    if not values:
        return {}
    stmt = (
        select(column, func.count())
        .select_from(model)
        .where(model.tenant_id == tenant_id, column.in_(values))
        .group_by(column)
    )
    soft_delete = getattr(model, "is_deleted", None)
    if soft_delete is not None:
        stmt = stmt.where(soft_delete == 0)
    return {int(key): int(cnt) for key, cnt in (await session.execute(stmt)).all()}


async def assert_unreferenced(
    session,
    tenant_id: int,
    value: Any,
    checks: Sequence[tuple[Any, Any, str]],
    *,
    message: str,
) -> None:
    """删除前的引用校验：命中任意一处引用即抛 40015（``ErrorCode.REFERENCED``）。

    ``checks`` 每项为 ``(模型, 外键列, 中文名)``；未删除的引用才计数，
    ``detail`` 里按中文名给出条数，前端可直接展示「被几处引用」。
    """

    if not value:
        return
    detail: dict[str, int] = {}
    for model, column, label in checks:
        stmt = (
            select(func.count())
            .select_from(model)
            .where(model.tenant_id == tenant_id, column == value)
        )
        soft_delete = getattr(model, "is_deleted", None)
        if soft_delete is not None:
            stmt = stmt.where(soft_delete == 0)
        count = int((await session.execute(stmt)).scalar() or 0)
        if count:
            detail[label] = count
    if detail:
        raise AppError(ErrorCode.REFERENCED, message, detail=detail)


class UnitService(CrudService):
    repo_class = UnitRepo
    entity = "计量单位"
    unique_fields = ("code",)

    @staticmethod
    def _validate(values: dict[str, Any]) -> dict[str, Any]:
        """单位枚举与数值校验（F-PLT-002）。"""
        from app.services import uom

        if values.get("dimension") is not None:
            values["dimension"] = uom.normalize_dimension(values["dimension"])
        if values.get("convert_type") is not None:
            values["convert_type"] = uom.normalize_convert_type(values["convert_type"])
        if values.get("rate") is not None and dec(values["rate"]) <= 0:
            raise AppError(
                ErrorCode.VALIDATION, "换算率必须大于 0", detail={"field": "rate"}
            )
        if values.get("decimal_places") is not None:
            places = int(values["decimal_places"])
            if places < 0 or places > 6:
                raise AppError(
                    ErrorCode.VALIDATION,
                    "小数位数必须在 0~6 之间",
                    detail={"field": "decimalPlaces"},
                )
            values["decimal_places"] = places
        return values

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._validate(self._fields(payload))
        self._require_columns(values)
        await self._check_unique(values)
        obj = self.repo.new(**values)
        await self.session.flush()
        return self._serialize(obj)

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        obj = await self.repo.require(pk, message="计量单位不存在")
        values = self._validate(self._fields(payload))
        await self._check_unique(values, exclude_id=pk)
        expected = get(payload, "version")
        if expected is not None:
            await self.repo.update_versioned(obj, values, int(expected))
        else:
            self.repo.set_fields(obj, values)
        await self.session.flush()
        return self._serialize(obj)

    async def usage(self, pk: int) -> dict:
        """单位被引用情况：删除前的守卫（F-PLT-002）。"""
        unit = await self.repo.require(pk, message="计量单位不存在")
        product_count = int(
            (
                await self.session.execute(
                    select(func.count(Product.id)).where(
                        Product.tenant_id == self.tenant_id,
                        Product.unit_id == pk,
                        Product.is_deleted == 0,
                    )
                )
            ).scalar()
            or 0
        )
        aux_count = int(
            (
                await self.session.execute(
                    select(func.count(ProductUnit.id)).where(
                        ProductUnit.tenant_id == self.tenant_id,
                        ProductUnit.unit_id == pk,
                        ProductUnit.is_deleted == 0,
                    )
                )
            ).scalar()
            or 0
        )
        return {
            "unitId": unit.id,
            "unitName": unit.name,
            "productCount": product_count,
            "auxProductCount": aux_count,
            "used": bool(product_count or aux_count),
        }

    async def guard_delete(self, pk: int) -> None:
        """单位被产品引用时不允许删除（F-PLT-002）。"""

        usage = await self.usage(pk)
        if usage["used"]:
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                f"单位「{usage['unitName']}」已被 {usage['productCount'] + usage['auxProductCount']} 处引用，不能删除",
                detail=usage,
            )


class ProductUnitService(CrudService):
    """产品-单位换算（F-PLT-002）：``1 <unit> = rate <主单位>``。"""

    repo_class = ProductUnitRepo
    entity = "产品单位"
    unique_fields = ()

    async def list_for_product(self, product_id: int) -> list[dict]:
        rows = await self.repo.for_product(product_id)
        return serialize_list(rows)

    @transactional
    async def replace_for_product(
        self, product_id: int, rows: Sequence[Mapping[str, Any]]
    ) -> list[dict]:
        from app.services import uom

        product = await ProductRepo(self.session).require(product_id, message="产品不存在")
        normalised = []
        for index, item in enumerate(rows, start=1):
            unit_id = get(item, "unitId") or get(item, "unit_id")
            if not unit_id:
                raise AppError(ErrorCode.VALIDATION, f"第 {index} 行未指定单位")
            raw_rate = get(item, "rate")
            if raw_rate is None or raw_rate == "":  # 未传才补 1；显式 0 交给校验拒绝
                raw_rate = "1"
            normalised.append(
                {
                    "unit_id": int(unit_id),
                    "rate": dec(raw_rate),
                    "is_base": 1 if (item.get("isBase") or item.get("is_base")) else 0,
                    "is_default_input": 1 if (item.get("isDefaultInput") or item.get("is_default_input")) else 0,
                    "seq": int(get(item, "seq", index) or index),
                    "status": str(get(item, "status", "ACTIVE") or "ACTIVE"),
                }
            )
        if product.unit_id and not any(row["is_base"] for row in normalised):
            # 主单位必须存在且 rate=1
            normalised.insert(
                0,
                {
                    "unit_id": int(product.unit_id),
                    "rate": Decimal("1"),
                    "is_base": 1,
                    "is_default_input": 1,
                    "seq": 1,
                    "status": "ACTIVE",
                },
            )
        uom.validate_product_units(normalised)
        if len(normalised) > 1:
            from app.services import feature_gate

            await feature_gate.require(self.session, "MULTI_UNIT")

        units = await uom.UnitConverter(self.session, self.tenant_id).units()
        for row in normalised:
            if row["unit_id"] not in units:
                raise AppError(
                    ErrorCode.VALIDATION,
                    "计量单位不存在",
                    detail={"unitId": row["unit_id"]},
                )
        base_row = next(row for row in normalised if row["is_base"])
        if product.unit_id and int(base_row["unit_id"]) != int(product.unit_id):
            raise AppError(
                ErrorCode.RULE_VIOLATION,
                "换算表主单位必须与产品主单位一致，请先修改产品主单位",
                detail={"unitId": product.unit_id, "baseUnitId": base_row["unit_id"]},
            )
        base_dimension = units[int(base_row["unit_id"])].dimension
        for row in normalised:
            dimension = units[row["unit_id"]].dimension
            if dimension and base_dimension and dimension != base_dimension:
                raise AppError(
                    ErrorCode.VALIDATION,
                    "单位类别不一致，不能互相换算",
                    detail={
                        "unitId": row["unit_id"],
                        "dimension": dimension,
                        "baseDimension": base_dimension,
                    },
                )

        existing = await self.repo.for_product(product_id)
        old_rates = {(row.unit_id): dec(row.rate) for row in existing}
        for row in existing:
            await self.repo.soft_delete(row)

        for row in normalised:
            unit = units.get(row["unit_id"])
            self.session.add(
                ProductUnit(
                    tenant_id=self.tenant_id,
                    product_id=product_id,
                    unit_id=row["unit_id"],
                    unit_name=unit.name if unit else None,
                    unit_code=unit.code if unit else None,
                    rate=row["rate"],
                    is_base=row["is_base"],
                    is_default_input=row["is_default_input"],
                    seq=row["seq"],
                    status=row["status"],
                )
            )
            previous = old_rates.get(row["unit_id"])
            if previous is not None and previous != row["rate"]:
                # BR-PLT-021：换率只影响之后的单据，历史按 unit_rate_snapshot 结算
                self.session.add(
                    UnitChangeLog(
                        tenant_id=self.tenant_id,
                        product_id=product_id,
                        unit_id=row["unit_id"],
                        old_rate=previous,
                        new_rate=row["rate"],
                        reason="产品单位换算率变更",
                        operator_id=self.user_id,
                    )
                )
        if product.unit_mode != "MULTI":
            product.unit_mode = "MULTI"
        await self.session.flush()
        return await self.list_for_product(product_id)


class ProductService(CrudService):
    repo_class = ProductRepo
    entity = "产品"
    unique_fields = ("code",)

    @staticmethod
    def _validate_unit(values: dict[str, Any]) -> dict[str, Any]:
        from app.services import uom

        if values.get("unit_mode") is not None:
            values["unit_mode"] = uom.normalize_unit_mode(values["unit_mode"])
        return values

    async def _ensure_base_unit(self, product: Product) -> None:
        """保证 product_unit 有且仅有一行主单位（rate=1），换算内核的唯一真相源。"""
        if not product.unit_id:
            return
        rows = await ProductUnitRepo(self.session).for_product(product.id)
        base = next((row for row in rows if row.is_base), None)
        if base is not None:
            if int(base.unit_id) != int(product.unit_id):
                raise AppError(
                    ErrorCode.RULE_VIOLATION,
                    "产品主单位与换算表中的主单位不一致",
                    detail={"unitId": product.unit_id, "baseUnitId": base.unit_id},
                )
            if dec(base.rate) != Decimal("1"):
                base.rate = Decimal("1")
            return
        self.session.add(
            ProductUnit(
                tenant_id=self.tenant_id,
                product_id=product.id,
                unit_id=product.unit_id,
                unit_name=getattr(product, "unit_name", None),
                rate=Decimal("1"),
                is_base=1,
                is_default_input=1,
                seq=1,
                status="ACTIVE",
            )
        )
        await self.session.flush()

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._validate_unit(self._fields(payload))
        self._require_columns(values)
        required(payload, "unitId", "计量单位")
        await self._check_unique(values)
        if values.get("unit_id"):
            unit = await UnitRepo(self.session).get_by_id(int(values["unit_id"]))
            if unit is None:
                raise AppError(ErrorCode.VALIDATION, "计量单位不存在")
            values.setdefault("unit_name", unit.name)
        obj = self.repo.new(**values)
        await self.session.flush()
        await self._ensure_base_unit(obj)
        await self._apply_custom_fields(obj, payload, enforce_required=True)
        return self._serialize(obj, custom=await self._custom_values(obj.id))

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        product = await self.repo.require(pk, message="产品不存在")
        values = self._validate_unit(self._fields(payload))
        await self._check_unique(values, exclude_id=pk)
        if values.get("unit_id") and int(values["unit_id"]) != int(product.unit_id or 0):
            unit = await UnitRepo(self.session).get_by_id(int(values["unit_id"]))
            if unit is None:
                raise AppError(ErrorCode.VALIDATION, "计量单位不存在")
            values["unit_name"] = unit.name
        expected = get(payload, "version")
        if expected is not None:
            await self.repo.update_versioned(product, values, int(expected))
        else:
            self.repo.set_fields(product, values)
        await self.session.flush()
        await self._ensure_base_unit(product)
        await self._apply_custom_fields(product, payload)
        return self._serialize(product, custom=await self._custom_values(pk))

    async def detail(self, pk: int) -> dict:
        data = await super().detail(pk)
        bom = await BomRepo(self.session).default_for(pk)
        route = await RouteRepo(self.session).default_for(pk)
        data["bomId"] = bom.id if bom else None
        data["routeId"] = route.id if route else None
        return data


class BomService(CrudService):
    repo_class = BomRepo
    entity = "BOM"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充成品编码/名称、主单位名与子件行数，避免前端二次请求。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        products = await rows_by_id(
            self.session, self.tenant_id, Product, [row.get("productId") for row in rows]
        )
        unit_ids = [row.get("unitId") for row in rows]
        unit_ids += [item.unit_id for item in products.values()]
        units = await rows_by_id(self.session, self.tenant_id, Unit, unit_ids)
        counts = await count_by(
            self.session, self.tenant_id, BomLine.bom_id, [row["id"] for row in rows],
            model=BomLine,
        )
        for row in rows:
            product = products.get(row.get("productId"))
            unit = units.get(row.get("unitId") or (product.unit_id if product else None))
            row["productCode"] = product.code if product else None
            row["productName"] = product.name if product else None
            row["productSpec"] = product.spec if product else None
            row["productUnitId"] = product.unit_id if product else None
            row["unitName"] = unit.name if unit else None
            row["unitCode"] = unit.code if unit else None
            row["lineCount"] = counts.get(row["id"], 0)
        return page

    async def detail(self, pk: int) -> dict:
        bom = await self.repo.require(pk, message="BOM 不存在")
        data = self._serialize(bom)
        lines = await self.repo.lines(pk)
        products = await rows_by_id(
            self.session,
            self.tenant_id,
            Product,
            [bom.product_id] + [line.material_id for line in lines],
        )
        unit_ids = [bom.unit_id] + [line.unit_id for line in lines]
        unit_ids += [item.unit_id for item in products.values()]
        units = await rows_by_id(self.session, self.tenant_id, Unit, unit_ids)
        warehouses = await rows_by_id(
            self.session, self.tenant_id, Warehouse, [line.warehouse_id for line in lines]
        )
        product = products.get(bom.product_id)
        header_unit = units.get(bom.unit_id or (product.unit_id if product else None))
        data["productCode"] = product.code if product else None
        data["productName"] = product.name if product else None
        data["productSpec"] = product.spec if product else None
        data["productUnitId"] = product.unit_id if product else None
        data["unitName"] = header_unit.name if header_unit else None
        data["unitCode"] = header_unit.code if header_unit else None
        items = serialize_list(lines)
        for item, raw in zip(items, lines):
            material = products.get(raw.material_id)
            unit = units.get(raw.unit_id or (material.unit_id if material else None))
            warehouse = warehouses.get(raw.warehouse_id)
            item["materialCode"] = material.code if material else None
            item["materialName"] = material.name if material else None
            item["materialSpec"] = material.spec if material else None
            item["unitName"] = unit.name if unit else None
            item["unitCode"] = unit.code if unit else None
            item["warehouseName"] = warehouse.name if warehouse else None
            item["actualQty"] = float(q4(dec(raw.qty) * (1 + dec(raw.loss_rate))))
        data["lines"] = items
        data["lineCount"] = len(items)
        return data

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        await self._check_unique(values)
        if not values.get("product_id"):
            raise AppError(ErrorCode.VALIDATION, "必须指定成品")
        obj = self.repo.new(**values)
        await self.session.flush()
        await self._write_lines(obj.id, get(payload, "lines") or [])
        return await self.detail(obj.id)

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        bom = await self.repo.require(pk, message="BOM 不存在")
        values = self._fields(payload)
        await self._check_unique(values, exclude_id=pk)
        self.repo.set_fields(bom, values)
        if get(payload, "lines") is not None:
            await self._write_lines(pk, get(payload, "lines") or [])
        await self.session.flush()
        return await self.detail(pk)

    async def _write_lines(self, bom_id: int, lines: Sequence[Mapping[str, Any]]) -> None:
        from app.models.master import BomLine

        await self.session.execute(
            delete(BomLine).where(BomLine.tenant_id == self.tenant_id, BomLine.bom_id == bom_id)
        )
        for seq, item in enumerate(lines, start=1):
            material_id = get(item, "materialId") or get(item, "productId")
            if not material_id:
                raise AppError(ErrorCode.VALIDATION, f"第 {seq} 行未指定子件")
            self.session.add(
                BomLine(
                    tenant_id=self.tenant_id,
                    bom_id=bom_id,
                    seq=seq,
                    material_id=int(material_id),
                    qty=dec(get(item, "qty", 1)),
                    unit_id=get(item, "unitId"),
                    loss_rate=dec(get(item, "lossRate", 0)),
                    warehouse_id=get(item, "warehouseId"),
                )
            )
        await self.session.flush()

    async def guard_delete(self, pk: int) -> None:
        """已被生产工单引用的 BOM 不允许删除（`03 §2.4`「被引用不可删」）。"""

        await self.repo.require(pk, message="BOM 不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [(WorkOrder, WorkOrder.bom_id, "生产工单")],
            message="物料清单已被生产工单引用，无法删除",
        )

    async def after_delete(self, pk: int) -> None:
        """BOM 软删后连带清掉子件行，避免孤儿行继续影响统计口径。"""

        await self.session.execute(
            delete(BomLine).where(
                BomLine.tenant_id == self.tenant_id, BomLine.bom_id == pk
            )
        )
        await self.session.flush()


class ProcessService(CrudService):
    repo_class = ProcessRepo
    entity = "工序"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充默认单位名与引用次数（工艺路线/生产任务）。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        ids = [row["id"] for row in rows]
        units = await rows_by_id(
            self.session, self.tenant_id, Unit, [row.get("defaultUnitId") for row in rows]
        )
        route_counts = await count_by(
            self.session, self.tenant_id, RouteStep.process_id, ids, model=RouteStep
        )
        task_counts = await count_by(
            self.session, self.tenant_id, WorkOrderTask.process_id, ids, model=WorkOrderTask
        )
        for row in rows:
            unit = units.get(row.get("defaultUnitId"))
            route_count = route_counts.get(row["id"], 0)
            task_count = task_counts.get(row["id"], 0)
            row["defaultUnitName"] = unit.name if unit else None
            row["defaultUnitCode"] = unit.code if unit else None
            row["routeCount"] = route_count
            row["taskCount"] = task_count
            row["refCount"] = route_count + task_count
        return page

    async def detail(self, pk: int) -> dict:
        data = await super().detail(pk)
        auths = await self.repo.report_auths([pk])
        data["reportAuths"] = [
            {
                "targetType": row.target_type,
                "targetId": row.target_id,
                "canReport": bool(row.can_report),
                "canApprove": bool(row.can_approve),
            }
            for row in auths
        ]
        unit = await rows_by_id(
            self.session, self.tenant_id, Unit, [data.get("defaultUnitId")]
        )
        unit_row = unit.get(data.get("defaultUnitId"))
        data["defaultUnitName"] = unit_row.name if unit_row else None
        data["defaultUnitCode"] = unit_row.code if unit_row else None
        return data

    async def report_auth_map(self, process_ids: Sequence[int]) -> dict[int, list]:
        rows = await self.repo.report_auths(list(process_ids))
        result: dict[int, list] = {}
        for row in rows:
            result.setdefault(row.process_id, []).append(row)
        return result

    async def guard_delete(self, pk: int) -> None:
        """已被工艺路线/生产任务/报工记录引用的工序不允许删除。"""

        await self.repo.require(pk, message="工序不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [
                (RouteStep, RouteStep.process_id, "工艺路线"),
                (WorkOrderTask, WorkOrderTask.process_id, "生产任务"),
                (WorkReport, WorkReport.process_id, "报工记录"),
            ],
            message="工序已被工艺路线或生产记录引用，无法删除",
        )


class RouteService(CrudService):
    repo_class = RouteRepo
    entity = "工艺路线"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充成品编码/名称、工序数与是否串行（前端列表直接展示）。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        products = await rows_by_id(
            self.session, self.tenant_id, Product, [row.get("productId") for row in rows]
        )
        ids = [row["id"] for row in rows]
        step_counts = await count_by(
            self.session, self.tenant_id, RouteStep.route_id, ids, model=RouteStep
        )
        rel_rows = (
            await self.session.execute(
                select(RouteStep.route_id, RouteStep.rel_type, RouteStep.pre_keys).where(
                    RouteStep.tenant_id == self.tenant_id,
                    RouteStep.route_id.in_(ids),
                    RouteStep.is_deleted == 0,
                )
            )
        ).all()
        complex_routes: set[int] = set()
        for route_id, rel_type, pre_keys in rel_rows:
            if (rel_type or "NORMAL").upper() != "NORMAL" or (pre_keys and len(pre_keys) > 1):
                complex_routes.add(int(route_id))
        for row in rows:
            product = products.get(row.get("productId"))
            row["productCode"] = product.code if product else None
            row["productName"] = product.name if product else None
            row["productSpec"] = product.spec if product else None
            row["stepCount"] = step_counts.get(row["id"], 0)
            row["isLinear"] = int(row["id"]) not in complex_routes
        return page

    async def detail(self, pk: int) -> dict:
        route = await self.repo.require(pk, message="工艺路线不存在")
        data = self._serialize(route)
        steps = await self.repo.steps(pk)
        items = serialize_list(steps)
        processes = await rows_by_id(
            self.session, self.tenant_id, Process, [row.process_id for row in steps]
        )
        for item, raw in zip(items, steps):
            process = processes.get(raw.process_id)
            item["processCode"] = process.code if process else None
            item["processCategory"] = process.category if process else None
            item["processName"] = item.get("processName") or (
                process.name if process else None
            )
        data["steps"] = items
        data["stepCount"] = len(items)
        edges = await self.repo.edges(pk)
        data["edges"] = serialize_list(edges)
        main_key = next(
            (row.step_key or str(row.seq) for row in steps
             if route.main_last_step_id and row.id == route.main_last_step_id),
            None,
        )
        data["graph"] = self._graph_summary(steps, main_last_key=main_key)
        product = await rows_by_id(
            self.session, self.tenant_id, Product, [route.product_id]
        )
        product_row = product.get(route.product_id)
        data["productCode"] = product_row.code if product_row else None
        data["productName"] = product_row.name if product_row else None
        data["productSpec"] = product_row.spec if product_row else None
        return data

    async def guard_delete(self, pk: int) -> None:
        """已被生产工单引用、或为产品默认路线的工艺路线不允许删除。"""

        await self.repo.require(pk, message="工艺路线不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [
                (WorkOrder, WorkOrder.route_id, "生产工单"),
                (Product, Product.default_route_id, "产品默认路线"),
            ],
            message="工艺路线已被生产工单或产品默认路线引用，无法删除",
        )

    async def after_delete(self, pk: int) -> None:
        """路线软删后连带清掉工序步骤与关系边。

        否则这些步骤会继续把工序（``Process``）锁在「被工艺路线引用」状态，
        用户在界面上却再也找不到那条路线，形成解不开的死锁。
        """

        from app.models.master import RouteEdge, Route, RouteStep

        for model in (RouteStep, RouteEdge):
            await self.session.execute(
                delete(model).where(model.tenant_id == self.tenant_id, model.route_id == pk)
            )
        await self.session.execute(
            update(Route)
            .where(Route.tenant_id == self.tenant_id, Route.id == pk)
            .values(main_last_step_id=None)
        )
        await self.session.flush()

    @staticmethod
    def _graph_summary(steps: Sequence[Any], *,
                       main_last_key: str | None = None) -> dict:
        from app.services.route_graph import build_graph

        if not steps:
            return {"linear": True, "nodes": 0, "lastKeys": [], "mainLastKey": None}
        items = [
            {
                "seq": row.seq,
                "stepKey": row.step_key or str(row.seq),
                "preKeys": list(row.pre_keys or []),
                "relType": row.rel_type,
                "reworkTo": row.rework_to,
            }
            for row in steps
        ]
        try:
            graph = build_graph(items, main_last_key=main_last_key)
        except AppError as exc:  # 历史脏数据不应阻塞查询
            return {"linear": True, "nodes": len(steps), "error": exc.message,
                    "lastKeys": [], "mainLastKey": None}
        return {
            "linear": graph.is_linear,
            "nodes": len(graph.keys),
            "edges": sum(len(v) for v in graph.pre_map.values()),
            "reworkEdges": len(graph.rework_map),
            "lastKeys": list(graph.last_keys),
            "mainLastKey": graph.main_last_key,
            "order": list(graph.order),
        }

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        self._require_columns(values)
        await self._check_unique(values)
        obj = self.repo.new(**values)
        await self.session.flush()
        await self._write_steps(obj.id, get(payload, "steps") or [],
                               main_last_key=get(payload, "mainLastKey"))
        return await self.detail(obj.id)

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        route = await self.repo.require(pk, message="工艺路线不存在")
        values = self._fields(payload)
        await self._check_unique(values, exclude_id=pk)
        self.repo.set_fields(route, values)
        if get(payload, "steps") is not None:
            await self._write_steps(pk, get(payload, "steps") or [],
                                   main_last_key=get(payload, "mainLastKey"))
        await self.session.flush()
        return await self.detail(pk)

    async def _write_steps(
        self,
        route_id: int,
        steps: Sequence[Mapping[str, Any]],
        *,
        main_last_key: Any = None,
    ) -> None:
        """重建工序明细与关系边；保存前完成 DAG/末道校验（BR-PLT-041/042）。"""

        from app.models.master import Route, RouteEdge, RouteStep
        from app.services.route_graph import build_graph

        await self.session.execute(
            delete(RouteEdge).where(
                RouteEdge.tenant_id == self.tenant_id, RouteEdge.route_id == route_id
            )
        )
        await self.session.execute(
            delete(RouteStep).where(
                RouteStep.tenant_id == self.tenant_id, RouteStep.route_id == route_id
            )
        )
        await self.session.flush()
        if not steps:
            await self.session.execute(
                update(Route)
                .where(Route.id == route_id, Route.tenant_id == self.tenant_id)
                .values(main_last_step_id=None)
            )
            await self.session.flush()
            return

        graph = build_graph(steps, main_last_key=main_last_key)
        from app.services import feature_gate

        if not graph.is_linear:
            await feature_gate.require(
                self.session,
                "PARALLEL_ROUTE",
                message="「并行/汇合工序」功能未开通，请先使用串行工艺路线",
            )
        if graph.rework_map:
            await feature_gate.require(self.session, "REWORK")
        processes = {row.id: row for row in await ProcessRepo(self.session).find_all()}
        key_to_id: dict[str, int] = {}
        for index, item in enumerate(steps, start=1):
            key = graph.keys[index - 1]
            process_id = int(get(item, "processId") or 0)
            process = processes.get(process_id)
            if process is None:
                raise AppError(ErrorCode.VALIDATION, f"第 {index} 道工序不存在")
            is_last = 1 if key in graph.last_keys else 0
            row = RouteStep(
                tenant_id=self.tenant_id,
                route_id=route_id,
                seq=index,
                process_id=process_id,
                process_name=process.name,
                plan_factor=dec(get(item, "planFactor", 1)),
                standard_minutes=dec(get(item, "standardMinutes", process.standard_minutes or 0)),
                is_key=1 if get(item, "isKey") else 0,
                is_last=is_last,
                step_key=key,
                rel_type=str(get(item, "relType") or "NORMAL").upper(),
                pre_keys=graph.pre_of(key) or None,
                branch_expr=get(item, "branchExpr"),
                rework_to=graph.rework_map.get(key),
                allow_over_report=1 if get(item, "allowOverReport") else 0,
                remark=get(item, "remark"),
            )
            self.session.add(row)
            await self.session.flush()
            key_to_id[key] = row.id
        await self.session.flush()

        for dst_key, sources in graph.pre_map.items():
            for src_key in sources:
                self.session.add(
                    RouteEdge(
                        tenant_id=self.tenant_id,
                        route_id=route_id,
                        from_step_id=key_to_id[src_key],
                        to_step_id=key_to_id[dst_key],
                        edge_type="NORMAL",
                        seq=graph.seqs[dst_key],
                    )
                )
        for src_key, dst_key in graph.rework_map.items():
            self.session.add(
                RouteEdge(
                    tenant_id=self.tenant_id,
                    route_id=route_id,
                    from_step_id=key_to_id[src_key],
                    to_step_id=key_to_id[dst_key],
                    edge_type="REWORK",
                    seq=graph.seqs[src_key],
                )
            )
        await self.session.flush()
        main_id = key_to_id.get(graph.main_last_key or "")
        await self.session.execute(
            update(Route)
            .where(Route.id == route_id, Route.tenant_id == self.tenant_id)
            .values(main_last_step_id=main_id)
        )
        await self.session.flush()


class DefectItemService(CrudService):
    repo_class = DefectItemRepo
    entity = "不良项"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充被质检记录引用的次数，供前端提示「不可删」。"""
        page = await super().list_page(params)
        rows = page["list"]
        if rows:
            counts = await count_by(
                self.session,
                self.tenant_id,
                DefectRecord.defect_item_id,
                [row["id"] for row in rows],
                model=DefectRecord,
            )
            for row in rows:
                row["refCount"] = counts.get(row["id"], 0)
        return page

    async def guard_delete(self, pk: int) -> None:
        """已被质检记录或报工不良引用的不良项不允许删除。"""

        await self.repo.require(pk, message="不良项不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [
                (DefectRecord, DefectRecord.defect_item_id, "质检记录"),
                (ReportDefect, ReportDefect.defect_item_id, "报工不良"),
            ],
            message="不良品项已被质检或报工记录引用，无法删除",
        )


class WarehouseService(CrudService):
    repo_class = WarehouseRepo
    entity = "仓库"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充库位数与当前库存量。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        ids = [row["id"] for row in rows]
        location_counts = await count_by(
            self.session, self.tenant_id, Location.warehouse_id, ids, model=Location
        )
        sums = (
            await self.session.execute(
                select(StockBalance.warehouse_id, func.sum(StockBalance.qty))
                .where(
                    StockBalance.tenant_id == self.tenant_id,
                    StockBalance.warehouse_id.in_(ids),
                )
                .group_by(StockBalance.warehouse_id)
            )
        ).all()
        stock_map = {int(wid): float(sqty or 0) for wid, sqty in sums}
        for row in rows:
            row["locationCount"] = location_counts.get(row["id"], 0)
            row["stockQty"] = round(stock_map.get(int(row["id"]), 0.0), 4)
        return page

    async def detail(self, pk: int) -> dict:
        data = await super().detail(pk)
        data["locations"] = serialize_list(await self.repo.locations(pk))
        data["locationCount"] = len(data["locations"])
        return data

    async def guard_delete(self, pk: int) -> None:
        """有库存的仓库不允许删除（`03 §2.7`「有库存不可删」）。"""

        await self.repo.require(pk, message="仓库不存在")
        stmt = (
            select(func.count())
            .select_from(StockBalance)
            .where(
                StockBalance.tenant_id == self.tenant_id,
                StockBalance.warehouse_id == pk,
                StockBalance.qty != 0,
            )
        )
        count = int((await self.session.execute(stmt)).scalar() or 0)
        if count:
            raise AppError(
                ErrorCode.REFERENCED,
                "仓库仍有库存，无法删除",
                detail={"balances": count},
            )
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [(Location, Location.warehouse_id, "库位")],
            message="仓库下仍有库位，请先删除库位",
        )


class LocationService(CrudService):
    repo_class = LocationRepo
    entity = "库位"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充所属仓库编码/名称。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        warehouses = await rows_by_id(
            self.session, self.tenant_id, Warehouse, [row.get("warehouseId") for row in rows]
        )
        for row in rows:
            warehouse = warehouses.get(row.get("warehouseId"))
            row["warehouseCode"] = warehouse.code if warehouse else None
            row["warehouseName"] = warehouse.name if warehouse else None
        return page

    async def guard_delete(self, pk: int) -> None:
        """仍有库存的库位不允许删除。"""

        await self.repo.require(pk, message="库位不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [
                (StockBalance, StockBalance.location_id, "库存余额"),
                (StockTxn, StockTxn.location_id, "库存流水"),
            ],
            message="库位已被库存或出入库流水引用，无法删除",
        )


class CustomerService(CrudService):
    repo_class = CustomerRepo
    entity = "客户"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充已开销售单数，供前端展示活跃度与「不可删」提示。"""
        page = await super().list_page(params)
        rows = page["list"]
        if rows:
            counts = await count_by(
                self.session,
                self.tenant_id,
                SalesOrder.customer_id,
                [row["id"] for row in rows],
                model=SalesOrder,
            )
            for row in rows:
                row["orderCount"] = counts.get(row["id"], 0)
        return page

    async def guard_delete(self, pk: int) -> None:
        """已开销售单的客户不允许删除（`03 §2.10`「被引用不可删」）。"""

        await self.repo.require(pk, message="客户不存在")
        count = int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(SalesOrder)
                    .where(
                        SalesOrder.tenant_id == self.tenant_id,
                        SalesOrder.customer_id == pk,
                        SalesOrder.is_deleted == 0,
                    )
                )
            ).scalar()
            or 0
        )
        if count:
            raise AppError(
                ErrorCode.REFERENCED, "客户已被销售订单引用，无法删除", detail={"orders": count}
            )


class SupplierService(CrudService):
    repo_class = SupplierRepo
    entity = "供应商"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充已开采购单数，供前端展示活跃度与「不可删」提示。"""
        page = await super().list_page(params)
        rows = page["list"]
        if rows:
            counts = await count_by(
                self.session,
                self.tenant_id,
                PurchaseOrder.supplier_id,
                [row["id"] for row in rows],
                model=PurchaseOrder,
            )
            for row in rows:
                row["orderCount"] = counts.get(row["id"], 0)
        return page

    async def guard_delete(self, pk: int) -> None:
        """已开采购单的供应商不允许删除（`03 §2.11`「被引用不可删」）。"""

        await self.repo.require(pk, message="供应商不存在")
        count = int(
            (
                await self.session.execute(
                    select(func.count())
                    .select_from(PurchaseOrder)
                    .where(
                        PurchaseOrder.tenant_id == self.tenant_id,
                        PurchaseOrder.supplier_id == pk,
                        PurchaseOrder.is_deleted == 0,
                    )
                )
            ).scalar()
            or 0
        )
        if count:
            raise AppError(
                ErrorCode.REFERENCED,
                "供应商已被采购订单引用，无法删除",
                detail={"orders": count},
            )


class EmployeeService(CrudService):
    repo_class = EmployeeRepo
    entity = "员工"
    unique_fields = ("employeeNo",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充部门/班组/计件方案名称，前端列表直接展示无需二次查询。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        from app.models.org import Dept, Team

        depts = await rows_by_id(
            self.session, self.tenant_id, Dept, [row.get("deptId") for row in rows]
        )
        teams = await rows_by_id(
            self.session, self.tenant_id, Team, [row.get("teamId") for row in rows]
        )
        schemes = await rows_by_id(
            self.session, self.tenant_id, PayScheme, [row.get("paySchemeId") for row in rows]
        )
        for row in rows:
            dept = depts.get(row.get("deptId"))
            team = teams.get(row.get("teamId"))
            scheme = schemes.get(row.get("paySchemeId"))
            row["deptName"] = dept.name if dept else None
            row["teamName"] = team.name if team else None
            row["paySchemeCode"] = scheme.code if scheme else None
            row["paySchemeName"] = scheme.name if scheme else None
        return page

    async def guard_delete(self, pk: int) -> None:
        """有报工记录或参与计件分配的员工不允许删除。"""

        await self.repo.require(pk, message="员工不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [
                (WorkReport, WorkReport.reporter_id, "报工记录"),
                (PaySplit, PaySplit.employee_id, "计薪分配"),
            ],
            message="员工已有报工或计薪分配记录，无法删除",
        )


def _numeric(mapping: Mapping[str, Any] | None) -> dict[str, Any]:
    """把金额类字段统一转成两位小数；非数值项（模板名、表达式）原样返回。"""

    from decimal import Decimal

    from app.services.base import q2

    out: dict[str, Any] = {}
    for key, value in (mapping or {}).items():
        if isinstance(value, (int, float, Decimal)):
            out[key] = float(q2(value))
        else:
            out[key] = value
    return out


class PaySchemeService(CrudService):
    repo_class = PaySchemeRepo
    entity = "计价方案"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充阶梯数/分配数/适用员工数/绑定对象名，供卡片与列表展示。"""
        page = await super().list_page(params)
        rows = page["list"]
        if not rows:
            return page
        ids = [row["id"] for row in rows]
        tier_counts = await count_by(
            self.session, self.tenant_id, PayTier.scheme_id, ids, model=PayTier
        )
        split_counts = await count_by(
            self.session, self.tenant_id, PaySplit.scheme_id, ids, model=PaySplit
        )
        employees = (
            await self.session.execute(
                select(Employee.pay_scheme_id, func.count(Employee.id))
                .where(
                    Employee.tenant_id == self.tenant_id,
                    Employee.pay_scheme_id.in_(ids),
                    Employee.is_deleted == 0,
                )
                .group_by(Employee.pay_scheme_id)
            )
        ).all()
        employee_map = {int(sid): int(cnt) for sid, cnt in employees}
        products = await rows_by_id(
            self.session, self.tenant_id, Product, [row.get("productId") for row in rows]
        )
        processes = await rows_by_id(
            self.session, self.tenant_id, Process, [row.get("processId") for row in rows]
        )
        units = await rows_by_id(
            self.session, self.tenant_id, Unit, [row.get("metricUnitId") for row in rows]
        )
        for row in rows:
            product = products.get(row.get("productId"))
            process = processes.get(row.get("processId"))
            unit = units.get(row.get("metricUnitId"))
            row["tierCount"] = tier_counts.get(row["id"], 0)
            row["splitCount"] = split_counts.get(row["id"], 0)
            row["employeeCount"] = employee_map.get(int(row["id"]), 0)
            row["productName"] = product.name if product else None
            row["processName"] = process.name if process else None
            row["metricUnitName"] = unit.name if unit else None
        return page

    async def guard_delete(self, pk: int) -> None:
        """已被员工档案绑定的计价方案不允许删除。"""

        await self.repo.require(pk, message="计价方案不存在")
        await assert_unreferenced(
            self.session,
            self.tenant_id,
            pk,
            [(Employee, Employee.pay_scheme_id, "员工档案")],
            message="计价方案已被员工档案引用，无法删除",
        )

    #: 计量维度枚举（F-PLT-001）；旧值 good_qty 归一为 QTY
    METRICS = ("QTY", "WEIGHT", "LENGTH", "AREA", "VOLUME", "TIME", "CYCLE", "POINT", "BATCH")
    METRIC_ALIASES = {
        "GOOD_QTY": "QTY",
        "REPORT_QTY": "QTY",
        "PIECE": "QTY",
        "DURATION": "TIME",
        "MINUTE": "TIME",
    }
    #: 必须绑定计量单位的维度（BR-PLT-007）
    UNIT_METRICS = frozenset({"WEIGHT", "LENGTH", "AREA", "VOLUME"})
    TIER_SCOPES = ("NONE", "DAY", "MONTH", "ORDER", "BATCH")
    TIER_MODES = ("FLAT", "PROGRESSIVE")

    @staticmethod
    def normalize_metric(value: Any) -> str:
        text = str(value or "").strip().upper() or "QTY"
        text = PaySchemeService.METRIC_ALIASES.get(text, text)
        if text not in PaySchemeService.METRICS:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"计量维度 {value} 不合法",
                detail={"field": "metric", "allowed": list(PaySchemeService.METRICS)},
            )
        return text

    @staticmethod
    def _enum(value: Any, allowed: Sequence[str], *, field: str) -> str:
        text = str(value or "").strip().upper() or allowed[0]
        if text not in allowed:
            raise AppError(
                ErrorCode.ENUM_INVALID,
                f"{field} 取值 {value} 不合法",
                detail={"field": field, "allowed": list(allowed)},
            )
        return text

    def _validate(self, values: dict[str, Any], *, current: Any = None) -> dict[str, Any]:
        """计薪方案的维度/单位/阶梯/表达式校验（F-PLT-001、AC-PLT-003）。"""
        from app.services.pay_engine import evaluate

        if values.get("metric") is not None:
            values["metric"] = self.normalize_metric(values["metric"])
        if values.get("tier_scope") is not None:
            values["tier_scope"] = self._enum(values["tier_scope"], self.TIER_SCOPES, field="tierScope")
        if values.get("tier_mode") is not None:
            values["tier_mode"] = self._enum(values["tier_mode"], self.TIER_MODES, field="tierMode")
        if values.get("expression"):
            # 表达式在保存时即校验，错误信息带字符位置（AC-PLT-003）
            evaluate(str(values["expression"]), {})

        metric = values.get("metric")
        if metric is None and current is not None:
            metric = self.normalize_metric(getattr(current, "metric", None))
        unit_id = values.get("metric_unit_id")
        if unit_id is None and current is not None:
            unit_id = getattr(current, "metric_unit_id", None)
        if metric in self.UNIT_METRICS and not unit_id:
            raise AppError(
                ErrorCode.VALIDATION,
                "计重/计长/计面积/计体积方案必须指定计量单位",
                detail={"field": "metricUnitId", "metric": metric},
            )
        return values

    async def detail(self, pk: int) -> dict:
        scheme = await self.repo.require(pk, message="计价方案不存在")
        data = self._serialize(scheme)
        data["tiers"] = serialize_list(await self.repo.tiers(pk))
        data["splits"] = serialize_list(await self.repo.splits(pk))
        return data

    async def _gate_expression(self, payload: Mapping[str, Any]) -> None:
        """PAY_DSL 未开通时不允许保存自定义公式（能力开关）。"""

        if get(payload, "expression"):
            from app.services import feature_gate

            await feature_gate.require(self.session, "PAY_DSL")

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        await self._gate_expression(payload)
        values = self._validate(self._fields(payload))
        self._require_columns(values)
        await self._check_unique(values)
        obj = self.repo.new(**values)
        await self.session.flush()
        await self._write_tiers(obj.id, get(payload, "tiers") or [])
        await self._write_splits(obj.id, get(payload, "splits") or [])
        return await self.detail(obj.id)

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        await self._gate_expression(payload)
        scheme = await self.repo.require(pk, message="计价方案不存在")
        values = self._validate(self._fields(payload), current=scheme)
        await self._check_unique(values, exclude_id=pk)
        self.repo.set_fields(scheme, values)
        if get(payload, "tiers") is not None:
            await self._write_tiers(pk, get(payload, "tiers") or [])
        if get(payload, "splits") is not None:
            await self._write_splits(pk, get(payload, "splits") or [])
        await self.session.flush()
        return await self.detail(pk)

    async def simulate(self, pk: int, params: Mapping[str, Any]) -> dict:
        """按给定产量试算工资，与真正报工时的引擎完全一致（同函数、同精度）。"""

        from app.services.base import dec, q2, q4
        from app.services.pay_engine import (
            PayInput,
            apply_clamp,
            calculate,
            split_amount,
        )

        scheme = await self.repo.require(pk, message="计价方案不存在")
        tiers = await self.repo.tiers(pk)
        qty = dec(get(params, "qty", 0))
        duration = dec(get(params, "durationMin", 0))
        metric_value = dec(get(params, "metricQty", qty))
        tier_offset = dec(get(params, "tierOffset", 0))
        unit_price = dec(get(params, "unitPrice", scheme.unit_price or 0))
        hourly_rate = dec(get(params, "hourlyRate", 0))
        template = str(scheme.template or "PIECE").upper()
        if scheme.expression:
            template = template if template != "MIXED" else "PIECE"
        payload = PayInput(
            good_qty=qty,
            defect_qty=dec(get(params, "defectQty", 0)),
            report_qty=qty,
            duration_min=duration,
            point_qty=qty,
            metric=str(scheme.metric or ""),
            metric_value=metric_value,
            metric_unit_id=scheme.metric_unit_id,
            tier_scope=str(scheme.tier_scope or "NONE"),
            tier_mode=str(scheme.tier_mode or "FLAT"),
            tier_offset=tier_offset,
            unit_price=unit_price,
            hourly_rate=hourly_rate,
            template=template,
            expression=scheme.expression,
            tiers=tuple(tiers),
            defect_pricing=str(scheme.defect_pricing or "ZERO"),
            rework_pricing=str(scheme.rework_pricing or "ZERO"),
            round_mode=str(scheme.round_mode or "ROUND_HALF_UP"),
        )
        result = calculate(payload)
        amount = apply_clamp(result.amount, scheme.min_amount, scheme.max_amount)

        raw_employees = get(params, "employees") or ""
        employee_ids = [
            int(part) for part in str(raw_employees).split(",") if part.strip()
        ]
        members: list[dict] = []
        adjust = q2(0)
        if employee_ids:
            # 分成比例与真实报工一致：方案里配了比例的按比例，没配的按等权。
            split_ratios = {
                int(row.employee_id): dec(row.ratio or 1)
                for row in await self.repo.splits(pk)
            }
            weights = [
                split_ratios.get(employee_id) or dec(1)
                for employee_id in employee_ids
            ]
            shares = split_amount(amount, weights)
            adjust = q2(amount - sum(shares, dec(0)))
            members = [
                {
                    "employeeId": employee_id,
                    "ratio": float(weight),
                    "amount": float(share),
                }
                for employee_id, weight, share in zip(employee_ids, weights, shares)
            ]
        return {
            "schemeId": scheme.id,
            "schemeCode": scheme.code,
            "template": template,
            "metric": str(scheme.metric or ""),
            "metricUnitId": scheme.metric_unit_id,
            "tierScope": str(scheme.tier_scope or "NONE"),
            "tierMode": str(scheme.tier_mode or "FLAT"),
            "tierOffset": float(q4(tier_offset)),
            "qty": float(q4(qty)),
            "unitPrice": float(q4(result.unit_price)),
            "tierMinQty": (
                float(q4(result.tier_min_qty))
                if result.tier_min_qty is not None else None
            ),
            "amount": float(q2(amount)),
            "clamped": q2(amount) != q2(result.amount),
            "breakdown": _numeric(result.breakdown),
            "employees": members,
            "roundAdjust": float(adjust),
        }

    async def _write_tiers(self, scheme_id: int, tiers: Sequence[Mapping[str, Any]]) -> None:
        from app.models.master import PayTier

        await self.session.execute(
            delete(PayTier).where(PayTier.tenant_id == self.tenant_id, PayTier.scheme_id == scheme_id)
        )
        for seq, item in enumerate(tiers, start=1):
            self.session.add(
                PayTier(
                    tenant_id=self.tenant_id,
                    scheme_id=scheme_id,
                    seq=seq,
                    min_qty=dec(get(item, "minQty", 0)),
                    max_qty=dec(get(item, "maxQty")) if get(item, "maxQty") is not None else None,
                    price=dec(get(item, "price", 0)),
                )
            )
        await self.session.flush()

    async def _write_splits(self, scheme_id: int, splits: Sequence[Mapping[str, Any]]) -> None:
        from app.models.master import PaySplit

        await self.session.execute(
            delete(PaySplit).where(PaySplit.tenant_id == self.tenant_id, PaySplit.scheme_id == scheme_id)
        )
        for item in splits:
            self.session.add(
                PaySplit(
                    tenant_id=self.tenant_id,
                    scheme_id=scheme_id,
                    employee_id=int(get(item, "employeeId") or 0),
                    ratio=dec(get(item, "ratio", 1)),
                )
            )
        await self.session.flush()

    async def resolve(
        self, *, product_id: int | None, process_id: int | None, employee_id: int | None
    ) -> dict | None:
        """按「员工 > 产品+工序 > 工序 > 产品 > 默认」优先级匹配计价方案。"""
        rows = await self.repo.find_all(order_by="-priority")
        def match(**conditions: Any) -> Any:
            for row in rows:
                if all(getattr(row, key) == value for key, value in conditions.items()):
                    return row
            return None

        candidate = None
        if employee_id:
            candidate = match(employee_id=employee_id)
        if candidate is None and product_id and process_id:
            candidate = match(product_id=product_id, process_id=process_id)
        if candidate is None and process_id:
            candidate = match(process_id=process_id, product_id=None, employee_id=None)
        if candidate is None and product_id:
            candidate = match(product_id=product_id, process_id=None, employee_id=None)
        if candidate is None:
            candidate = match(product_id=None, process_id=None, employee_id=None)
        if candidate is None:
            return None
        return {
            "scheme": candidate,
            "tiers": await self.repo.tiers(candidate.id),
            "splits": await self.repo.splits(candidate.id),
        }


class PriceConfigService(CrudService):
    repo_class = PriceConfigRepo
    entity = "单价配置"


class PriceListService(CrudService):
    repo_class = PriceListRepo
    entity = "价目表"
    unique_fields = ("code",)

    async def list_page(self, params: Mapping[str, Any]) -> dict:
        """列表补充 ``lineCount``（阶梯价行数）与往来单位名称，供前端展示与统计。"""
        page = await super().list_page(params)
        rows = page["list"]
        ids = [row["id"] for row in rows if isinstance(row.get("id"), int)]
        if not ids:
            return page
        result = await self.session.execute(
            select(PriceListLine.price_list_id, func.count(PriceListLine.id))
            .where(
                PriceListLine.tenant_id == self.tenant_id,
                PriceListLine.price_list_id.in_(ids),
            )
            .group_by(PriceListLine.price_list_id)
        )
        counts = {pid: int(cnt) for pid, cnt in result.all()}
        customers = await rows_by_id(
            self.session,
            self.tenant_id,
            Customer,
            [row.get("partnerId") for row in rows if row.get("type") == "SALES"],
        )
        suppliers = await rows_by_id(
            self.session,
            self.tenant_id,
            Supplier,
            [row.get("partnerId") for row in rows if row.get("type") != "SALES"],
        )
        for row in rows:
            row["lineCount"] = counts.get(row["id"], 0)
            partner = (
                customers.get(row.get("partnerId"))
                if row.get("type") == "SALES"
                else suppliers.get(row.get("partnerId"))
            )
            row["partnerCode"] = partner.code if partner else None
            row["partnerName"] = partner.name if partner else None
        return page

    async def detail(self, pk: int) -> dict:
        data = await super().detail(pk)
        lines = await self.repo.lines(pk)
        items = serialize_list(lines)
        products = await rows_by_id(
            self.session, self.tenant_id, Product, [line.product_id for line in lines]
        )
        units = await rows_by_id(
            self.session, self.tenant_id, Unit, [item.unit_id for item in products.values()]
        )
        for item, raw in zip(items, lines):
            product = products.get(raw.product_id)
            unit = units.get(product.unit_id) if product else None
            item["productCode"] = product.code if product else None
            item["productName"] = product.name if product else None
            item["productSpec"] = product.spec if product else None
            item["unitName"] = unit.name if unit else None
            item["unitCode"] = unit.code if unit else None
            item["discountPrice"] = float(
                q4(dec(raw.price) * (1 - dec(raw.discount)))
            )
        data["lines"] = items
        data["lineCount"] = len(items)
        partner = None
        if data.get("type") == "SALES":
            partner = await CustomerRepo(self.session).find_one(id=data.get("partnerId"))
        else:
            partner = await SupplierRepo(self.session).find_one(id=data.get("partnerId"))
        data["partnerCode"] = partner.code if partner else None
        data["partnerName"] = partner.name if partner else None
        return data

    async def _write_lines(self, price_list_id: int, lines: Sequence[Mapping[str, Any]]) -> None:

        await self.session.execute(
            delete(PriceListLine).where(
                PriceListLine.tenant_id == self.tenant_id,
                PriceListLine.price_list_id == price_list_id,
            )
        )
        for line in lines:
            self.session.add(
                PriceListLine(
                    tenant_id=self.tenant_id,
                    price_list_id=price_list_id,
                    product_id=int(required(line, "productId", "产品")),
                    min_qty=dec(get(line, "minQty", 0)),
                    price=dec(get(line, "price", 0)),
                    discount=dec(get(line, "discount", 0)),
                )
            )
        await self.session.flush()

    @transactional
    async def create(self, payload: Mapping[str, Any]) -> dict:
        values = self._fields(payload)
        self._require_columns(values)
        await self._check_unique(values)
        obj = self.repo.new(**values)
        await self.session.flush()
        await self._write_lines(obj.id, get(payload, "lines") or [])
        return await self.detail(obj.id)

    @transactional
    async def update(self, pk: int, payload: Mapping[str, Any]) -> dict:
        row = await self.repo.require(pk, message="价目表不存在")
        values = self._fields(payload)
        await self._check_unique(values, exclude_id=pk)
        self.repo.set_fields(row, values)
        if get(payload, "lines") is not None:
            await self._write_lines(pk, get(payload, "lines") or [])
        await self.session.flush()
        return await self.detail(pk)

    async def after_delete(self, pk: int) -> None:
        """价目表软删后连带清掉阶梯价行。"""

        await self.session.execute(
            delete(PriceListLine).where(
                PriceListLine.tenant_id == self.tenant_id,
                PriceListLine.price_list_id == pk,
            )
        )
        await self.session.flush()


class SopDocService(CrudService):
    repo_class = SopDocRepo
    entity = "SOP"
    unique_fields = ("code",)


class DeviceService(CrudService):
    repo_class = DeviceRepo
    entity = "设备"
    unique_fields = ("code",)


class MasterDataService(BaseService):
    """面向移动端/扫码的聚合查询。"""

    def __init__(self, session):
        super().__init__(session)
        self.products = ProductRepo(session)
        self.processes = ProcessRepo(session)
        self.units = UnitRepo(session)

    async def product_by_code(self, code: str) -> dict:
        product = await self.products.by_code(code)
        if product is None:
            raise AppError(ErrorCode.NOT_FOUND, "产品不存在", detail={"code": code})
        return serialize_row(product)

    async def options(self, entity: str, keyword: str | None = None, limit: int = 50) -> list[dict]:
        mapping = {
            "product": (ProductRepo, ("code", "name")),
            "customer": (CustomerRepo, ("code", "name")),
            "supplier": (SupplierRepo, ("code", "name")),
            "process": (ProcessRepo, ("code", "name")),
            "warehouse": (WarehouseRepo, ("code", "name")),
            "employee": (EmployeeRepo, ("employee_no", "name")),
            "unit": (UnitRepo, ("code", "name")),
            "defectItem": (DefectItemRepo, ("code", "name")),
        }
        repo_cls, label_fields = mapping.get(entity) or (None, None)
        if repo_cls is None:
            raise AppError(ErrorCode.VALIDATION, f"不支持的选项类型：{entity}")
        repo = repo_cls(self.session)
        stmt = repo.query().limit(limit)
        if keyword:
            stmt = stmt.where(
                getattr(repo.model, label_fields[0]).like(f"%{keyword}%")
                | getattr(repo.model, label_fields[1]).like(f"%{keyword}%")
            )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return [
            {
                "id": row.id,
                "code": getattr(row, label_fields[0]),
                "label": getattr(row, label_fields[1]),
            }
            for row in rows
        ]


__all__ = [
    "UnitService",
    "ProductService",
    "BomService",
    "ProcessService",
    "RouteService",
    "DefectItemService",
    "WarehouseService",
    "LocationService",
    "CustomerService",
    "SupplierService",
    "EmployeeService",
    "PaySchemeService",
    "PriceConfigService",
    "PriceListService",
    "SopDocService",
    "DeviceService",
    "MasterDataService",
]
