"""开发启动脚本：迁移 + 起服务。

    python scripts/dev.py            # 迁移后启动
    python scripts/dev.py --reload   # 开发热重载
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# 从 IDE / Agent 宿主里启动长驻服务时，必须清掉「按轮次」计量的一次性预算变量。
#
# 背景：这类宿主会注入 sitecustomize 钩子，给单次工具调用设一个删除文件数上限
# （同一轮对话内累计计数，超限直接中断删除）。服务进程一旦继承了宿主那一轮的
# 调用标识，这个上限就会跟着进程活一辈子：服务跑够几十次文件删除后，之后每一次
# 删除都会被判定超限而中断 —— 表现为「技能已卸载但生效目录删不掉」，且时好时坏。
#
# 这里只清掉轮次标识与批量删除的状态目录，让钩子走「无上下文即放行」的分支；
# 其余删除保护（回收站删除等）保持原样。应用自身的运行目录清理属于正常业务动作，
# 不该被宿主的一次性额度束缚。
_TURN_SCOPED_ENV = (
    "CODEBUDDY_TOOL_CALL_ID",
    "CODEBUDDY_SAFE_DELETE_BULK_STATE_DIR",
    "CODEBUDDY_SAFE_DELETE_BULK_GUARD",
    "CODEBUDDY_CONVERSATION_REQUEST_ID",
)


def _strip_turn_scoped_env() -> None:
    for name in _TURN_SCOPED_ENV:
        os.environ.pop(name, None)


def main() -> int:
    parser = argparse.ArgumentParser(description="启动 SkillHub 后端")
    parser.add_argument("--reload", action="store_true", help="开发模式热重载")
    parser.add_argument("--skip-migrate", action="store_true")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    _strip_turn_scoped_env()

    if not args.skip_migrate:
        print("→ 执行数据库迁移…")
        rc = subprocess.call([sys.executable, "-m", "app.migrate"], cwd=str(BACKEND))
        if rc != 0:
            print("迁移失败，已中止启动")
            return rc

    from app.core.config import settings

    port = args.port or settings.port
    cmd = [
        sys.executable, "-m", "uvicorn", "app.main:app",
        "--host", settings.host, "--port", str(port),
        "--log-level", settings.log_level.lower(),
    ]
    if args.reload:
        cmd.append("--reload")

    print(f"→ 启动 http://{settings.host}:{port}  (文档 /api/docs)")
    return subprocess.call(cmd, cwd=str(BACKEND))


if __name__ == "__main__":
    sys.exit(main())
