"""后端测试总入口：一次性跑完冒烟 + 边界 + 告警三套用例。

用法::

    cd backend && python run_all.py

行为
----
* 冒烟：基于 ``tests/fixtures/canonical_seed.json`` 起临时库/临时服务（等价 ``smoke_test.py --auto``）。
* 边界：基于字段驱动 mock 数据（``tests/factories.py``）起临时库/临时服务，不依赖演示库/Excel。
* 告警：规则引擎纯函数单测 + 扫描服务生命周期 + 告警 HTTP 接口（``alert_test.py``）。
* 双语：语言中间件 / 译文回填 / 告警与助手 / 错误文案 / 编辑不串语言（``i18n_test.py``）。
* 四套用例都使用**临时数据库**；演示库 ``backend/data/faurecia_pms.db`` 全程只读。
* 退出码：全部通过 0，否则 1（便于 CI 使用）。
"""
from __future__ import annotations

import sys
import time

import alert_test
import boundary_test
import i18n_test
import smoke_test


def _run_suite(label: str, func) -> tuple[int, float]:
    print("\n" + "#" * 68)
    print(f"# {label}")
    print("#" * 68)
    t0 = time.perf_counter()
    code = func()
    return code, time.perf_counter() - t0


def main() -> int:
    suites = [
        ("后端端到端冒烟测试", lambda: smoke_test.main(["--auto"])),
        ("后端边界测试", lambda: boundary_test.main()),
        ("后端告警扫描引擎测试", lambda: alert_test.main()),
        ("后端中英双语测试", lambda: i18n_test.main()),
    ]

    results: list[tuple[str, int, float]] = []
    for label, func in suites:
        code, elapsed = _run_suite(label, func)
        results.append((label, code, elapsed))

    print("\n" + "=" * 68)
    print("汇总")
    print("=" * 68)
    failed = 0
    for label, code, elapsed in results:
        status = "PASS" if code == 0 else "FAIL"
        if code != 0:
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
