"""数据库迁移入口（在 app/ 目录下直接跑）。

    python migrate.py           # 升级到最新
    python migrate.py --status  # 查看当前版本
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent / "backend"
sys.path.insert(0, str(BACKEND))

if __name__ == "__main__":
    sys.exit(subprocess.call([sys.executable, "-m", "app.migrate", *sys.argv[1:]], cwd=str(BACKEND)))
