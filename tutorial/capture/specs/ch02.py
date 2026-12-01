"""第 02 章 第一步：把工厂信息填对（SYS-01 工厂信息 + SYS-08 初始化向导）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch02"
TITLE = "第一步：把工厂信息填对"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/sys/SYS-01")
    ctx.shot(
        "工厂基础资料",
        highlight='.cfg-field:has-text("工厂名称")',
        labels=["先确认工厂名称"],
    )

    ctx.goto("/sys/SYS-08")
    ctx.shot("初始化向导：还差哪几步", highlight="前往配置", labels=["点这里开始"])

    # 点"前往配置"会直接打开当前待完成的那一项
    ctx.click("前往配置")
    ctx.wait(1200)
    ctx.shot(
        "点前往配置直接到那个模块",
        highlight=".cfg-head",
        labels=["这就是要补的模块"],
    )
