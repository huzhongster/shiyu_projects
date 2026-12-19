#!/usr/bin/env python
"""一键自测：按顺序跑完技能内全部示例脚本并输出通过率摘要。

用法：
    python run_all.py [host]        # host 默认 127.0.0.1

流程：
    1. td_client.py 自检（连接 + 服务端版本）
    2. quickstart.py 端到端冒烟
    3. write_examples / query_examples / sampling_examples / subscription_examples
       逐 demo 执行

任一用例失败时退出码非 0，方便 CI / 部署后健康检查。
示例数据写入 demo_* 库，可反复执行（幂等）。
"""

from __future__ import annotations

import importlib
import inspect
import io
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from td_client import TdClient  # noqa: E402

# 模块名 -> （说明, 是否逐 demo 执行）
STAGES: list[tuple[str, str, bool]] = [
    ("td_client", "连接自检", False),
    ("quickstart", "端到端冒烟", False),
    ("write_examples", "写入示例", True),
    ("query_examples", "查询示例", True),
    ("sampling_examples", "采样示例", True),
    ("subscription_examples", "订阅示例", True),
]


def run_selfcheck(host: str) -> bool:
    """复用 td_client.py 的 __main__ 自检（连接 + 打印服务端版本）。"""
    proc = subprocess.run(
        [sys.executable, str(HERE / "td_client.py"), host],
        capture_output=True, text=True,
    )
    out = (proc.stdout + proc.stderr).strip()
    for line in out.splitlines():
        print(f"  {line}")
    return proc.returncode == 0


def demo_functions(mod) -> list:
    """按定义顺序返回模块内的 demo_* 函数。"""
    funcs = [
        f for _, f in inspect.getmembers(mod, inspect.isfunction)
        if f.__name__.startswith("demo_") and f.__module__ == mod.__name__
    ]
    return sorted(funcs, key=lambda f: f.__code__.co_firstlineno)


def run_module(host: str, mod_name: str, per_demo: bool) -> tuple[int, int]:
    """执行一个示例模块，返回 (pass, fail)。"""
    mod = importlib.import_module(mod_name)
    if hasattr(mod, "HOST"):
        mod.HOST = host
    passed = failed = 0

    targets = demo_functions(mod) if per_demo else [mod.main]
    has_setup = hasattr(mod, "setup")
    if per_demo or has_setup:
        # 逐 demo 模块需要复用连接；quickstart 这类自成一体模块不开多余连接
        with TdClient(host=host, database=getattr(mod, "DB", None)) as c:
            if has_setup:
                mod.setup(c)
            passed, failed = _run_targets(mod, targets, c)
    else:
        passed, failed = _run_targets(mod, targets, None)
    return passed, failed


def _run_targets(mod, targets, c) -> tuple[int, int]:
    """逐个执行用例函数，返回 (pass, fail)。c 为 None 时仅限无参 main。"""
    passed = failed = 0
    for fn in targets:
        label = f"{fn.__module__}.{fn.__name__}"
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                if c is not None and fn.__name__.startswith("demo_"):
                    fn(c)
                else:
                    fn()
            passed += 1
            print(f"  PASS  {label}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"  FAIL  {label}: {type(e).__name__}: {e}")
            tail = (buf.getvalue() + str(e)).strip().splitlines()
            if tail:
                print(f"        ↳ {tail[-1][:120]}")
    return passed, failed


def main() -> None:
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    total_pass = total_fail = 0

    print(f"TDengine 技能一键自测  host={host}\n" + "=" * 52)

    for mod_name, desc, per_demo in STAGES:
        print(f"\n[{desc}] {mod_name}")
        print("-" * 52)
        if mod_name == "td_client":
            ok = run_selfcheck(host)
            total_pass, total_fail = total_pass + ok, total_fail + (not ok)
            continue
        p, f = run_module(host, mod_name, per_demo)
        total_pass, total_fail = total_pass + p, total_fail + f

    print("\n" + "=" * 52)
    print(f"结果: {total_pass} 通过 / {total_fail} 失败")
    if total_fail:
        sys.exit(1)
    print("全部通过 ✔")


if __name__ == "__main__":
    main()
