"""第 16 章 设备台账与点检保养（EQ-01 / EQ-02）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch16"
TITLE = "设备台账与点检保养"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/qc/EQ-01")
    ctx.shot(
        "设备台账：谁负责、多久保养一次",
        highlight=".cfg-head",
        labels=["保养到期会标红"],
    )

    ctx.goto("/qc/EQ-02")
    ctx.shot(
        "保养计划与点检记录",
        highlight=".cfg-head",
        labels=["点检异常自动转维修中"],
    )
