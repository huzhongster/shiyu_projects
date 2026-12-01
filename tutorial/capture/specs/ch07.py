"""第 07 章 建第一张生产工单（WO-01 列表 + WO-02 新建/编辑）。

这一章是全教程的主线起点：读者照着做，会真的往库里写一张工单，
所以截图脚本也必须真提交、真回跳，不能只截表单空架子。
"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch07"
TITLE = "建第一张生产工单"
ROLE = "admin"

#: 教学用的固定输入，和正文里写的数字保持一致
PRODUCT = "P001 金属外壳（T2.0×200）"
PLAN_QTY = "500"
REMARK = "客户急单，优先排产；外观件不允许划伤"

def run(ctx: Capture) -> None:
    # ① 工单列表：状态页签 + 建单入口
    ctx.goto("/wo/WO-01")
    ctx.shot(
        "工单列表与状态页签",
        highlight=["待生产", "新建工单"],
        labels=["先看状态", "建单入口"],
    )

    # ② 打开新建工单
    ctx.click("新建工单")
    ctx.wait_text("新建生产工单")
    ctx.shot(
        "新建工单表单",
        highlight=["产品", "计划数量"],
        labels=["选产品", "填数量"],
    )

    # ③ 填表：产品自动带出单位，选完产品就知道会拆几道工序
    ctx.select("产品", PRODUCT)
    ctx.fill("计划数量", PLAN_QTY)
    ctx.fill("备注", REMARK)
    ctx.shot(
        "填好必填项",
        highlight=["产品", "计划数量", "备注"],
        labels=["①", "②", "③"],
    )

    # ④ 保存：成功后自动回到列表，新工单在首行
    ctx.click("保存工单")
    ctx.wait_text("新建工单")
    ctx.shot(
        "新工单出现在列表首行",
        highlight="tbody tr:first-child",
        labels=["刚建的工单"],
    )

    # ⑤ 待生产状态下还能改：点「编辑」回到同一张表单
    ctx.click("tbody tr:first-child >> text=编辑")
    ctx.wait_text("编辑工单")
    ctx.shot(
        "编辑待生产工单",
        highlight=["计划数量", "保存修改"],
        labels=["可改计划数", "改完保存"],
    )
