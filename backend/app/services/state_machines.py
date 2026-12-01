"""状态机：所有状态流转的唯一出口。

规则表来自 ``docs/00_架构与工程规范.md`` §五；服务层禁止直接改 ``status``。
"""

from __future__ import annotations

from typing import Mapping

from app.core.errors import AppError, ErrorCode

Machine = Mapping[str, Mapping[str, str]]


# --------------------------------------------------------------------------- 工单
#: 工单状态机（PRD §15.2 对齐，MF-005）。
#:
#: ``DRAFT``（待生产/待排产）→ ``PLANNED``（已排产）→ ``DISPATCHED``（已派工）
#: → ``RUNNING``（生产中）↔ ``PAUSED``（已暂停）→ ``FINISHED``（已完工）
#: → ``RECEIVED``（已入库）。
#:
#: 兼容性：
#: * ``START`` 允许从 ``DRAFT``/``PLANNED``/``DISPATCHED`` 直接触发，
#:   这样「不排产直接开工」「排产不派工直接开工」的历史路径仍然可用；
#: * ``WITHDRAW`` 仍然把工单退回 ``DRAFT``（撤回开工），保持既有语义；
#: * 终态保持 ``CANCELLED``/``SPLIT``/``MERGED`` 三个，不引入新的死状态。
WORK_ORDER: Machine = {
    "DRAFT": {
        "PLAN": "PLANNED",
        "START": "RUNNING",
        "CANCEL": "CANCELLED",
        "DELETE": "DELETED",
        "SPLIT": "SPLIT",
        "MERGE": "MERGED",
    },
    "PLANNED": {
        "DISPATCH": "DISPATCHED",
        "START": "RUNNING",
        "UNPLAN": "DRAFT",
        "CANCEL": "CANCELLED",
        "SPLIT": "SPLIT",
    },
    "DISPATCHED": {
        "START": "RUNNING",
        "UNDISPATCH": "PLANNED",
        "CANCEL": "CANCELLED",
        "SPLIT": "SPLIT",
    },
    "RUNNING": {
        "WITHDRAW": "DRAFT",
        "PAUSE": "PAUSED",
        "FINISH": "FINISHED",
        "CANCEL": "CANCELLED",
        "SPLIT": "SPLIT",
    },
    "PAUSED": {"RESUME": "RUNNING", "FINISH": "FINISHED", "CANCEL": "CANCELLED"},
    "FINISHED": {
        "STOCK_IN": "RECEIVED",
        "WITHDRAW": "RUNNING",
        "CANCEL": "CANCELLED",
    },
    "RECEIVED": {"WITHDRAW_IN": "FINISHED"},
    "CANCELLED": {},
    "SPLIT": {},
    "MERGED": {},
}

# --------------------------------------------------------------------------- 工单任务
TASK: Machine = {
    "PENDING": {"READY": "READY", "DISPATCH": "DISPATCHED", "SKIP": "SKIPPED", "CLAIM": "DISPATCHED"},
    "READY": {"DISPATCH": "DISPATCHED", "CLAIM": "DISPATCHED", "START": "RUNNING", "SKIP": "SKIPPED", "RESET": "PENDING"},
    "DISPATCHED": {
        "START": "RUNNING",
        "REASSIGN": "DISPATCHED",
        "RELEASE": "READY",
        "SKIP": "SKIPPED",
        "RESET": "PENDING",
    },
    "RUNNING": {"FINISH": "DONE", "SKIP": "SKIPPED", "REASSIGN": "RUNNING"},
    "DONE": {"REOPEN": "RUNNING"},
    "SKIPPED": {"REOPEN": "PENDING"},
}

# --------------------------------------------------------------------------- 报工审批
REPORT: Machine = {
    "NONE": {"REVERSE": "REVERSED"},
    "PENDING": {"APPROVE": "APPROVED", "REJECT": "REJECTED", "REVERSE": "REVERSED", "CANCEL": "REJECTED"},
    "APPROVED": {"REVERSE": "REVERSED"},
    "REJECTED": {"REVERSE": "REVERSED"},
    "REVERSED": {},
}

# --------------------------------------------------------------------------- 库存单据
STOCK_ORDER: Machine = {
    "DRAFT": {"CONFIRM": "CONFIRMED", "VOID": "VOID"},
    "CONFIRMED": {"VOID": "VOID"},
    "VOID": {},
}

