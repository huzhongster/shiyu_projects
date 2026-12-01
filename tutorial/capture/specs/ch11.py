"""第 11 章 完工入库与工单关闭（INV-02 入库单 / INV-07 收发明细）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch11"
TITLE = "完工入库与工单关闭"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/inv/INV-02")
    ctx.shot(
        "入库单：确认后立即过账",
        highlight=".cfg-head",
        labels=["草稿 / 已审核 / 已作废"],
    )

    ctx.click("新建入库单", settle=1200)
    ctx.shot(
        "新建入库单：业务类型选成品入库",
        highlight=".app-drawer",
        labels=["类型 + 仓库 + 明细"],
    )

    ctx.goto("/inv/INV-07")
    ctx.shot(
        "收发明细：每笔都能追到来源单号",
        highlight="tbody tr:first-child",
        labels=["数量变化 + 结存"],
    )
