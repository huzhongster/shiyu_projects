"""第 20 章 自定义配置：让系统长成你的样子（CFG-01 / 02 / 03 / 05）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch20"
TITLE = "自定义配置：让系统长成你的样子"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/cfg/CFG-01")
    ctx.shot(
        "自定义字段：给工单加一个客户单号",
        highlight="tbody tr:first-child",
        labels=["字段会同步到表单和列表"],
    )

    ctx.click("新建字段", settle=1200)
    ctx.shot(
        "新建字段抽屉：先选实体再选类型",
        highlight=".app-drawer",
        labels=["实体决定它长在哪"],
    )
    ctx.click('button[aria-label="关闭抽屉"]')
    ctx.wait(600)

    ctx.goto("/cfg/CFG-02")
    ctx.shot(
        "自定义表单布局：把字段拖到合适位置",
        highlight=".cfg-head",
        labels=["拖拽排序 + 分组"],
    )

    ctx.goto("/cfg/CFG-03")
    ctx.shot(
        "自定义编号规则：前缀 + 日期 + 流水号",
        highlight=".cfg-head",
        labels=["工单号长什么样由这里定"],
    )

    ctx.goto("/cfg/CFG-05")
    ctx.shot(
        "打印模板：流转卡和标签的版式",
        highlight="新建模板",
        labels=["支持 {{变量}} 占位符"],
    )
