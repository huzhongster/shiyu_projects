"""生成规范夹具 ``tests/fixtures/canonical_seed.json``。

来源：``backend/data/faurecia_pms.db``（演示库，只读）。
步骤：读快照 → 建临时工作库并清洗测试噪声 → 导出为 JSON 夹具。

用法::

    cd backend && python -m tests.make_fixture
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from tests import harness


def main() -> int:
    if not harness.DEMO_DB.exists():
        print(f"[x] 演示库不存在：{harness.DEMO_DB}")
        return 1

    print(f"演示库：{harness.DEMO_DB}")
    raw = harness.dump_db()

    tmp = Path(tempfile.mkdtemp(prefix="pms-fixture-")) / "canonical.db"
    harness.build_db(tmp, raw, sanitize_first=True)

    clean = harness.dump_db(tmp)
    harness.save_fixture(clean)

    print(f"夹具已写入：{harness.CANONICAL_FIXTURE}\n")
    print(f"{'表':<26}{'行数':>8}")
    print("-" * 34)
    for table in harness.BUSINESS_TABLES:
        rows = clean.get(table) or []
        if rows:
            print(f"{table:<26}{len(rows):>8}")
    print("-" * 34)
    print(f"{'合计':<26}{sum(len(clean.get(t) or []) for t in harness.BUSINESS_TABLES):>8}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
