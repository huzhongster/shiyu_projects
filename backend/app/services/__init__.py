"""服务层统一出口。

分层约定：
    api（控制器，仅做参数校验与权限判断）
      -> services（业务规则，一个方法一个事务）
        -> repositories（数据访问，禁止提交事务）
          -> models（ORM 映射）
"""

from app.services.auth_service import AuthService
from app.services.base import BaseService
from app.services.config_service import ConfigService
from app.services.crud import CrudService
from app.services.master_service import (
    BomService,
    CustomerService,
    DefectItemService,
    DeviceService,
    EmployeeService,
    LocationService,
    MasterDataService,
    PaySchemeService,
    PriceConfigService,
    PriceListService,
    ProcessService,
    ProductService,
    RouteService,
    SopDocService,
    SupplierService,
    UnitService,
    WarehouseService,
)
from app.services.purchase_service import (
    PurchaseOrderService,
    PurchaseReceiptService,
    PurchaseReturnService,
    PurchaseService,
)
from app.services.quality_service import QualityService
from app.services.outsource_service import OutsourceService
from app.services.report_service import ReportService
from app.services.sales_service import (
    SalesOrderService,
    SalesReturnService,
    SalesService,
    ShipmentService,
)
from app.services.stock_service import StockService
from app.services.system_service import (
    AuditLogService,
    DeptService,
    IpRuleService,
    NotificationService,
    RoleService,
    TeamService,
    UserService,
)
from app.services.task_service import TaskService
from app.services.wage_service import WageService
from app.services.work_order_service import WorkOrderService
from app.services.work_report_service import WorkReportService

__all__ = [
    # 认证与基础
    "AuthService",
    "BaseService",
    "CrudService",
    # 系统与组织
    "DeptService",
    "TeamService",
    "UserService",
    "RoleService",
    "AuditLogService",
    "NotificationService",
    "IpRuleService",
    # 基础数据
    "MasterDataService",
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
    # 生产
    "WorkOrderService",
    "TaskService",
    "WorkReportService",
    "OutsourceService",
    # 库存与工资
    "StockService",
    "WageService",
    # 购销与质量
    "PurchaseService",
    "PurchaseOrderService",
    "PurchaseReceiptService",
    "PurchaseReturnService",
    "SalesService",
    "SalesOrderService",
    "ShipmentService",
    "SalesReturnService",
    "QualityService",
    # 配置与报表
    "ConfigService",
    "ReportService",
]
