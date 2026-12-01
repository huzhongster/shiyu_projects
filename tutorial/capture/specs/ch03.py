"""第 03 章 建产品与物料清单（BAS-01 单位 / BAS-02 产品定义 / BAS-03 物料清单）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch03"
TITLE = "建产品与物料清单"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/bas/BAS-01")
    ctx.shot("计量单位：一切数量的基础", highlight=["新建单位"], labels=["没有就补一个"])

    ctx.goto("/bas/BAS-02")
    ctx.shot(
        "产品定义：左栏选产品，右栏配单位换算",
        highlight=".bas-product-list",
        labels=["先在这里挑产品"],
    )

    ctx.click("新建产品")
    ctx.wait_text("产品名称")
    ctx.shot("新建产品只需要填这几项", highlight=".app-drawer", labels=["抽屉里填"])
    ctx.click("取消")

    ctx.goto("/bas/BAS-03")
    ctx.shot("物料清单：左选配方，右看用料", highlight="新建配方", labels=["加一个配方"])
