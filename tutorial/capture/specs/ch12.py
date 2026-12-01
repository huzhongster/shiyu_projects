"""第 12 章 库存台账与盘点（INV-01 / INV-05 / INV-08 / INV-10）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch12"
TITLE = "库存台账与盘点"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/inv/INV-01")
    ctx.shot(
        "库存余额：可用量 = 结存 − 锁定",
        highlight=".cfg-head",
        labels=["先看这几个总数"],
    )

    ctx.goto("/inv/INV-05")
    ctx.shot(
        "盘点单：录完数自动算差异",
        highlight=".cfg-head",
        labels=["差异超 5% 要写原因"],
    )

    ctx.goto("/inv/INV-08")
    ctx.shot(
        "进销存汇总：期初 + 入 − 出 = 期末",
        highlight="tbody tr:first-child",
        labels=["最后两列是对账结果"],
    )

    ctx.goto("/inv/INV-10")
    ctx.shot(
        "库存预警：低于安全库存自动开单",
        highlight="tbody tr:first-child",
        labels=["缺口多少一目了然"],
    )
