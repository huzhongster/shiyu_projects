"""第 17 章 计件工资与员工绩效（BAS-09 / RS-06 / RS-07）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch17"
TITLE = "计件工资与员工绩效"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/bas/BAS-09")
    ctx.shot(
        "计价方案：报工工资的算法在这里定",
        highlight=".cfg-head",
        labels=["单价 + 计量维度"],
    )

    ctx.goto("/rs/RS-06")
    ctx.shot(
        "员工绩效：良品数、效率、计件工资",
        highlight="table:has(thead)",
        labels=["右侧几列是算工资的依据"],
    )

    ctx.goto("/rs/RS-07")
    ctx.shot(
        "工资报表：应发合计怎么来的",
        highlight="table:has(thead)",
        labels=["计件+计时+点数+调整−扣款"],
    )
