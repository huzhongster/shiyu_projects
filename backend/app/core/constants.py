"""枚举常量单点定义（对应 ``docs/00`` §3.6）。

数据库与 API 均存大写下划线字符串；中文文案由前端 ``enumMap.ts`` 映射。
"""

from __future__ import annotations

from enum import StrEnum

from app.core.errors import AppError, ErrorCode


class WorkOrderStatus(StrEnum):
    DRAFT = "DRAFT"
    RUNNING = "RUNNING"
    FINISHED = "FINISHED"
    CANCELLED = "CANCELLED"
    SPLIT = "SPLIT"
    MERGED = "MERGED"


class TaskStatus(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    DISPATCHED = "DISPATCHED"
    RUNNING = "RUNNING"
    DONE = "DONE"
    SKIPPED = "SKIPPED"


class TaskType(StrEnum):
    NORMAL = "NORMAL"
    REWORK = "REWORK"
    OUTSOURCE_RETURN = "OUTSOURCE_RETURN"


class Priority(StrEnum):
    NORMAL = "NORMAL"
    URGENT = "URGENT"


class ReportStatus(StrEnum):
    NONE = "NONE"          # 审批关闭时创建即计入
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REVERSED = "REVERSED"


class ReportSource(StrEnum):
    WEB = "WEB"
    MOBILE = "MOBILE"
    PDA = "PDA"
    KIOSK = "KIOSK"
    IMPORT = "IMPORT"
    OUTSOURCE = "OUTSOURCE"


class PricingMode(StrEnum):
    PIECE = "PIECE"
    TIME = "TIME"
    POINT = "POINT"
    WEIGHT = "WEIGHT"
    LENGTH = "LENGTH"
    AREA = "AREA"
    CYCLE = "CYCLE"


class StockOrderType(StrEnum):
    IN = "IN"
    OUT = "OUT"
    TRANSFER = "TRANSFER"
    ADJUST = "ADJUST"


class StockOrderStatus(StrEnum):
    DRAFT = "DRAFT"
    CONFIRMED = "CONFIRMED"
    VOID = "VOID"


class BizType(StrEnum):
    PUR_IN = "PUR_IN"
    PUR_RETURN = "PUR_RETURN"
    PROD_IN = "PROD_IN"
    SALES_OUT = "SALES_OUT"
    SALES_RETURN = "SALES_RETURN"
    WO_ISSUE = "WO_ISSUE"
    WO_RETURN = "WO_RETURN"
    TRANSFER_OUT = "TRANSFER_OUT"
    TRANSFER_IN = "TRANSFER_IN"
    ADJUST_IN = "ADJUST_IN"
    ADJUST_OUT = "ADJUST_OUT"
    OUTSOURCE_OUT = "OUTSOURCE_OUT"
    OUTSOURCE_IN = "OUTSOURCE_IN"
    SCRAP = "SCRAP"


#: 入库方向（direction = +1）的业务类型
INBOUND_BIZ_TYPES: frozenset[str] = frozenset(
    {
        BizType.PUR_IN,
        BizType.PROD_IN,
        BizType.SALES_RETURN,
        BizType.WO_RETURN,
        BizType.TRANSFER_IN,
        BizType.ADJUST_IN,
        BizType.OUTSOURCE_IN,
    }
)
#: 出库方向（direction = -1）的业务类型
OUTBOUND_BIZ_TYPES: frozenset[str] = frozenset(
    {
        BizType.PUR_RETURN,
        BizType.SALES_OUT,
        BizType.WO_ISSUE,
        BizType.TRANSFER_OUT,
        BizType.ADJUST_OUT,
        BizType.OUTSOURCE_OUT,
        BizType.SCRAP,
    }
)


class DocStatus(StrEnum):
    """采购/销售单据状态。"""

    DRAFT = "DRAFT"
    PENDING_AUDIT = "PENDING_AUDIT"
    AUDITED = "AUDITED"
    PARTIALLY_EXECUTED = "PARTIALLY_EXECUTED"
    CLOSED = "CLOSED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class LineStatus(StrEnum):
    NOT_EXECUTED = "NOT_EXECUTED"
    PARTIALLY_EXECUTED = "PARTIALLY_EXECUTED"
    EXECUTED = "EXECUTED"
    CLOSED = "CLOSED"


class WagePeriodStatus(StrEnum):
    OPEN = "OPEN"
    LOCKED = "LOCKED"


class AdjustStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class AdjustType(StrEnum):
    BONUS = "BONUS"
    FINE = "FINE"
    CORRECTION = "CORRECTION"
    ALLOWANCE = "ALLOWANCE"
    SUPPLEMENT = "SUPPLEMENT"
    DEDUCT = "DEDUCT"
    OTHER = "OTHER"


class DefectStatus(StrEnum):
    OPEN = "OPEN"
    HANDLING = "HANDLING"
    CLOSED = "CLOSED"
    VOID = "VOID"


class ReworkStatus(StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    SCRAPPED = "SCRAPPED"


class InspectionResult(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    CONCESSION = "CONCESSION"


class ProductCategory(StrEnum):
    FG = "FG"   # 成品
    SFG = "SFG"  # 半成品
    RM = "RM"    # 原材料
    VIRTUAL = "VIRTUAL"


class PayTemplate(StrEnum):
    PIECE = "PIECE"
    TIME = "TIME"
    POINT = "POINT"
    WEIGHT = "WEIGHT"
    LENGTH = "LENGTH"
    AREA = "AREA"
    CYCLE = "CYCLE"
    CUSTOM = "CUSTOM"
    MIXED = "MIXED"


class DefectPricing(StrEnum):
    ZERO = "ZERO"
    HALF = "HALF"
    FULL = "FULL"


class ActionCode(StrEnum):
    READ = "read"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    APPROVE = "approve"
    REVERSE = "reverse"
    EXPORT = "export"
    IMPORT = "import"
    PRINT = "print"
    DISPATCH = "dispatch"
    CONFIRM = "confirm"
    VOID = "void"
    LOCK = "lock"
    CONFIG = "config"
    RESET = "reset"


#: 中文标签：仅用于后端直出 ``statusLabel`` 等兜底字段
LABELS: dict[str, dict[str, str]] = {
    "work_order": {
        "DRAFT": "草稿",
        "PLANNED": "已排产",
        "DISPATCHED": "已派工",
        "RUNNING": "执行中",
        "PAUSED": "已暂停",
        "FINISHED": "已结束",
        "RECEIVED": "已入库",
        "CANCELLED": "已终止",
        "SPLIT": "已拆分",
        "MERGED": "已合并",
    },
    "task": {
        "PENDING": "待开始",
        "READY": "可开工",
        "DISPATCHED": "已派工",
        "RUNNING": "进行中",
        "DONE": "已完成",
        "SKIPPED": "已跳过",
    },
    "report": {
        "NONE": "已计入",
        "PENDING": "待审批",
        "APPROVED": "已通过",
        "REJECTED": "已驳回",
        "REVERSED": "已冲销",
    },
    "stock_order": {"DRAFT": "草稿", "CONFIRMED": "已审核", "VOID": "已作废"},
    "stock_order_type": {"IN": "入库", "OUT": "出库", "TRANSFER": "调拨", "ADJUST": "调整"},
    "stock_biz_type": {
        "PROD_IN": "成品入库",
        "PUR_IN": "采购入库",
        "RETURN_IN": "退料入库",
        "OTHER_IN": "其他入库",
        "IN_MANUAL": "手工入库",
        "PICK_OUT": "领料出库",
        "SALES_OUT": "销售出库",
        "OTHER_OUT": "其他出库",
        "OUT_MANUAL": "手工出库",
        "TRANSFER": "调拨",
        "TRANSFER_MANUAL": "手工调拨",
        "ADJUST": "库存调整",
        "ADJUST_MANUAL": "手工调整",
        "STOCKTAKE": "盘点调整",
        "WO_ISSUE": "工单领料",
        "WO_RETURN": "工单退料",
        "SCRAP_OUT": "报废出库",
        "OUTSOURCE_OUT": "委外发出",
        "OUTSOURCE_IN": "委外回厂",
    },
    "scrap": {
        "DRAFT": "草稿",
        "PENDING": "待审批",
        "APPROVED": "已批准",
        "REJECTED": "已驳回",
        "EXECUTED": "已出库",
        "CANCELLED": "已撤销",
    },
    "stocktake": {
        "DRAFT": "草稿",
        "COUNTING": "盘点中",
        "DONE": "已完成",
        "VOID": "已作废",
    },
    "outsource": {
        "DRAFT": "草稿",
        "SENT": "已发外",
        "PARTIAL": "部分回厂",
        "RETURNED": "已回厂",
        "CLOSED": "已关闭",
        "CANCELLED": "已取消",
    },
    "stocktake_mode": {"FULL": "全盘", "PARTIAL": "抽盘", "BY_PRODUCT": "按产品"},
    "stock_alert_type": {"BELOW_SAFETY": "低于安全库存", "SLOW_MOVING": "呆滞库存"},
    "stock_alert_level": {"WARN": "警告", "CRITICAL": "严重"},
    "stock_alert_status": {"OPEN": "未处理", "CLOSED": "已关闭", "IGNORED": "已忽略"},
    "batch_status": {"ACTIVE": "正常", "EXPIRED": "已过期", "CONSUMED": "已用完"},
    "direction": {"1": "入库", "-1": "出库"},
    "pricing": {
        "PIECE": "计件",
        "TIME": "计时",
        "POINT": "点数",
        "WEIGHT": "计重",
        "LENGTH": "计米",
        "AREA": "计面积",
        "CYCLE": "模次",
    },
}


def assert_enum(enum_cls: type[StrEnum], value: str | None, *, field: str | None = None) -> str | None:
    """校验枚举值，非法则抛 ``40007``。``None`` 直接透传。"""
    if value is None:
        return None
    allowed = {member.value for member in enum_cls}
    if value not in allowed:
        raise AppError(
            ErrorCode.ENUM_INVALID,
            f"{field or '字段'}取值不合法：{value}",
            detail={"field": field, "allowed": sorted(allowed)},
        )
    return value


def label(group: str, value: str | None) -> str | None:
    if value is None:
        return None
    return LABELS.get(group, {}).get(value, value)
