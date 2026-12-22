# -*- coding: utf-8 -*-
"""前端 E2E 总入口（真实浏览器 / 纯标准库 CDP）—— 一条命令跑完所有浏览器用例。

流程
----
1. 用后端规范夹具 ``backend/tests/fixtures/canonical_seed.json`` 起一个**临时库 + 临时服务**
   （演示库 ``backend/data/faurecia_pms.db`` 全程只读）；
2. 依次执行各浏览器用例（每个用例拉起独立浏览器实例，互不干扰）；
3. 汇总退出码：全过 0，有失败 1，环境不具备（无浏览器）2。

用法::

    cd frontend && python run_e2e.py
    CDP_CHROME=/path/to/chrome python run_e2e.py     # 指定浏览器
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND = ROOT / "backend"

sys.path.insert(0, str(BACKEND))
from tests import harness  # noqa: E402

sys.path.insert(0, str(FRONTEND / "tests"))
from cdp_client import find_chrome  # noqa: E402

# (标签, 脚本, 调试端口)
SCRIPTS = [
    ("前端 UI 冒烟", FRONTEND / "e2e_ui_smoke.py", "9411"),
    ("前端角色权限冒烟", FRONTEND / "e2e_role_smoke.py", "9413"),
    ("前端边界测试", FRONTEND / "tests" / "e2e_boundary.py", "9415"),
    ("AI 助手问答 E2E", FRONTEND / "tests" / "e2e_assistant.py", "9417"),
    ("告警中心 E2E", FRONTEND / "tests" / "e2e_alerts.py", "9419"),
    ("中英双语 E2E", FRONTEND / "tests" / "e2e_i18n.py", "9421"),
]


def main() -> int:
    if find_chrome() is None:
        print("未找到 Chrome/Chromium，跳过前端 E2E。")
        print("提示：设置环境变量 CDP_CHROME=/path/to/chrome 指定浏览器可执行文件。")
        return 2

    fixture = harness.load_fixture() if harness.CANONICAL_FIXTURE.exists() else None
    src = harness.CANONICAL_FIXTURE if fixture else harness.DEMO_DB
    print(f"夹具来源：{src}")

    results: list[tuple[str, int, float]] = []
    with harness.TestServer(fixture=fixture) as srv:
        print(f"临时服务已就绪：{srv.base}\n")
        for label, script, port in SCRIPTS:
            if not Path(script).exists():
                print(f"跳过（脚本不存在）：{label}")
                continue
            print("#" * 68)
            print(f"# {label}  ({Path(script).name})")
            print("#" * 68)
            env = dict(os.environ, SMOKE_BASE=srv.base, CDP_PORT=port)
            t0 = time.perf_counter()
            rc = subprocess.call([sys.executable, str(script)], env=env, cwd=str(FRONTEND))
            results.append((label, rc, time.perf_counter() - t0))

    print("\n" + "=" * 68)
    print("前端 E2E 汇总")
    print("=" * 68)
    failed = 0
    for label, rc, elapsed in results:
        status = "PASS" if rc == 0 else ("SKIP" if rc == 2 else "FAIL")
        if rc != 0 and rc != 2:
            failed += 1
        print(f"  [{status}] {label}  ({elapsed:.1f}s)")
    print("=" * 68)
    if failed:
        print(f"结果：{failed} 套用例失败")
        return 1
    print("结果：全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
