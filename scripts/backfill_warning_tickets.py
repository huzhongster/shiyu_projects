#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把历史检测信号回填为预警工单（幂等、可 dry-run）。

用法：
    python scripts/backfill_warning_tickets.py --dry-run
    python scripts/backfill_warning_tickets.py --days 180
    python scripts/backfill_warning_tickets.py --days 180 --recent-only

默认回填“最近 N 天 + 全部未闭环”的历史告警；已闭环的历史单也会生成工单，
但标记 is_legacy=1，不伪造新的处置结论，不混入合规率/AI 样本。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="回填预警工单")
    parser.add_argument("--days", type=int, default=180, help="回填最近多少天（默认 180）")
    parser.add_argument("--dry-run", action="store_true", help="只统计候选，不写库")
    parser.add_argument("--recent-only", action="store_true",
                        help="只回填最近 N 天，不额外包含全部未闭环历史告警")
    parser.add_argument("--limit", type=int, default=5000, help="单次最多处理多少条")
    args = parser.parse_args()

    from services import warning

    result = warning.backfill_tickets(
        days=max(1, int(args.days)),
        all_open=not args.recent_only,
        dry_run=bool(args.dry_run),
        limit=max(1, min(int(args.limit), 20000)),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not result.get("failed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
