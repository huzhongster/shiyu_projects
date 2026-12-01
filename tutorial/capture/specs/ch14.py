"""第 14 章 销售：从接单到发货（SAL-01 / SAL-02 / INV-03）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch14"
TITLE = "销售：从接单到发货"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/sal/SAL-01")
    ctx.shot(
        "销售订单：审核时校验客户信用额度",
        highlight=".cfg-head",
        labels=["超额度会被拦住"],
    )

    ctx.goto("/sal/SAL-02")
    ctx.shot(
        "发货单：审核后才扣成品库存",
        highlight=".cfg-head",
        labels=["回写订单已发数量"],
    )

    ctx.goto("/inv/INV-03")
    ctx.shot(
        "发货产生销售出库单",
        highlight="tbody tr:first-child",
        labels=["业务类型是销售出库"],
    )