# --------------------------------------------------------------------------- 采购/销售单据
BIZ_DOC: Machine = {
    "DRAFT": {"SUBMIT": "PENDING_AUDIT", "AUDIT": "AUDITED", "CANCEL": "CANCELLED", "DELETE": "DELETED",
              # 报价单尚在草稿就已过有效期（SM-013），允许直接标记过期
              "EXPIRE": "EXPIRED"},
    "PENDING_AUDIT": {"AUDIT": "AUDITED", "REJECT": "REJECTED", "CANCEL": "CANCELLED",
                      # 待审阶段超有效期同样可直接过期，无需先审核
                      "EXPIRE": "EXPIRED"},
    "AUDITED": {
        "PARTIAL": "PARTIALLY_EXECUTED",
        "EXECUTE": "PARTIALLY_EXECUTED",
        "CLOSE": "CLOSED",
        "CANCEL": "CANCELLED",
        # 估价/报价过期（SM-013）：仅对带有效期的单据开放
        "EXPIRE": "EXPIRED",
    },
    "PARTIALLY_EXECUTED": {
        "EXECUTE": "PARTIALLY_EXECUTED",
        "CLOSE": "CLOSED",
        "CANCEL": "CANCELLED",
        "EXPIRE": "EXPIRED",
    },
    "CLOSED": {},
    "EXPIRED": {},
    "REJECTED": {"SUBMIT": "PENDING_AUDIT", "DELETE": "DELETED"},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 检验单（QM-003 / QM-010）
#: 草稿 → 待判定 → 已归档（判定完成）；已归档可作废。
#: 与历史行为兼容：``ARCHIVE`` 允许从 ``DRAFT`` 直接触发（一步归档）。
INSPECTION: Machine = {
    "DRAFT": {"SUBMIT": "PENDING", "JUDGE": "ARCHIVED", "ARCHIVE": "ARCHIVED", "VOID": "VOID"},
    "PENDING": {"JUDGE": "ARCHIVED", "ARCHIVE": "ARCHIVED", "VOID": "VOID"},
    "ARCHIVED": {"VOID": "VOID", "REOPEN": "PENDING"},
    "VOID": {},
}

# --------------------------------------------------------------------------- 工程变更单（RD-017~023）
#: 草稿 → 审批中（逐节点，内部用 NODE 事件自循环）→ 已批准 → 已执行 → 已关闭。
ECN: Machine = {
    "DRAFT": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED", "DELETE": "DELETED"},
    "PENDING": {"NODE": "PENDING", "APPROVE": "APPROVED", "REJECT": "REJECTED",
                "WITHDRAW": "DRAFT", "CANCEL": "CANCELLED"},
    "APPROVED": {"EXECUTE": "EXECUTED", "CANCEL": "CANCELLED"},
    "REJECTED": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED"},
    "EXECUTED": {"CLOSE": "CLOSED"},
    "CLOSED": {},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 让步接收单（QM-021）
#: 技术评估 → 客户确认（内部变更可 SKIP 跳过）→ 批准 → 关闭。
CONCESSION: Machine = {
    "DRAFT": {"SUBMIT": "PENDING_TECH", "CANCEL": "CANCELLED", "DELETE": "DELETED"},
    "PENDING_TECH": {"APPROVE": "PENDING_CUSTOMER", "SKIP": "APPROVED",
                     "REJECT": "TECH_REJECTED", "CANCEL": "CANCELLED"},
    "TECH_REJECTED": {"SUBMIT": "PENDING_TECH", "CANCEL": "CANCELLED"},
    "PENDING_CUSTOMER": {"APPROVE": "APPROVED", "SKIP": "APPROVED",
                         "REJECT": "CUSTOMER_REJECTED", "CANCEL": "CANCELLED"},
    "CUSTOMER_REJECTED": {"SUBMIT": "PENDING_TECH", "CANCEL": "CANCELLED"},
    "APPROVED": {"CLOSE": "CLOSED", "CANCEL": "CANCELLED"},
    "CLOSED": {},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 工资期间 / 调整单
WAGE_PERIOD: Machine = {"OPEN": {"LOCK": "LOCKED"}, "LOCKED": {"UNLOCK": "OPEN"}}

ADJUSTMENT: Machine = {
    "DRAFT": {"SUBMIT": "PENDING", "DELETE": "DELETED", "APPROVE": "APPROVED"},
    "PENDING": {"APPROVE": "APPROVED", "REJECT": "REJECTED", "WITHDRAW": "DRAFT"},
    "APPROVED": {},
    "REJECTED": {"SUBMIT": "PENDING"},
}

# --------------------------------------------------------------------------- 返工单
REWORK: Machine = {
    "PENDING": {"START": "IN_PROGRESS", "SCRAP": "SCRAPPED"},
    "IN_PROGRESS": {"FINISH": "COMPLETED", "SCRAP": "SCRAPPED"},
    "COMPLETED": {},
    "SCRAPPED": {},
}

# --------------------------------------------------------------------------- 委外单
OUTSOURCE: Machine = {
    "DRAFT": {"SEND": "SENT", "CANCEL": "CANCELLED"},
    "SENT": {"RECEIVE": "PARTIAL", "FULL": "RETURNED", "CANCEL": "CANCELLED"},
    "PARTIAL": {"RECEIVE": "PARTIAL", "FULL": "RETURNED", "CANCEL": "CANCELLED"},
    "RETURNED": {"CLOSE": "CLOSED"},
    "CLOSED": {},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 盘点单
STOCKTAKE: Machine = {
    "DRAFT": {"START": "COUNTING", "CANCEL": "VOID"},
    "COUNTING": {"FINISH": "DONE", "CANCEL": "VOID"},
    "DONE": {},
    "VOID": {},
}

# --------------------------------------------------------------------------- 收付款单（FN-009/FN-010）
#: 草稿 → 已审核（核销生效）；已审核可作废（先反核销）。
FINANCE_DOC: Machine = {
    "DRAFT": {"CONFIRM": "CONFIRMED", "CANCEL": "CANCELLED", "DELETE": "DELETED"},
    "CONFIRMED": {"CANCEL": "CANCELLED"},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 对账单（FN-013）
#: 草稿 → 已发出 → 客户/供应商确认；异议可退回重新发出。
STATEMENT: Machine = {
    "DRAFT": {"ISSUE": "SENT", "ACK": "CONFIRMED", "CANCEL": "CANCELLED"},
    "SENT": {"ACK": "CONFIRMED", "DISPUTE": "DISPUTED", "CANCEL": "CANCELLED"},
    "DISPUTED": {"ISSUE": "SENT", "CANCEL": "CANCELLED"},
    "CONFIRMED": {},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 坏账审批（FN-015）
BAD_DEBT: Machine = {
    "NONE": {"SUBMIT": "PENDING"},
    "PENDING": {"APPROVE": "APPROVED", "REJECT": "REJECTED", "WITHDRAW": "NONE"},
    "REJECTED": {"SUBMIT": "PENDING"},
    "APPROVED": {},
}

# --------------------------------------------------------------------------- 报废单（MF-032 / QM-020）
#: 草稿 → 待审批 → 已批准 → 已出库；驳回可再提交，草稿可撤销。
SCRAP: Machine = {
    "DRAFT": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED", "DELETE": "DELETED"},
    "PENDING": {"APPROVE": "APPROVED", "REJECT": "REJECTED", "WITHDRAW": "DRAFT"},
    "APPROVED": {"EXECUTE": "EXECUTED", "CANCEL": "CANCELLED"},
    "REJECTED": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED"},
    "EXECUTED": {},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 图纸版本（RD-001~009）
#: 草稿 → 审批中 → 受控 / 驳回；受控可作废，作废可恢复（历史工单仍可只读）。
#: 受控版本不允许被覆盖（BR-46），只能新增版本后走一遍审批。
DRAWING: Machine = {
    "DRAFT": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED"},
    "PENDING": {"APPROVE": "CONTROLLED", "REJECT": "REJECTED", "WITHDRAW": "DRAFT"},
    "REJECTED": {"SUBMIT": "PENDING", "CANCEL": "CANCELLED"},
    "CONTROLLED": {"OBSOLETE": "OBSOLETE"},
    "OBSOLETE": {"RESTORE": "CONTROLLED"},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 安灯（MF-055~059）
#: 上报 → 接单 → 处理中 ↔ 转派 → 已解决 → 已关闭；解决后可重新打开。
ANDON: Machine = {
    "OPEN": {"ACK": "ACK", "HANDLE": "HANDLING", "RESOLVE": "RESOLVED", "CANCEL": "CANCELLED"},
    "ACK": {"HANDLE": "HANDLING", "TRANSFER": "ACK", "RESOLVE": "RESOLVED", "CANCEL": "CANCELLED"},
    "HANDLING": {"TRANSFER": "HANDLING", "RESOLVE": "RESOLVED", "CANCEL": "CANCELLED"},
    "RESOLVED": {"CLOSE": "CLOSED", "REOPEN": "HANDLING"},
    "CLOSED": {"REOPEN": "HANDLING"},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 客诉（AS-001~023，PRD §15.7）
#: 待受理 → 已受理 → 责任判定中 → 处理中 → 待客户确认 → 已关闭。
#: 关闭前置：改进措施全部完成并验证 + 回访已登记（服务层守卫）。
COMPLAINT: Machine = {
    "NEW": {"ACCEPT": "ACCEPTED", "CANCEL": "CANCELLED"},
    "ACCEPTED": {"ANALYZE": "ANALYZING", "CANCEL": "CANCELLED"},
    "ANALYZING": {"PROCESS": "PROCESSING", "CANCEL": "CANCELLED"},
    "PROCESSING": {"RESPOND": "PENDING_CUSTOMER", "CANCEL": "CANCELLED"},
    "PENDING_CUSTOMER": {"CLOSE": "CLOSED", "REOPEN": "PROCESSING"},
    "CLOSED": {"REOPEN": "PROCESSING"},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 售后工单（AS-005~AS-009）
#: 草稿 → 已提交 → 已批准 → 处理中 → 已完成 → 已关闭；驳回可再提交。
AFTER_SALES: Machine = {
    "DRAFT": {"SUBMIT": "SUBMITTED", "CANCEL": "CANCELLED", "DELETE": "DELETED"},
    "SUBMITTED": {"APPROVE": "APPROVED", "REJECT": "REJECTED", "WITHDRAW": "DRAFT",
                  "CANCEL": "CANCELLED"},
    "REJECTED": {"SUBMIT": "SUBMITTED", "CANCEL": "CANCELLED"},
    "APPROVED": {"START": "PROCESSING", "CANCEL": "CANCELLED"},
    "PROCESSING": {"COMPLETE": "COMPLETED", "CANCEL": "CANCELLED"},
    "COMPLETED": {"CLOSE": "CLOSED", "REOPEN": "PROCESSING"},
    "CLOSED": {},
    "CANCELLED": {},
}

# --------------------------------------------------------------------------- 续费订单（docs/17）
#: 待支付 → 已支付 → 已退款；未支付可取消，超时关单。
SAAS_ORDER: Machine = {
    "PENDING": {"PAY": "PAID", "CANCEL": "CANCELLED", "CLOSE": "CLOSED"},
    "PAID": {"REFUND": "REFUNDED"},
    "CANCELLED": {},
    "CLOSED": {},
    "REFUNDED": {},
}

MACHINES: dict[str, Machine] = {
    "work_order": WORK_ORDER,
    "task": TASK,
    "report": REPORT,
    "stock_order": STOCK_ORDER,
    "stocktake": STOCKTAKE,
    "biz_doc": BIZ_DOC,
    "wage_period": WAGE_PERIOD,
    "adjustment": ADJUSTMENT,
    "rework": REWORK,
    "outsource": OUTSOURCE,
    "scrap": SCRAP,
    "finance_doc": FINANCE_DOC,
    "statement": STATEMENT,
    "bad_debt": BAD_DEBT,
    "inspection": INSPECTION,
    "ecn": ECN,
    "concession": CONCESSION,
    "drawing": DRAWING,
    "andon": ANDON,
    "complaint": COMPLAINT,
    "after_sales": AFTER_SALES,
    "saas_order": SAAS_ORDER,
}

LABELS: dict[str, str] = {
    "START": "开工",
    "WITHDRAW": "撤回",
    "FINISH": "结束",
    "CANCEL": "取消",
    "DELETE": "删除",
    "SPLIT": "拆分",
    "MERGE": "合并",
    "READY": "置为可开工",
    "DISPATCH": "派工",
    "REASSIGN": "改派",
    "CLAIM": "领取",
    "RELEASE": "释放",
    "SKIP": "跳过",
    "RESET": "重置",
    "REOPEN": "重新打开",
    "APPROVE": "审批通过",
    "REJECT": "驳回",
    "REVERSE": "冲销",
    "CONFIRM": "审核",
    "VOID": "作废",
    "SUBMIT": "提交",
    "AUDIT": "审核",
    "PARTIAL": "部分执行",
    "EXECUTE": "执行",
    "CLOSE": "关闭",
    "LOCK": "锁定",
    "UNLOCK": "解锁",
    "SCRAP": "报废",
    "SEND": "发外",
    "RECEIVE": "回厂",
    "FULL": "全部回厂",
    # ---- 工单状态机补齐（MF-005）
    "PLAN": "排产",
    "UNPLAN": "撤销排产",
    "UNDISPATCH": "取消派工",
    "PAUSE": "暂停",
    "RESUME": "恢复生产",
    "STOCK_IN": "完工入库",
    "WITHDRAW_IN": "撤回入库",
    # ---- 财务 / 对账（FN-007~015）
    "SETTLE": "核销",
    "UNSETTLE": "反核销",
    "ISSUE": "发出对账",
    "ACK": "客户确认",
    "DISPUTE": "提出异议",
    "FREEZE": "冻结快照",
    "RUN": "运算",
    "CONVERT": "转采购单",
    "IGNORE": "忽略建议",
    # ---- 报价链 / 质检 / 工程变更（第三批）
    "EXPIRE": "标记过期",
    "JUDGE": "判定",
    "ARCHIVE": "归档",
    "NODE": "审批通过本级",
    "QUOTE": "转报价",
    # ---- 图纸 / 安灯 / 售后（第四批）
    "OBSOLETE": "作废",
    "RESTORE": "恢复受控",
    "ACK": "接单",
    "HANDLE": "处理中",
    "TRANSFER": "转派",
    "RESOLVE": "解决",
    "ACCEPT": "受理",
    "ANALYZE": "责任判定",
    "PROCESS": "转处理",
    "RESPOND": "待客户确认",
    "COMPLETE": "完成",
    "VISIT": "登记回访",
    "VERIFY": "验证",
    # ---- 续费订单（docs/17）
    "PAY": "支付",
    "REFUND": "退款",
}


def machine_of(machine_name: str) -> Machine:
    """按名称取状态机，兼容大小写（``INSPECTION`` / ``inspection`` 等价）。"""
    machine = MACHINES.get(machine_name)
    if machine is None:
        machine = MACHINES.get(machine_name.lower()) or MACHINES.get(machine_name.upper())
    if machine is None:
        raise AppError(
            ErrorCode.ENUM_INVALID,
            f"状态机「{machine_name}」不存在",
            detail={"machine": machine_name},
        )
    return machine


def transit(machine_name: str, current: str | None, event: str, *, detail: dict | None = None) -> str:
    """执行状态流转，返回新状态；不允许则抛 ``40013``。"""
    machine = machine_of(machine_name)
    current = current or ""
    next_status = machine.get(current, {}).get(event)
    if next_status is None:
        allowed = sorted(machine.get(current, {}).keys())
        raise AppError(
            ErrorCode.INVALID_STATE,
            f"当前状态不允许「{LABELS.get(event, event)}」操作",
            detail={
                "machine": machine_name,
                "current": current or None,
                "event": event,
                "allowedEvents": allowed,
                **(detail or {}),
            },
        )
    if next_status == "DELETED":
        raise AppError(ErrorCode.VALIDATION, "删除操作请使用删除接口", detail={"event": event})
    return next_status


def can(machine_name: str, current: str | None, event: str) -> bool:
    return machine_of(machine_name).get(current or "", {}).get(event) is not None


def allowed_events(machine_name: str, current: str | None) -> list[str]:
    return sorted(machine_of(machine_name).get(current or "", {}).keys())


__all__ = [
    "MACHINES",
    "transit",
    "can",
    "allowed_events",
    "LABELS",
    "WORK_ORDER",
    "TASK",
    "REPORT",
    "STOCK_ORDER",
    "BIZ_DOC",
    "WAGE_PERIOD",
    "ADJUSTMENT",
    "REWORK",
    "OUTSOURCE",
    "STOCKTAKE",
    "SCRAP",
    "DRAWING",
    "ANDON",
    "COMPLAINT",
    "AFTER_SALES",
]
