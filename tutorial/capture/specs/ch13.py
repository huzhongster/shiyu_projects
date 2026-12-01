"""第 13 章 采购：从下单到收货（PUR-01 / PUR-02 / INV-02）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch13"
TITLE = "采购：从下单到收货"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/pur/PUR-01")
    ctx.shot(
        "采购订单：草稿 → 审核 → 收货",
        highlight=".cfg-head",
        labels=["逾期到货会在这里提醒"],
    )

    ctx.goto("/pur/PUR-02")
    ctx.shot(
        "采购收货：合格品审核后入库",
        highlight=".cfg-head",
        labels=["不良品会自动生成退货草稿"],
    )

    ctx.goto("/inv/INV-02")
    ctx.shot(
        "收货完成，入库单自动出现",
        highlight="tbody tr:first-child",
        labels=["业务类型是采购入库"],
    )
