"""第 06 章 加员工、开账号、配权限（BAS-08 / SYS-03 / SYS-04）。"""

from __future__ import annotations

from common import Capture

CHAPTER = "ch06"
TITLE = "加员工、开账号、配权限"
ROLE = "admin"


def run(ctx: Capture) -> None:
    ctx.goto("/bas/BAS-08")
    ctx.shot("员工档案：报工和计件的人", highlight="新建员工", labels=["先建员工"])

    ctx.goto("/sys/SYS-03")
    ctx.shot("用户与账号：给员工开登录", highlight="新增用户", labels=["再开账号"])

    ctx.goto("/sys/SYS-04")
    ctx.shot("角色权限：一个角色一列权限点", highlight="新建角色", labels=["最后配权限"])
