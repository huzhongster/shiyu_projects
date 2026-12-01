"""第 05 章 设仓库、客户、供应商（BAS-07 / BAS-10 / BAS-11）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch05"
TITLE = "设仓库、客户、供应商"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/bas/BAS-07")
    ctx.shot(
        "仓库与库位：左选仓库，右维护库位",
        highlight=["新建仓库", "新增库位"],
        labels=["建仓库", "加库位"],
    )

    ctx.goto("/bas/BAS-10")
    ctx.shot("客户档案：开单和价目表都读它", highlight="新建客户", labels=["建客户"])

    ctx.goto("/bas/BAS-11")
    ctx.shot("供应商档案：采购单从这里选", highlight="新建供应商", labels=["建供应商"])
