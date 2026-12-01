"""第 04 章 定工序与工艺路线（BAS-04 工序 / BAS-05 工艺路线 / BAS-06 不良品项）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch04"
TITLE = "定工序与工艺路线"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/bas/BAS-04")
    ctx.shot("工序字典：报工和计件都靠它", highlight="新建工序", labels=["先建工序"])

    ctx.click("新建工序")
    ctx.wait(900)
    ctx.shot("新建工序抽屉", highlight=".app-drawer", labels=["填工序名与工时"])
    ctx.click('button[aria-label="关闭抽屉"]')

    ctx.goto("/bas/BAS-05")
    ctx.shot("工艺路线：谁在谁前面", highlight="新建路线", labels=["把工序串起来"])

    ctx.goto("/bas/BAS-06")
    ctx.shot("不良品项字典：报工时从这里选", highlight="新建不良品项", labels=["加一个缺陷"])
