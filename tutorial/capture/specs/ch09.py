"""第 09 章 报工：把产量记进系统（RPT-02 创建报工 / RPT-01 报工列表 / WO-05 完工弹窗）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch09"
TITLE = "报工：把产量记进系统"
ROLE = "admin"

GOOD_QTY = "100"
REPORT_REMARK = "上午班完成，首件已自检"


def run(ctx: Capture) -> None:
    ctx.goto("/rpt/RPT-02")
    ctx.shot(
        "班组长代报工：左边选任务",
        highlight=".cfg-list",
        labels=["先挑一条可报工任务"],
    )

    ctx.click(".cfg-list__item", settle=800)
    ctx.select("报工员工", "张三")
    ctx.fill("合格数", GOOD_QTY)
    ctx.fill("备注", REPORT_REMARK)
    ctx.wait(1500)  # 等金额预览算完
    ctx.shot(
        "右边填数量，金额自动算",
        highlight=".cfg-kv",
        labels=["单价 × 数量 = 计件工资"],
    )

    ctx.goto("/rpt/RPT-01")
    ctx.shot(
        "报工列表：待审批的在这里过",
        highlight=".cfg-head",
        labels=["待审批要当天清"],
    )

    ctx.goto("/wo/WO-05")
    ctx.click("完工", settle=900)
    ctx.shot(
        "完工弹窗也能报工",
        highlight=".app-modal",
        labels=["合格数 / 不良数"],
    )
