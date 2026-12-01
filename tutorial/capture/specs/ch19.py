"""第 19 章 车间看板与数据大屏（RS-10 / RS-11）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch19"
TITLE = "车间看板与数据大屏"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/rs/RS-10", settle=1600)
    ctx.shot(
        "车间看板：挂在车间墙上的那几块",
        highlight=".rsb__head",
        labels=["总览 / 进度墙 / 趋势 / 不良 TOP"],
    )

    ctx.click(".rsb__tab:has-text('进度墙')", settle=1400)
    ctx.shot(
        "工单进度墙：谁卡住一眼看到",
        highlight=".rsb__wall",
        labels=["按工序排队的活"],
    )

    ctx.goto("/rs/RS-11")
    ctx.shot(
        "数据大屏·设计态：左侧组件库 + 中间画布",
        highlight="组件库",
        labels=["拖进来就能用"],
    )

    ctx.shot(
        "发布后生成播放链接，投屏用",
        highlight="发布",
        labels=["点发布拿链接"],
    )
