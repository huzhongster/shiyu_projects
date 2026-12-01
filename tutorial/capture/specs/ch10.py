"""第 10 章 领料与退料（WO-10 工单领料 / INV-03 出库单 / INV-01 结存）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch10"
TITLE = "领料与退料"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/wo/WO-10")
    ctx.shot(
        "先选工单，才看得到要领什么",
        highlight=".wo-pick-list",
        labels=["在制工单列表"],
    )

    ctx.click(".wo-pick", settle=1200)
    ctx.shot(
        "领料界面：每行都有领料上限",
        highlight=".wo-issue-footer",
        labels=["填数量后统一提交"],
    )

    ctx.goto("/inv/INV-03")
    ctx.shot(
        "领料出库单会自动生成",
        highlight=".cfg-head",
        labels=["看一眼数量和仓库对不对"],
    )
