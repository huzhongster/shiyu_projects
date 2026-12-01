"""第 08 章 派工与开工（WO-05 任务列表 / 改派抽屉 / 开工完工）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch08"
TITLE = "派工与开工"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/wo/WO-05")
    ctx.shot(
        "任务列表：待派工和进行中一眼看清",
        highlight=".cfg-head",
        labels=["先看这四个数"],
    )

    ctx.click("改派", settle=900)
    ctx.shot(
        "改派：换人只需要选员工",
        highlight=".app-drawer",
        labels=["选人 + 填原因"],
    )
    ctx.click('button[aria-label="关闭抽屉"]')
    ctx.wait(600)

    ctx.shot(
        "操作列：开工、完工都在这三个按钮里",
        highlight="tbody tr:first-child td:last-child",
        labels=["开工 → 完工"],
    )
