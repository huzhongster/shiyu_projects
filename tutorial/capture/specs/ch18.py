"""第 18 章 看进度、看产量、看报表（RS-01 … RS-05）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch18"
TITLE = "看进度、看产量、看报表"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/rs/RS-01")
    ctx.shot(
        "生产进度：哪些单要延期了",
        highlight="table:has(thead)",
        labels=["看预计完工和延误天数"],
    )

    ctx.goto("/rs/RS-02")
    ctx.shot(
        "产量统计：按天看良品与不良",
        highlight="tbody tr:first-child",
        labels=["不良率和人均产量自动算"],
    )

    ctx.goto("/rs/RS-03")
    ctx.shot(
        "生产报表：一张单的完整周期",
        highlight="table:has(thead)",
        labels=["计划 vs 实际开工完工"],
    )

    ctx.goto("/rs/RS-04")
    ctx.shot(
        "在制品：卡在哪个工序、卡了几天",
        highlight="tbody tr:first-child",
        labels=["停留天数是最该看的列"],
    )

    ctx.goto("/rs/RS-05")
    ctx.shot(
        "不良品项分析：哪类问题最多",
        highlight="tbody tr:first-child",
        labels=["占比是累计口径"],
    )
