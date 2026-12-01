"""第 21 章 车间终端与移动端（KIO-01）。

车间终端是「不用登录、挂在工位上的那块屏」：工人抬头就能看到自己这道工序
做了多少、还剩多少，看到「开工 / 完工」按钮直接点。
"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch21"
TITLE = "车间终端与移动端"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/terminal/KIO-01", settle=1600)
    ctx.shot(
        "工位机看板：今天做了多少，抬头就能看见",
        highlight=".wo-kiosk__metrics",
        labels=["六个数字就是当班成绩单"],
    )

    ctx.shot(
        "在制工序卡片：一张卡片＝一道工序",
        highlight=".wo-kiosk__grid",
        labels=["按计划完成时间排队"],
    )

    ctx.shot(
        "卡片上直接点开工完工，不用回电脑",
        highlight=".wo-kiosk__card-ops",
        labels=["做完当场点完工"],
    )
