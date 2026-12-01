"""第 15 章 质量：不良、返工、追溯（QC-01 … QC-05）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch15"
TITLE = "质量：不良、返工、追溯"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/qc/QC-01")
    ctx.shot(
        "不良记录：报工时的不良都汇总在这",
        highlight="tbody tr:first-child",
        labels=["不良项 + 数量 + 责任人"],
    )

    ctx.goto("/qc/QC-02")
    ctx.shot(
        "返工单：完成数 + 报废数 = 返工数",
        highlight=".cfg-head",
        labels=["完工必须交代每件去向"],
    )

    ctx.goto("/qc/QC-03")
    ctx.shot(
        "检验记录：抽样 → 结论 → 处置",
        highlight=".cfg-head",
        labels=["归档后只能作废"],
    )

    ctx.goto("/qc/QC-04")
    ctx.shot(
        "追溯查询：一批料的全链路",
        highlight=".cfg-head",
        labels=["到货→领料→报工→检验→出货"],
    )

    ctx.goto("/qc/QC-05")
    ctx.shot(
        "E-SOP：报工前必读的作业指导书",
        highlight="tbody tr:first-child",
        labels=["生效版本才会推送"],
    )
