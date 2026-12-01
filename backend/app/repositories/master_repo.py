"""基础资料仓储：单位、产品、BOM、工序、路线、仓库、往来单位、员工、计价方案。"""

from __future__ import annotations

from sqlalchemy import select

from app.models.master import (
    Bom,
    BomLine,
    Customer,
    DefectItem,
    Device,
    Employee,
    Location,
    PayScheme,
    PaySplit,
    PayTier,
    PriceConfig,
    PriceList,
    PriceListLine,
    Process,
    ProcessReportAuth,
    Product,
    ProductUnit,
    Route,
    RouteEdge,
    RouteStep,
    SopDoc,
    Supplier,
    Unit,
    UnitChangeLog,
    Warehouse,
)
from app.repositories.base import BaseRepository
from app.repositories.query import SearchSpec


class UnitRepo(BaseRepository):
    model = Unit
    entity = "计量单位"
    spec = SearchSpec(
        model=Unit,
        filters={"id": "id", "code": "code", "name": "name", "dimension": "dimension", "status": "status",
                 "isBase": "is_base"},
        sorts={"createdAt": "created_at", "code": "code", "name": "name"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )


class ProductUnitRepo(BaseRepository):
    """产品-单位换算表（F-PLT-002）。"""

    model = ProductUnit
    entity = "产品单位"
    spec = SearchSpec(
        model=ProductUnit,
        filters={
            "id": "id",
            "productId": "product_id",
            "unitId": "unit_id",
            "isBase": "is_base",
            "status": "status",
        },
        sorts={"seq": "seq", "id": "id"},
        keyword_columns=("unit_name", "unit_code"),
        default_sort=("seq", "id"),
    )

    async def for_product(self, product_id: int) -> list[ProductUnit]:
        stmt = (
            select(ProductUnit)
            .where(
                ProductUnit.tenant_id == self.tenant_id,
                ProductUnit.product_id == product_id,
                ProductUnit.is_deleted == 0,
            )
            .order_by(ProductUnit.seq.asc(), ProductUnit.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class UnitChangeLogRepo(BaseRepository):
    """换率变更留痕（BR-PLT-021）。"""

    model = UnitChangeLog
    entity = "换率变更"
    spec = SearchSpec(
        model=UnitChangeLog,
        filters={"id": "id", "productId": "product_id", "unitId": "unit_id"},
        sorts={"createdAt": "created_at"},
        keyword_columns=("reason",),
        default_sort=("-created_at",),
    )


class ProductRepo(BaseRepository):
    model = Product
    entity = "产品"
    spec = SearchSpec(
        model=Product,
        filters={
            "id": "id",
            "ids": "id",
            "code": "code",
            "name": "name",
            "category": "category",
            "unitId": "unit_id",
            "productType": "product_type",
            "traceMode": "trace_mode",
            "status": "status",
            "defaultWarehouseId": "default_warehouse_id",
        },
        sorts={"createdAt": "created_at", "code": "code", "name": "name", "updatedAt": "updated_at"},
        keyword_columns=("code", "name", "spec"),
        default_sort=("-created_at",),
    )

    async def by_code(self, code: str) -> Product | None:
        return await self.find_one(code=code)


class BomRepo(BaseRepository):
    model = Bom
    entity = "BOM"
    spec = SearchSpec(
        model=Bom,
        filters={"id": "id", "code": "code", "productId": "product_id", "status": "status",
                 "isDefault": "is_default"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code",),
        default_sort=("-created_at",),
    )

    async def lines(self, bom_id: int) -> list[BomLine]:
        stmt = (
            select(BomLine)
            .where(BomLine.tenant_id == self.tenant_id, BomLine.bom_id == bom_id, BomLine.is_deleted == 0)
            .order_by(BomLine.seq.asc(), BomLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def default_for(self, product_id: int) -> Bom | None:
        stmt = self.query().where(Bom.product_id == product_id).order_by(Bom.is_default.desc(), Bom.id.desc())
        return (await self.session.execute(stmt.limit(1))).scalars().first()


class ProcessRepo(BaseRepository):
    model = Process
    entity = "工序"
    spec = SearchSpec(
        model=Process,
        filters={"id": "id", "ids": "id", "code": "code", "name": "name", "category": "category",
                 "status": "status", "pricingType": "pricing_type"},
        sorts={"createdAt": "created_at", "code": "code", "name": "name"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )

    async def report_auths(self, process_ids: list[int]) -> list[ProcessReportAuth]:
        if not process_ids:
            return []
        stmt = select(ProcessReportAuth).where(
            ProcessReportAuth.tenant_id == self.tenant_id,
            ProcessReportAuth.process_id.in_(process_ids),
        )
        return list((await self.session.execute(stmt)).scalars().all())


class RouteRepo(BaseRepository):
    model = Route
    entity = "工艺路线"
    spec = SearchSpec(
        model=Route,
        filters={"id": "id", "code": "code", "name": "name", "productId": "product_id", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code", "name"),
        default_sort=("-created_at",),
    )

    async def steps(self, route_id: int) -> list[RouteStep]:
        stmt = (
            select(RouteStep)
            .where(RouteStep.tenant_id == self.tenant_id, RouteStep.route_id == route_id,
                   RouteStep.is_deleted == 0)
            .order_by(RouteStep.seq.asc(), RouteStep.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def edges(self, route_id: int) -> list[RouteEdge]:
        stmt = (
            select(RouteEdge)
            .where(RouteEdge.tenant_id == self.tenant_id, RouteEdge.route_id == route_id,
                   RouteEdge.is_deleted == 0)
            .order_by(RouteEdge.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def default_for(self, product_id: int) -> Route | None:
        stmt = self.query().where(Route.product_id == product_id).order_by(Route.is_default.desc(), Route.id.desc())
        return (await self.session.execute(stmt.limit(1))).scalars().first()


class DefectItemRepo(BaseRepository):
    model = DefectItem
    entity = "不良项"
    spec = SearchSpec(
        model=DefectItem,
        filters={"id": "id", "code": "code", "name": "name", "category": "category", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )


class WarehouseRepo(BaseRepository):
    model = Warehouse
    entity = "仓库"
    spec = SearchSpec(
        model=Warehouse,
        filters={"id": "id", "code": "code", "name": "name", "type": "type", "status": "status",
                 "isDefault": "is_default"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )

    async def default(self) -> Warehouse | None:
        stmt = self.query().order_by(Warehouse.is_default.desc(), Warehouse.id.asc())
        return (await self.session.execute(stmt.limit(1))).scalars().first()

    async def locations(self, warehouse_id: int) -> list[Location]:
        stmt = (
            select(Location)
            .where(Location.tenant_id == self.tenant_id, Location.warehouse_id == warehouse_id,
                   Location.is_deleted == 0)
            .order_by(Location.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class LocationRepo(BaseRepository):
    model = Location
    entity = "库位"
    spec = SearchSpec(
        model=Location,
        filters={"id": "id", "code": "code", "warehouseId": "warehouse_id", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code", "name"),
        default_sort=("id",),
    )


class CustomerRepo(BaseRepository):
    model = Customer
    entity = "客户"
    spec = SearchSpec(
        model=Customer,
        filters={"id": "id", "code": "code", "name": "name", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code", "name": "name"},
        keyword_columns=("code", "name", "phone"),
        default_sort=("id",),
    )


class SupplierRepo(BaseRepository):
    model = Supplier
    entity = "供应商"
    spec = SearchSpec(
        model=Supplier,
        filters={"id": "id", "code": "code", "name": "name", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code", "name": "name"},
        keyword_columns=("code", "name", "phone"),
        default_sort=("id",),
    )


class EmployeeRepo(BaseRepository):
    model = Employee
    entity = "员工"
    spec = SearchSpec(
        model=Employee,
        filters={
            "id": "id",
            "ids": "id",
            "employeeNo": "employee_no",
            "name": "name",
            "deptId": "dept_id",
            "teamId": "team_id",
            "payType": "pay_type",
            "status": "status",
            "userId": "user_id",
        },
        sorts={"createdAt": "created_at", "employeeNo": "employee_no", "name": "name"},
        keyword_columns=("employee_no", "name", "phone"),
        default_sort=("employee_no", "id"),
    )

    async def by_no(self, employee_no: str) -> Employee | None:
        return await self.find_one(employee_no=employee_no)

    async def by_user(self, user_id: int) -> Employee | None:
        return await self.find_one(user_id=user_id)


class PaySchemeRepo(BaseRepository):
    model = PayScheme
    entity = "计价方案"
    spec = SearchSpec(
        model=PayScheme,
        filters={
            "id": "id",
            "code": "code",
            "name": "name",
            "template": "template",
            "productId": "product_id",
            "processId": "process_id",
            "employeeId": "employee_id",
            "status": "status",
        },
        sorts={"createdAt": "created_at", "code": "code", "priority": "priority"},
        keyword_columns=("code", "name"),
        default_sort=("-priority", "-id"),
    )

    async def tiers(self, scheme_id: int) -> list[PayTier]:
        stmt = (
            select(PayTier)
            .where(PayTier.tenant_id == self.tenant_id, PayTier.scheme_id == scheme_id)
            .order_by(PayTier.seq.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def splits(self, scheme_id: int) -> list[PaySplit]:
        stmt = select(PaySplit).where(
            PaySplit.tenant_id == self.tenant_id, PaySplit.scheme_id == scheme_id
        )
        return list((await self.session.execute(stmt)).scalars().all())


class PriceConfigRepo(BaseRepository):
    model = PriceConfig
    entity = "单价配置"
    spec = SearchSpec(
        model=PriceConfig,
        filters={"id": "id", "productId": "product_id", "processId": "process_id",
                 "employeeId": "employee_id", "status": "status", "pricingType": "pricing_type"},
        sorts={"createdAt": "created_at", "priority": "priority"},
        default_sort=("-priority", "-id"),
    )


class PriceListRepo(BaseRepository):
    model = PriceList
    entity = "价目表"
    spec = SearchSpec(
        model=PriceList,
        filters={"id": "id", "code": "code", "name": "name", "type": "type",
                 "partnerId": "partner_id", "status": "status"},
        sorts={"createdAt": "created_at", "code": "code"},
        keyword_columns=("code", "name"),
        default_sort=("-created_at",),
    )

    async def lines(self, price_list_id: int) -> list[PriceListLine]:
        stmt = (
            select(PriceListLine)
            .where(PriceListLine.tenant_id == self.tenant_id, PriceListLine.price_list_id == price_list_id,
                   PriceListLine.is_deleted == 0)
            .order_by(PriceListLine.id.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class SopDocRepo(BaseRepository):
    model = SopDoc
    entity = "SOP"
    spec = SearchSpec(
        model=SopDoc,
        filters={"id": "id", "code": "code", "name": "name", "processId": "process_id",
                 "productId": "product_id", "status": "status", "targetType": "target_type",
                 "docType": "doc_type", "versionGroup": "version_group",
                 "isCurrent": "is_current"},
        sorts={"createdAt": "created_at", "code": "code", "effectiveDate": "effective_date"},
        keyword_columns=("code", "name", "process_name", "product_name"),
        default_sort=("id",),
        date_columns=("effective_date", "created_at"),
    )

    async def resolve(self, *, process_id: int | None = None,
                      product_id: int | None = None) -> SopDoc | None:
        """按「产品优先、工序次之」的顺序找到当前生效的 E-SOP。"""
        conds = [SopDoc.is_current == 1, SopDoc.status == "ACTIVE"]
        if product_id:
            stmt = (
                select(SopDoc)
                .where(*conds, SopDoc.target_type == "PRODUCT", SopDoc.product_id == product_id)
                .order_by(SopDoc.id.desc())
                .limit(1)
            )
            row = (await self.session.execute(stmt)).scalars().first()
            if row is not None:
                return row
        if process_id:
            stmt = (
                select(SopDoc)
                .where(*conds, SopDoc.target_type == "PROCESS", SopDoc.process_id == process_id)
                .order_by(SopDoc.id.desc())
                .limit(1)
            )
            return (await self.session.execute(stmt)).scalars().first()
        return None

    async def versions(self, group: str) -> list[SopDoc]:
        stmt = (
            select(SopDoc)
            .where(SopDoc.version_group == group)
            .order_by(SopDoc.id.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class DeviceRepo(BaseRepository):
    model = Device
    entity = "设备"
    spec = SearchSpec(
        model=Device,
        filters={"id": "id", "code": "code", "name": "name", "type": "type", "status": "status",
                 "deptId": "dept_id", "processId": "process_id", "ownerId": "owner_id",
                 "utilizationMode": "utilization_mode"},
        sorts={"createdAt": "created_at", "code": "code", "nextMaintenanceDate": "next_maintenance_date"},
        keyword_columns=("code", "name", "model"),
        default_sort=("id",),
        date_columns=("next_maintenance_date", "created_at"),
    )


# ---------------------------------------------------------------------------
# 基础资料是租户内共享的主数据，不参与「数据范围」裁剪：
# 车间工人（dataScope=SELF）也必须能看到产品、客户、仓库等字典，否则无法作业。
for _shared_repo in (
    UnitRepo, ProductRepo, BomRepo, ProcessRepo, RouteRepo, DefectItemRepo,
    WarehouseRepo, LocationRepo, CustomerRepo, SupplierRepo, EmployeeRepo,
    PaySchemeRepo, PriceConfigRepo, PriceListRepo, SopDocRepo, DeviceRepo,
):
    _shared_repo.data_scoped = False
