"""第 01 章 认识这套系统（主页看板 + 菜单地图 + 角色视角）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch01"
TITLE = "认识这套系统"
ROLE = "admin"


def run(ctx: Capture) -> None:
    # 登录后第一眼看到的就是车间看板
    ctx.goto("/rs/RS-10")
    ctx.shot("登录后第一眼：车间看板", highlight="生产总览", labels=["看板切换"])

    # 左侧菜单 = 全部功能地图
    ctx.shot(
        "左侧菜单就是功能地图",
        highlight='nav[aria-label="主菜单"]',
        labels=["功能地图"],
    )

    # 换一块看板
    ctx.click("工单进度墙")
    ctx.shot("工单进度墙：一眼看出谁卡住", highlight="工单进度墙", labels=["切到进度墙"])

    # 同一套系统，不同角色看到的菜单不一样
    ctx.as_role("worker", path="/wo/WO-05")
    ctx.shot(
        "操作工登录后只看到自己的活",
        highlight='nav[aria-label="主菜单"]',
        labels=["菜单被裁剪"],
    )
